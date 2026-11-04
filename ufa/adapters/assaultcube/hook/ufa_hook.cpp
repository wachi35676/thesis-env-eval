// ufa_hook.cpp: UFA T1 lockstep hook for AssaultCube v1.3.0.2 (Cube engine derivative).
//
// Added to a WORKING COPY of the game source by hook/apply.sh. It is inert unless the
// environment variable UFA_PORT is set: main.cpp calls ufa_hook_main() at the top of every
// iteration of the shipped main loop, and that function returns immediately when UFA_PORT is
// unset, so the shipped real-time loop runs unchanged. When armed it waits until the shipped
// startup has run for 4 s of real time (first map load and welcome packet) and then takes over.
//
// When armed, it replaces the real-time main loop with a lockstep loop driven over one TCP
// connection (127.0.0.1:UFA_PORT, newline-delimited text commands, one JSON line per reply).
// Game time is a virtual clock: every control step advances exactly 133 or 134 ms (cumulative
// round(k*400/3)) split into 8 engine frames, so the game runs as fast as the CPU allows.
//
// Events come from the game's OWN cubescript hooks (onHit, onKill, onPickup, onSpawn), which
// the hook binds to a C++ command, plus counter diffs (pstatshots for shots fired).
//
// Commands:
//   reset <seed> <mode> <nbots> <skill> <map>
//   step <move> <strafe> <dyaw> <dpitch> <fire> <jump> <crouch> <reload> <weapon> <render>
//   shot <path>          render one frame, write binary PPM
//   quit
//
// It reads and drives game state only through the game's own functions; it changes no rule.

#include "cube.h"
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <string>
#include <stdarg.h>
#include <math.h>

extern vector<playerent *> players;
extern bool intermission;
extern vec worldpos;
extern physent *camera1;
extern void recomputecamera();
extern void crouch(bool on);
extern void jumpn(bool on);
extern void shiftweapon(int *s);
extern void intersectgeometry(const vec &from, vec &to);
extern void lsrand(unsigned long initial_seed);
extern int gamemode;
extern int lastphysframe;
extern guninfo guns[NUMGUNS];

static int ufa_listen = -1, ufa_conn = -1;
static std::string ufa_inbuf;
static long long ufa_step_index = 0, ufa_tick = 0;
static int ufa_reset_millis = 0;
static int ufa_prev_fire = 0;   // pass 3: last step's fire, for press/release edges
static bool ufa_mapstarted = false;
static std::string ufa_events;
static float ufa_fps = 60.0f;

// ------------------------------------------------------------------ heap
// Armed only: every C++ allocation is zero filled. The shipped bot reads members no code ever sets
// (CBot::m_iRandomWaypointTime in bot_waypoint.cpp, poshist::pos in entity.h), so without this it branches on
// whatever the heap held. Disarmed, this is plain malloc, which is what the default operator new calls.
static void *ufa_alloc(size_t n)
{
    static int armed = -1;
    if(armed < 0) { const char *e = getenv("UFA_PORT"); armed = e && *e ? 1 : 0; }
    if(!n) n = 1;
    void *p = armed ? calloc(1, n) : malloc(n);
    if(!p) abort();
    return p;
}
void *operator new(size_t n) { return ufa_alloc(n); }
void *operator new[](size_t n) { return ufa_alloc(n); }

// ------------------------------------------------------------------ io
static bool ufa_readline(std::string &line)
{
    for(;;)
    {
        size_t nl = ufa_inbuf.find('\n');
        if(nl != std::string::npos)
        {
            line = ufa_inbuf.substr(0, nl);
            ufa_inbuf.erase(0, nl+1);
            if(!line.empty() && line[line.size()-1]=='\r') line.erase(line.size()-1);
            return true;
        }
        char buf[4096];
        ssize_t n = recv(ufa_conn, buf, sizeof(buf), 0);
        if(n <= 0) return false;
        ufa_inbuf.append(buf, n);
    }
}

static void ufa_send(const std::string &s)
{
    std::string out = s + "\n";
    size_t off = 0;
    while(off < out.size())
    {
        ssize_t n = send(ufa_conn, out.data()+off, out.size()-off, 0);
        if(n <= 0) return;
        off += n;
    }
}

static void app(std::string &s, const char *fmt, ...)
{
    char buf[2048];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    s += buf;
}

static void jsonstr(std::string &s, const char *in)   // name strings, stripping colour codes
{
    s += "\"";
    for(const char *p = in; p && *p; p++)
    {
        unsigned char c = *p;
        if(c == '\f') { if(p[1]) p++; continue; }
        if(c == '"' || c == '\\') { s += '\\'; s += c; }
        else if(c < 0x20 || c >= 0x7f) s += '?';
        else s += c;
    }
    s += "\"";
}

// ------------------------------------------------------------------ events
static void ev(const char *type, const std::string &source, const std::string &target, double amount, const std::string &detail)
{
    if(!ufa_events.empty()) ufa_events += ",";
    app(ufa_events, "{\"type\":\"%s\",\"tick\":%lld,\"source\":%s,\"target\":%s,\"amount\":", type, ufa_tick,
        source.c_str(), target.c_str());
    if(amount != amount) ufa_events += "null"; else app(ufa_events, "%g", amount);
    ufa_events += ",\"detail\":";
    ufa_events += detail.empty() ? "null" : detail;
    ufa_events += "}";
}

static std::string who(int cn)
{
    if(cn == player1->clientnum) return "\"player\"";
    char b[32]; snprintf(b, sizeof(b), "\"c%d\"", cn);
    return b;
}

static const char *gunname(int g) { return (g >= 0 && g < NUMGUNS) ? guns[g].modelname : "unknown"; }

// cubescript hook sink: ufa_ev <kind> <a> <b> <c> <d> <e>
static void ufa_ev(int *kind, int *a, int *b, int *c, int *d, int *e)
{
    char det[256];
    int me = player1->clientnum;
    // honesty: a shot at oneself or at a teammate (team bot modes only) is never credited to the agent. Self harm
    // keeps source "player" with self_damage in detail, and never makes hit, damage_dealt or kill. Friendly fire by
    // the agent gets source null, with the true actor in detail. No hazard harm exists: every onHit and onKill has an actor.
    bool selfhit = *a == *b;
    playerent *pa = selfhit ? NULL : getclient(*a), *pb = selfhit ? NULL : getclient(*b);
    bool friendly = !selfhit && m_teammode && pa && pb && isteam(pa->team, pb->team);
    const char *flag = selfhit ? ",\"self_damage\":1" : (friendly ? ",\"friendly_fire\":1" : "");
    switch(*kind)
    {
        case 1:   // onHit actor target damage gun gib
            snprintf(det, sizeof(det), "{\"gun\":\"%s\",\"gib\":%d,\"attribution\":\"game_hook\"%s}", gunname(*d), *e, flag);
            if(*a == me && !selfhit)
            {
                if(friendly) { snprintf(det, sizeof(det), "{\"gun\":\"%s\",\"gib\":%d,\"attribution\":\"game_hook\",\"friendly_fire\":1,\"actor\":\"player\"}", gunname(*d), *e); ev("damage_dealt", "null", who(*b), *c, det); }
                else { ev("hit", who(*a), who(*b), *c, det); ev("damage_dealt", who(*a), who(*b), *c, det); }
            }
            if(*b == me) ev("damage_taken", who(*a), who(*b), *c, det);
            break;
        case 2:   // onKill actor target gun gib
            snprintf(det, sizeof(det), "{\"gun\":\"%s\",\"gib\":%d,\"attribution\":\"game_hook\"%s}", gunname(*c), *d, flag);
            if(*a == me && !selfhit && !friendly) ev("kill", who(*a), who(*b), NAN, det);
            if(*b == me) ev("death", who(*a), who(*b), NAN, det);
            break;
        case 3:   // onPickup itemtype amount (player only)
            snprintf(det, sizeof(det), "{\"item\":%d}", *a);
            ev("pickup", "\"player\"", "null", *b, det);
            break;
        case 4:   // onSpawn cn
            if(*a == me && ufa_step_index > 0) ev("respawn", "null", "\"player\"", NAN, "");
            break;
    }
}
COMMAND(ufa_ev, "iiiiii");

static void ufa_mapstart() { ufa_mapstarted = true; }
COMMAND(ufa_mapstart, "");

static void bind_hooks()
{
    execute("alias onHit [ufa_ev 1 $arg1 $arg2 $arg3 $arg4 $arg5]");
    execute("alias onKill [ufa_ev 2 $arg1 $arg2 $arg3 $arg4]");
    execute("alias onPickup [ufa_ev 3 $arg1 $arg2]");
    execute("alias onSpawn [ufa_ev 4 $arg1]");
}

static int p_shots = 0;
static int shots_now() { int s = 0; loopi(NUMGUNS) s += player1->pstatshots[i]; return s; }

// ------------------------------------------------------------------ frames
static void ufa_pump_sdl()
{
    SDL_Event e;
    while(SDL_PollEvent(&e)) {}
}

static void set_worldpos()
{
    // crosshair world target, computed geometrically instead of from the depth buffer so
    // that shooting does not depend on rendering (same final clip as readdepth()).
    physent *c = camera1 ? camera1 : player1;
    float y = RAD*(c->yaw-90), p = RAD*c->pitch;
    vec dir(cosf(y)*cosf(p), sinf(y)*cosf(p), sinf(p));
    vec to = vec(dir).mul(1024.0f).add(c->o);
    intersectgeometry(c->o, to);
    worldpos = to;
}

static void ufa_render()
{
    recomputecamera();
    computeraytable(camera1->o.x, camera1->o.y, dynfov());
    gl_drawframe(screenw, screenh, 1.0f, ufa_fps, 17);
    SDL_GL_SwapWindow(screen);
}

static void ufa_frame(int ms, bool render)
{
    if(render) ufa_render(); else recomputecamera();
    curtime = ms;
    lastmillis += curtime;
    totalmillis += ms;
    set_worldpos();
    int s0 = shots_now();
    if(lastmillis) updateworld(curtime, lastmillis);
    serverslice(0);
    int ds = shots_now() - s0;
    if(ds > 0 && ufa_step_index > 0)
    {
        char det[96]; snprintf(det, sizeof(det), "{\"weapon\":\"%s\",\"shots\":%d}", gunname(player1->weaponsel ? player1->weaponsel->type : -1), ds);
        ev("weapon_fired", "\"player\"", "null", ds, det);
    }
    ufa_tick++;
}

static int step_ms(long long k)
{
    long long a = (k*400 + 1)/3, b = ((k+1)*400 + 1)/3;
    return (int)(b - a);
}

// ------------------------------------------------------------------ state
static void ent_json(std::string &s, playerent *d, bool self)
{
    vec v;
    app(s, "{\"cn\":%d,\"type\":%d,\"team\":%d,\"o\":[%.4f,%.4f,%.4f],\"vel\":[%.4f,%.4f,%.4f],\"yaw\":%.4f,\"pitch\":%.4f,"
           "\"health\":%d,\"armour\":%d,\"state\":%d,\"frags\":%d,\"deaths\":%d,\"crouching\":%d,\"eyeheight\":%.3f,",
        d->clientnum, d->type, d->team, d->o.x, d->o.y, d->o.z, d->vel.x, d->vel.y, d->vel.z, d->yaw, d->pitch,
        d->health, d->armour, d->state, d->frags, d->deaths, d->crouching ? 1 : 0, d->eyeheight);
    int g = d->weaponsel ? d->weaponsel->type : -1;
    app(s, "\"gun\":%d,\"gunname\":\"%s\",\"mag\":%d,\"ammo\":%d,", g, gunname(g), g >= 0 ? d->mag[g] : 0, g >= 0 ? d->ammo[g] : 0);
    s += "\"name\":"; jsonstr(s, d->name);
    if(!self)
    {
        bool l = d->state == CS_ALIVE && raycubelos(player1->o, d->o, 0.0f);
        app(s, ",\"los\":%d", l ? 1 : 0);
    }
    else app(s, ",\"shots\":%d,\"onfloor\":%d,\"needs_release\":%d", shots_now(), d->onfloor ? 1 : 0,
             (g >= 0 && (!guns[g].isauto || burstshotssettings[g] > 0)) ? 1 : 0);   // one shot per press, or throw on release
    s += "}";
}

static std::string state_json()
{
    std::string s;
    float fovh = dynfov();
    float aspect = screenw / (float)screenh;
    float fovy = 2*atan2f(tanf(fovh/2*RAD), aspect)/RAD;
    app(s, "{\"tick\":%lld,\"step\":%lld,\"millis\":%d,\"map\":", ufa_tick, ufa_step_index, lastmillis - ufa_reset_millis);
    jsonstr(s, getclientmap());
    app(s, ",\"mode\":%d,\"intermission\":%d,\"fovh\":%.4f,\"fovy\":%.4f,\"aspect\":%.5f,\"teammode\":%d,\"p\":",
        gamemode, intermission ? 1 : 0, fovh, fovy, aspect, m_teammode ? 1 : 0);
    ent_json(s, player1, true);
    s += ",\"others\":[";
    bool first = true;
    loopv(players)
    {
        playerent *d = players[i];
        if(!d) continue;
        if(!first) s += ",";
        first = false;
        ent_json(s, d, false);
    }
    s += "],\"events\":[" + ufa_events + "]}";
    return s;
}

// ------------------------------------------------------------------ commands
static void run_frames_until(bool *flag, int maxframes)
{
    for(int i = 0; i < maxframes && !*flag; i++) { ufa_frame(17, false); ufa_pump_sdl(); }
}

static void clearhistory(playerent *d)
{
    d->history.reset();
    d->history.nextupdate = 0;
    loopi(POSHIST_SIZE) d->history.pos[i] = vec(0, 0, 0);
}

// playerent::head, the centre of the head hit sphere, is written only by renderclient(). On an unrendered frame
// it would stay at the world position of the last render, a hit sphere floating where the bot used to be. With
// no render it is held at the shipped "unknown" value (-1), so intersect() uses the body cylinder alone.
static void clearheads()
{
    loopv(players) if(players[i]) players[i]->head = vec(-1, -1, -1);
}

static void do_reset(int seed, int mode, int nbots, const char *skill, const char *map)
{
    attack(false);
    jumpn(false);
    crouch(false);
    player1->move = player1->strafe = 0;
    execute("kickallbots");
    // align the clock so phases match across resets
    int target = ((lastmillis / 60000) + 1) * 60000;
    while(lastmillis < target) ufa_frame(min(17, target - lastmillis), false);
    seedMT((uint)seed);
    lsrand((unsigned long)seed);
    ufa_mapstarted = false;
    alias("mapstartonce", "ufa_mapstart");
    defformatstring(cmd)("mode %d; map %s", mode, map);
    execute(cmd);
    run_frames_until(&ufa_mapstarted, 3000);
    for(int i = 0; i < 5; i++) ufa_frame(17, false);   // let the deferred mapstart sleep and spawn settle
    // the map load takes a wall-clock dependent number of frames, so pin the clock phase before any bot
    // exists: a whole second of game time, and no physics carry (physicsframe and interppos read it)
    // The last frame is 300 ms, longer than the client's own send throttles (40 ms for c2sinfo, 250 ms for
    // its ping), so those two wall-clock free but path dependent timers (static in client.cpp) land on one phase.
    int phase = (lastmillis / 1000 + 2) * 1000;
    while(lastmillis < phase - 300) ufa_frame(min(17, phase - 300 - lastmillis), false);
    ufa_frame(phase - lastmillis, false);
    lastphysframe = lastmillis;
    // state that survives a shipped respawn, so a reset must clear it: recoil, and the position history that
    // bots read when hunting the player (poshist::reset keeps pos[0] and nextupdate, and update() reads pos[0])
    player1->pitch = player1->pitchvel = 0;
    clearhistory(player1);
    seedMT((uint)seed * 2654435761u + 1u);
    lsrand((unsigned long)seed);
    loopi(nbots)
    {
        defformatstring(bc)("addbot random %s", skill);
        execute(bc);
    }
    loopv(players) if(players[i]) clearhistory(players[i]);   // a new bot's pos[] is uninitialised heap memory
    for(int i = 0; i < 30; i++) ufa_frame(17, false);
    if(player1->state != CS_ALIVE) tryrespawn();
    ufa_frame(17, true);
    closemenu(NULL);                              // first-run dialogs and the intermission menu
    clearheads();
    ufa_step_index = 0;
    ufa_tick = 0;
    ufa_reset_millis = lastmillis;
    ufa_prev_fire = 0; player1->attacking = false;
    ufa_events.clear();
    p_shots = shots_now();
}

static void do_step(int mv, int st, float dyaw, float dpitch, int fire, int jump, int cr, int rl, int weap, int render)
{
    ufa_events.clear();
    if(!render) clearheads();
    bool spread = false;
    if(player1->state == CS_ALIVE && !intermission)
    {
        player1->move = mv; player1->strafe = st;
        // contract 1.1: the view change is applied as a RATE, spread evenly over the step's
        // 8 engine frames below (ruling R10), never assigned in one frame.
        spread = true;
        crouch(cr != 0);
        if(rl) tryreload(player1);
        if(weap) { int one = 1; keypressed = keyms.access(-1); shiftweapon(&one); keypressed = NULL; }   // shiftweapon() only acts inside a key press
        // pass 3: fire is an EDGE, as the shipped attack(bool) key binding is (physics.cpp attack()):
        // press on 0->1, leave the game's own value alone while held (a non auto weapon clears it
        // after one shot, weapon.cpp:1405, and stays clear), release on 1->0 (a grenade throws then).
        if(fire && !ufa_prev_fire) player1->attacking = true;
        else if(!fire && ufa_prev_fire) player1->attacking = false;
        jumpn(jump != 0);
    }
    else
    {
        player1->move = player1->strafe = 0;
        player1->attacking = false;
        if(player1->state == CS_DEAD) tryrespawn();   // the game's own respawn path (respects its delay)
    }
    ufa_prev_fire = fire != 0;
    int total = step_ms(ufa_step_index);
    ufa_step_index++;
    for(int f = 0; f < 8; f++)
    {
        int ms = total / 8 + (f < total % 8 ? 1 : 0);
        if(spread && player1->state == CS_ALIVE)
        {
            player1->yaw += dyaw / 8.0f; player1->pitch += dpitch / 8.0f;
            fixcamerarange(player1);   // the game's own pitch clamp (MAXPITCH 90) and yaw wrap
        }
        ufa_frame(ms, render && f == 7);
        if(f == 0) jumpn(false);   // a press, not a hold
    }
    ufa_pump_sdl();
}

static bool do_shot(const char *path)
{
    closemenu(NULL);
    ufa_render();
    gl_drawframe(screenw, screenh, 1.0f, ufa_fps, 17);
    int w = screenw, h = screenh;
    unsigned char *px = new unsigned char[w*h*3];
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, w, h, GL_RGB, GL_UNSIGNED_BYTE, px);
    SDL_GL_SwapWindow(screen);
    FILE *f = fopen(path, "wb");
    if(!f) { delete[] px; return false; }
    fprintf(f, "P6\n%d %d\n255\n", w, h);
    for(int y = h - 1; y >= 0; y--) fwrite(px + y*w*3, 1, w*3, f);
    fclose(f);
    delete[] px;
    return true;
}

void ufa_hook_main()
{
    const char *portstr = getenv("UFA_PORT");
    if(!portstr || !*portstr) return;              // disarmed: shipped loop runs unchanged
    if(totalmillis < 4000) return;                 // let the shipped startup finish in real time
    int port = atoi(portstr);
    ufa_listen = socket(AF_INET, SOCK_STREAM, 0);
    int one = 1;
    setsockopt(ufa_listen, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    sockaddr_in a; memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET; a.sin_port = htons(port); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if(bind(ufa_listen, (sockaddr *)&a, sizeof(a)) < 0 || listen(ufa_listen, 1) < 0)
    { printf("ufa: cannot listen on %d\n", port); fflush(stdout); exit(3); }
    printf("ufa: listening on %d\n", port); fflush(stdout);
    bind_hooks();
    for(int i = 0; i < 10; i++) { ufa_frame(17, i == 9); ufa_pump_sdl(); }
    ufa_conn = accept(ufa_listen, NULL, NULL);
    setsockopt(ufa_conn, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    std::string line;
    while(ufa_readline(line))
    {
        char cmd[16] = {0};
        sscanf(line.c_str(), "%15s", cmd);
        if(!strcmp(cmd, "reset"))
        {
            int seed = 1, mode = 8, nb = 3; char skill[32] = "medium", map[128] = "ac_complex";
            sscanf(line.c_str(), "%*s %d %d %d %31s %127s", &seed, &mode, &nb, skill, map);
            do_reset(seed, mode, nb, skill, map);
            ufa_send(state_json());
        }
        else if(!strcmp(cmd, "step"))
        {
            int mv = 0, st = 0, fire = 0, jump = 0, cr = 0, rl = 0, weap = 0, re = 0; float dy = 0, dp = 0;
            sscanf(line.c_str(), "%*s %d %d %f %f %d %d %d %d %d %d", &mv, &st, &dy, &dp, &fire, &jump, &cr, &rl, &weap, &re);
            do_step(mv, st, dy, dp, fire, jump, cr, rl, weap, re);
            ufa_send(state_json());
        }
        else if(!strcmp(cmd, "shot"))
        {
            char path[512] = {0};
            sscanf(line.c_str(), "%*s %511s", path);
            ufa_send(do_shot(path) ? "{\"ok\":1}" : "{\"ok\":0}");
        }
        else if(!strcmp(cmd, "exec"))
        {
            execute(line.c_str() + 5);
            ufa_send("{\"ok\":1}");
        }
        else if(!strcmp(cmd, "quit"))
        {
            ufa_send("{\"ok\":1}");
            break;
        }
        else ufa_send("{\"error\":\"unknown command\"}");
    }
    close(ufa_conn);
    close(ufa_listen);
    fflush(NULL);
    _exit(0);    // skip writecfg/cleanup: the working copy's config is not rewritten by hook runs
}
