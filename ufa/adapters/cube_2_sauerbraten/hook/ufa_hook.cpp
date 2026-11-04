// ufa_hook.cpp: UFA T1 lockstep hook for Cube 2: Sauerbraten (2020_11_29 "Justice" source).
//
// Added to a WORKING COPY of the game source (src/fpsgame/) by hook/apply.sh. It is inert
// unless the environment variable UFA_PORT is set: engine/main.cpp calls ufa_hook_main()
// just before the shipped main loop, and that function returns at once when UFA_PORT is
// unset, so the shipped real-time loop runs unchanged. The three observer callbacks that
// apply.sh adds to fpsgame (damaged, killed, pickupeffects) are NULL function pointers
// unless the hook is armed, and they only RECORD; they change no rule.
//
// Armed, it replaces the real-time loop with a lockstep loop driven over one TCP
// connection (127.0.0.1:UFA_PORT, newline-delimited text commands, one JSON reply line per
// command). Game time is a virtual clock: control step k advances exactly
// round((k+1)*400/3) - round(k*400/3) ms (133 or 134), split into 8 engine frames, so the
// game runs as fast as the CPU allows and is independent of wall time.
//
// Commands:
//   reset <seed> <mode> <nbots> <skill> <map>   srand(seed), remove every bot, load <map> in
//                                               game mode <mode> through the game's own
//                                               server::forcemap, add <nbots> bots of <skill>
//                                               through the game's own aiman::addai
//   step <move> <strafe> <dyaw> <dpitch> <fire> <jump> <weapon> <respawn> <render_every> [<lyaw> <lpitch>]
//        dyaw/dpitch (discrete turn) and lyaw/lpitch (contract 1.1 look, sauer convention) are
//        both a RATE (pass 3): lyaw/8 and lpitch/8 are added before each of the
//        step's 8 engine frames, never assigned in one frame (Stage 3 ruling R10).
//   shot <path>                                 render one frame and write a binary PPM
//   quit

#include "game.h"
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <stdarg.h>

// engine side (engine/engine.h is not included by fpsgame)
extern int curtime, lastmillis, elapsedtime, totalmillis;
extern int screenw, screenh;
extern float curfov, fovy, aspect;
extern int mainmenu;
extern bool nosound;
extern bool inbetweenframes, renderedframe;
extern void updatetime();
extern void serverslice(bool dedicated, uint timeout);
extern void checksleep(int millis);
extern void recomputecamera();
extern void setcammatrix();
extern void updateparticles();
extern void gl_drawframe();
extern void swapbuffers(bool overlay);

namespace server
{
    extern void forcemap(const char *map, int mode);
    namespace aiman { extern void clearai(); extern bool addai(int skill, int limit); }
}
namespace game
{
    extern void nextweapon(int dir, bool force);
    extern void respawn();
    extern void pickgamespawn(fpsent *d);
}

namespace ai { extern int updatemillis, iteration, itermillis; }

using namespace game;

// a tiny growable string (ustr's <new> clashes with the engine's placement new)
struct ustr
{
    char *d; size_t n, cap;
    static const size_t npos = (size_t)-1;
    ustr() : d(NULL), n(0), cap(0) { reserve(64); d[0] = 0; }
    ustr(const ustr &o) : d(NULL), n(0), cap(0) { reserve(o.n + 1); memcpy(d, o.d, o.n + 1); n = o.n; }
    ustr(const char *s) : d(NULL), n(0), cap(0) { reserve(64); d[0] = 0; *this += s; }
    ~ustr() { free(d); }
    ustr &operator=(const ustr &o) { if(this != &o) { n = 0; append(o.d, o.n); } return *this; }
    void reserve(size_t c) { if(c > cap) { cap = c * 2; d = (char *)realloc(d, cap); } }
    void append(const char *s, size_t k) { reserve(n + k + 1); memcpy(d + n, s, k); n += k; d[n] = 0; }
    ustr &operator+=(const char *s) { append(s, strlen(s)); return *this; }
    ustr &operator+=(const ustr &o) { append(o.d, o.n); return *this; }
    bool empty() const { return n == 0; }
    void clear() { n = 0; d[0] = 0; }
    size_t size() const { return n; }
    const char *c_str() const { return d; }
    const char *data() const { return d; }
    char operator[](size_t i) const { return d[i]; }
    size_t find(char c) const { const char *p = (const char *)memchr(d, c, n); return p ? (size_t)(p - d) : npos; }
    ustr substr(size_t a, size_t k) const { ustr r; r.append(d + a, k); return r; }
    void erase(size_t a, size_t k = npos) { if(k == npos || a + k > n) k = n - a; memmove(d + a, d + a + k, n - a - k + 1); n -= k; }
};


// observer callbacks, called from the guarded lines apply.sh adds to fpsgame
namespace game
{
    void (*ufa_cb_damaged)(int damage, fpsent *d, fpsent *actor) = NULL;
    void (*ufa_cb_killed)(fpsent *d, fpsent *actor) = NULL;
}
namespace entities { void (*ufa_cb_pickup)(int n, fpsent *d) = NULL; }

static int ufa_listen = -1, ufa_conn = -1;

// Particles, decals and lightning draw from a private stream when armed. Their number depends on
// the particle pool and on the view, and they would otherwise share the rules' RNG.
// Disarmed, ufa_fxrandom() is randomMT() and the shipped stream is unchanged.
static bool ufa_armed = false;
static uint ufa_fx = 1;
uint ufa_fxrandom()
{
    if(!ufa_armed) return randomMT();
#ifdef UFA_TRACE
    { static int shared = -1; if(shared < 0) shared = getenv("UFA_SHARED_FX") ? 1 : 0; if(shared) return randomMT(); }
#endif
    ufa_fx ^= ufa_fx << 13; ufa_fx ^= ufa_fx >> 17; ufa_fx ^= ufa_fx << 5;   // xorshift32
    return ufa_fx;
}

#ifdef UFA_TRACE
// development only (dev/mk_trace.sh): one line per engine frame with the rules' RNG count and
// the state of every body, one line per RNG draw with its caller.
extern void (*ufa_rng_tap)(void *);
static FILE *ufa_tf = NULL;
static long long ufa_tn = 0;
static void trace_tap(void *ra) { ufa_tn++; if(ufa_tf) fprintf(ufa_tf, "R %p\n", ra); }
static void trace_vec(const vec &v) { fprintf(ufa_tf, " %a %a %a", v.x, v.y, v.z); }
static void trace_frame(long long tick)
{
    if(!ufa_tf) return;
    fprintf(ufa_tf, "F %lld n %lld lm %d tm %d\n", tick, ufa_tn, lastmillis, totalmillis);
    loopv(players)
    {
        fpsent *d = players[i];
        fprintf(ufa_tf, "P %d st %d hp %d ar %d g %d", d->clientnum, d->state, d->health, d->armour, d->gunselect);
        trace_vec(d->o); trace_vec(d->vel); trace_vec(d->falling);
        fprintf(ufa_tf, " %a %a %d %d %d %d %d", d->yaw, d->pitch, d->move, d->strafe, d->jumping, d->physstate, d->timeinair);
        if(d->ai)
        {
            fprintf(ufa_tf, " AI en %d tn %d pref %d", d->ai->enemy, d->ai->targnode, d->ai->weappref);
            fprintf(ufa_tf, " %a %a", d->ai->targyaw, d->ai->targpitch);
            loopj(3) fprintf(ufa_tf, " %a %a", d->ai->views[j], d->ai->aimrnd[j]);
            trace_vec(d->ai->target); trace_vec(d->ai->spot);
            fprintf(ufa_tf, " st %d", d->ai->state.length());
            loopvj(d->ai->state) fprintf(ufa_tf, " %d/%d/%d", d->ai->state[j].type, d->ai->state[j].targtype, d->ai->state[j].target);
        }
        fputc('\n', ufa_tf);
    }
}
#endif
static ustr ufa_inbuf;
static long long ufa_step_index = 0;   // control steps since reset
static long long ufa_tick = 0;         // engine frames since reset
static int ufa_reset_millis = 0;
static ustr ufa_events;         // JSON objects joined by commas, current step

// ------------------------------------------------------------------ io
static bool ufa_readline(ustr &line)
{
    for(;;)
    {
        size_t nl = ufa_inbuf.find('\n');
        if(nl != ustr::npos)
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

static void ufa_send(const ustr &s)
{
    ustr out = s; out += "\n";
    size_t off = 0;
    while(off < out.size())
    {
        ssize_t n = send(ufa_conn, out.data()+off, out.size()-off, 0);
        if(n <= 0) return;
        off += n;
    }
}

static void app(ustr &s, const char *fmt, ...)
{
    char buf[2048];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    s += buf;
}

// ------------------------------------------------------------------ events
static void ev(const char *type, int source, int target, double amount, const char *detail)
{
    if(!ufa_events.empty()) ufa_events += ",";
    app(ufa_events, "{\"type\":\"%s\",\"tick\":%lld,\"source\":", type, ufa_tick);
    if(source == INT_MIN) ufa_events += "null"; else app(ufa_events, "%d", source);
    ufa_events += ",\"target\":";
    if(target == INT_MIN) ufa_events += "null"; else app(ufa_events, "%d", target);
    ufa_events += ",\"amount\":";
    if(amount < 0) ufa_events += "null"; else app(ufa_events, "%g", amount);
    ufa_events += ",\"detail\":";
    ufa_events += detail ? detail : "null";
    ufa_events += "}";
}

static void cb_damaged(int damage, fpsent *d, fpsent *actor)
{
    if(!d || !actor) return;
    if((d->state!=CS_ALIVE && d->state != CS_LAGGED && d->state != CS_SPAWNING) || intermission) return;
    char det[200];
    bool friendly = d != actor && m_teammode && isteam(d->team, actor->team);
    snprintf(det, sizeof(det), "{\"health_after\":%d,\"armour_after\":%d,\"gun\":%d,\"self\":%s,\"friendly\":%s}",
             d->health, d->armour, actor->gunselect, d == actor ? "true" : "false", friendly ? "true" : "false");
    if(actor == player1 && d != player1)
    {
        ev("hit", actor->clientnum, d->clientnum, damage, det);
        ev("damage_dealt", actor->clientnum, d->clientnum, damage, det);
    }
    if(d == player1) ev("damage_taken", actor->clientnum, d->clientnum, damage, det);
}

static void cb_killed(fpsent *d, fpsent *actor)
{
    if(!d || !actor) return;
    if((d->state!=CS_ALIVE && d->state != CS_LAGGED && d->state != CS_SPAWNING) || intermission) return;
    bool friendly = d != actor && m_teammode && isteam(d->team, actor->team);
    if(actor == player1 && d != player1) ev("kill", actor->clientnum, d->clientnum, -1, friendly ? "{\"friendly\":true}" : NULL);
    if(d == player1)
    {
        // own explosives and hazards (the server sends the victim as actor for lava and falls) carry no killer
        if(d == actor) ev("death", INT_MIN, d->clientnum, -1, "{\"suicide\":true}");
        else ev("death", actor->clientnum, d->clientnum, -1, friendly ? "{\"friendly\":true}" : NULL);
    }
}

static void cb_pickup(int n, fpsent *d)
{
    if(d != player1 || !entities::ents.inrange(n)) return;
    char det[96];
    snprintf(det, sizeof(det), "{\"item_type\":%d,\"ent\":%d}", entities::ents[n]->type, n);
    ev("pickup", d->clientnum, INT_MIN, -1, det);
}

static int p_state = CS_DEAD, p_lastaction = 0;
// pass 3 fire rule: the action's previous fire, so the hook presses on a 0 to 1 edge, releases on
// 1 to 0 and does nothing while held, as the shipped "D" attack bind does (physics.cpp:2021).
// jump is edge-style in the contract (ufa/contract.py): every jump=1 step is one fresh press, so it
// keeps no previous state
static int ufa_prev_fire = 0;

static void diff_events()
{
    if(player1->lastaction != p_lastaction && player1->lastattackgun >= 0 && player1->lastattackgun < NUMGUNS)
    {
        char det[96];
        snprintf(det, sizeof(det), "{\"weapon\":\"%s\"}", guns[player1->lastattackgun].name);
        ev("weapon_fired", player1->clientnum, INT_MIN, -1, det);
    }
    if(p_state != CS_ALIVE && player1->state == CS_ALIVE) ev("respawn", INT_MIN, player1->clientnum, -1, NULL);
    p_state = player1->state;
    p_lastaction = player1->lastaction;
}

// ------------------------------------------------------------------ frames
static void ufa_pump_sdl()
{
    SDL_Event e;
    while(SDL_PollEvent(&e)) {}
}

static void ufa_render()
{
    if(mainmenu) return;
    inbetweenframes = false;       // same flags as the shipped loop around a drawn frame
    gl_drawframe();
    swapbuffers(true);
    renderedframe = inbetweenframes = true;
}

static void ufa_frame(int ms, bool render)
{
    elapsedtime = ms;
    curtime = ms;
    lastmillis += ms;
    totalmillis += ms;
    updatetime();
    if(lastmillis) game::updateworld();
    checksleep(lastmillis);
    serverslice(false, 0);
    recomputecamera();
    updateparticles();
    if(render) ufa_render();
    else setcammatrix();          // keeps worldpos (the aim point shoot() uses) current
    ufa_tick++;
    diff_events();
#ifdef UFA_TRACE
    trace_frame(ufa_tick);
#endif
}

static int step_ms(long long k)   // ms of control step k: round((k+1)*400/3) - round(k*400/3)
{
    long long a = (k*400 + 1)/3, b = ((k+1)*400 + 1)/3;
    return (int)(b - a);
}

// ------------------------------------------------------------------ state
static ustr state_json()
{
    ustr s;
    fpsent *p = player1;
    float fy = 2*atan(tan(curfov/2*RAD)/(screenw/(float)max(screenh,1)))/RAD;
    app(s, "{\"tick\":%lld,\"step\":%lld,\"millis\":%d,\"map\":\"%s\",\"mode\":%d,\"intermission\":%d,"
           "\"timeleft_ms\":%d,\"mainmenu\":%d,",
        ufa_tick, ufa_step_index, lastmillis - ufa_reset_millis, getclientmap(), gamemode,
        intermission ? 1 : 0, maplimit - lastmillis, mainmenu);
    app(s, "\"p\":{\"cn\":%d,\"o\":[%.4f,%.4f,%.4f],\"vel\":[%.4f,%.4f,%.4f],\"yaw\":%.4f,\"pitch\":%.4f,"
           "\"health\":%d,\"maxhealth\":%d,\"armour\":%d,\"armourtype\":%d,\"gun\":%d,\"gunname\":\"%s\","
           "\"ammo\":%d,\"state\":%d,\"frags\":%d,\"deaths\":%d,\"eyeheight\":%.3f,\"physstate\":%d,"
           "\"quad\":%d,\"totaldamage\":%d,\"totalshots\":%d,\"ammo_all\":[",
        p->clientnum, p->o.x, p->o.y, p->o.z, p->vel.x, p->vel.y, p->vel.z, p->yaw, p->pitch,
        p->health, p->maxhealth, p->armour, p->armourtype, p->gunselect,
        (p->gunselect >= 0 && p->gunselect < NUMGUNS) ? guns[p->gunselect].name : "?",
        p->ammo[p->gunselect], p->state, p->frags, p->deaths, p->eyeheight, p->physstate,
        p->quadmillis, p->totaldamage, p->totalshots);
    loopi(NUMGUNS) app(s, i ? ",%d" : "%d", p->ammo[i]);
    app(s, "]},\"fovx\":%.4f,\"fovy\":%.4f,\"aspect\":%.5f,", curfov, fy, screenw/(float)max(screenh,1));
    s += "\"others\":[";
    bool first = true;
    loopv(players)
    {
        fpsent *d = players[i];
        if(d == p) continue;
        vec hit;
        bool l = d->state == CS_ALIVE && p->state != CS_SPECTATOR && raycubelos(p->o, d->o, hit);
        app(s, "%s{\"cn\":%d,\"ai\":%d,\"name\":\"%s\",\"team\":\"%s\",\"o\":[%.4f,%.4f,%.4f],"
               "\"eyeheight\":%.3f,\"health\":%d,\"armour\":%d,\"state\":%d,\"los\":%d,\"yaw\":%.3f,"
               "\"frags\":%d,\"skill\":%d,\"gun\":%d,\"teammate\":%d}",
            first ? "" : ",", d->clientnum, d->aitype, d->name, d->team, d->o.x, d->o.y, d->o.z,
            d->eyeheight, d->health, d->armour, d->state, l ? 1 : 0, d->yaw, d->frags, d->skill,
            d->gunselect, (m_teammode && isteam(d->team, p->team)) ? 1 : 0);
        first = false;
    }
    s += "],\"events\":["; s += ufa_events; s += "]}";
    return s;
}

// ------------------------------------------------------------------ commands
static void settle(int frames) { loopi(frames) ufa_frame(17, false); }

static void do_reset(int seed, int mode, int nbots, int skill, const char *map)
{
    player1->attacking = false;
    player1->jumping = false;
    player1->move = player1->strafe = 0;
    // align the virtual clock so the phase of every timer is the same at every reset
    lastmillis = ((lastmillis / 60000) + 1) * 60000;
    totalmillis = ((totalmillis / 60000) + 1) * 60000;
    inbetweenframes = false;       // skip the loading-screen renders
    seedMT(seed);
    srand(seed);
    server::aiman::clearai();
    settle(5);
    server::forcemap(map, mode);
    if(!isconnected()) localconnect();
    for(int i = 0; i < 600 && (strcmp(getclientmap(), map) || mainmenu || player1->clientnum < 0); i++) ufa_frame(17, false);
    settle(10);
    seedMT(seed);
    srand(seed);
    ai::updatemillis = ai::itermillis = ai::iteration = 0;   // the bot think scheduler's phase
    // the spawn rating reads the agent's own previous position, so clear that history
    player1->o = vec(0, 0, 0);
    pickgamespawn(player1);
    player1->vel = vec(0, 0, 0);
    player1->falling = vec(0, 0, 0);
    loopi(nbots) server::aiman::addai(skill, -1);
    // let the bots be created, assigned to this client and spawned
    for(int i = 0; i < 600; i++)
    {
        ufa_frame(17, false);
        int alive = 0;
        loopvj(players) if(players[j] != player1 && players[j]->aitype != AI_NONE && players[j]->state == CS_ALIVE) alive++;
        if(alive >= nbots && player1->state == CS_ALIVE) break;
        if(player1->state == CS_DEAD) respawn();
    }
    inbetweenframes = true;
    ufa_frame(17, true);           // one rendered frame
    // everything random from here on, including the agent's spawn, follows the seed alone
    seedMT(seed);
    srand(seed);
    pickgamespawn(player1);
    player1->vel = vec(0, 0, 0);
    player1->falling = vec(0, 0, 0);
    recomputecamera();
    setcammatrix();
    ufa_fx = uint(seed)*2654435761U | 1;
    ufa_step_index = 0;
    ufa_tick = 0;
    ufa_reset_millis = lastmillis;
    ufa_events.clear();
#ifdef UFA_TRACE
    if(ufa_tf) { fprintf(ufa_tf, "RESET %d\n", seed); ufa_tn = 0; trace_frame(0); fflush(ufa_tf); }
#endif
    p_state = player1->state;
    p_lastaction = player1->lastaction;
    ufa_prev_fire = 0;   // every key is up after a reset
}

static void do_step(int mv, int st, float dyaw, float dpitch, int fire, int jump, int weap, int autorespawn, int render_every, float lyaw = 0, float lpitch = 0)
{
    ufa_events.clear();
    if(player1->state == CS_ALIVE && !intermission)
    {
        player1->move = mv; player1->strafe = st;
        if(weap) nextweapon(1, false);
    }
    else { player1->move = player1->strafe = 0; }
    // shipped `attack`: doattack(1) once per key down, doattack(0) once per key up. A press while dead
    // calls respawn() (attackspawn), which clears attacking; a held fire stays released until the next press
    fire = fire != 0;
    if(fire != ufa_prev_fire) doattack(fire != 0);
    if(player1->state == CS_DEAD && autorespawn) respawn();
    // shipped `jump` key down (physics.cpp:2020): each jump=1 step is one fresh press, canjump()
    // (jumpspawn) then jumping=true; the key is released after the step's frames, below
    if(jump && canjump()) player1->jumping = true;
    ufa_prev_fire = fire;
    // pass 3 (R10): the discrete turn and pitch are spread over the step's 8 frames like look,
    // delta/8 on each frame, never one snap; the adapter never sends both in one step
    lyaw += dyaw; lpitch += dpitch;
    int total = step_ms(ufa_step_index);
    for(int f = 0; f < 8; f++)
    {
        int ms = total / 8 + (f < total % 8 ? 1 : 0);
        if((lyaw != 0 || lpitch != 0) && player1->state == CS_ALIVE && !intermission)
        {
            player1->yaw += lyaw / 8;
            while(player1->yaw < 0) player1->yaw += 360;
            while(player1->yaw >= 360) player1->yaw -= 360;
            player1->pitch = clamp(player1->pitch + lpitch / 8, -90.0f, 90.0f);
        }
        ufa_frame(ms, render_every > 0 && f % render_every == 0);
    }
    player1->jumping = false;   // shipped `jump` key up: the press lasts one step, released between steps
    ufa_step_index++;
    ufa_pump_sdl();
}

static bool do_shot(const char *path)
{
    if(mainmenu) return false;
    inbetweenframes = false;
    gl_drawframe();
    int w = screenw, h = screenh;
    unsigned char *px = new unsigned char[w*h*3];
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, w, h, GL_RGB, GL_UNSIGNED_BYTE, px);
    swapbuffers(true);
    renderedframe = inbetweenframes = true;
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
    ufa_cb_damaged = cb_damaged;
    ufa_cb_killed = cb_killed;
    entities::ufa_cb_pickup = cb_pickup;
    ufa_armed = true;
    // offline: no master server registration, no server list refresh
    execute("mastername \"\"; updatemaster 0; autoupdateservers 0");
#ifdef UFA_TRACE
    { const char *tp = getenv("UFA_TRACE"); if(tp && *tp) { ufa_tf = fopen(tp, "w"); ufa_rng_tap = trace_tap; } }
#endif
    nosound = true;                                // SDL_mixer channels run on the wall clock and playsound draws from the game RNG
    int port = atoi(portstr);
    ufa_listen = socket(AF_INET, SOCK_STREAM, 0);
    int one = 1;
    setsockopt(ufa_listen, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    sockaddr_in a; memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET; a.sin_port = htons(port); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if(bind(ufa_listen, (sockaddr *)&a, sizeof(a)) < 0 || listen(ufa_listen, 1) < 0)
    { printf("ufa: cannot listen on %d\n", port); fflush(stdout); exit(3); }
    printf("ufa: listening on %d\n", port); fflush(stdout);
    settle(10);
    ufa_conn = accept(ufa_listen, NULL, NULL);
    setsockopt(ufa_conn, IPPROTO_TCP, 1 /*TCP_NODELAY*/, &one, sizeof(one));
    ustr line;
    while(ufa_readline(line))
    {
#ifdef UFA_TRACE
        if(ufa_tf) fflush(ufa_tf);
#endif
        char cmd[16] = {0};
        sscanf(line.c_str(), "%15s", cmd);
        if(!strcmp(cmd, "reset"))
        {
            int seed = 1, mode = 0, nb = 3, sk = 60; char map[128] = "complex";
            sscanf(line.c_str(), "%*s %d %d %d %d %127s", &seed, &mode, &nb, &sk, map);
            do_reset(seed, mode, nb, sk, map);
            ufa_send(state_json());
        }
        else if(!strcmp(cmd, "step"))
        {
            int mv = 0, st = 0, fire = 0, jump = 0, weap = 0, ar = 1, re = 0; float dy = 0, dp = 0, ly = 0, lp = 0;
            sscanf(line.c_str(), "%*s %d %d %f %f %d %d %d %d %d %f %f", &mv, &st, &dy, &dp, &fire, &jump, &weap, &ar, &re, &ly, &lp);
            do_step(mv, st, dy, dp, fire, jump, weap, ar, re, ly, lp);
            ufa_send(state_json());
        }
        else if(!strcmp(cmd, "shot"))
        {
            char path[512] = {0};
            sscanf(line.c_str(), "%*s %511s", path);
            ufa_send(do_shot(path) ? "{\"ok\":1}" : "{\"ok\":0}");
        }
        else if(!strcmp(cmd, "state")) ufa_send(state_json());
#ifdef UFA_TRACE
        else if(!strcmp(cmd, "exec")) { execute(line.c_str() + 5); ufa_send(state_json()); }   // development only
#endif
        else if(!strcmp(cmd, "quit")) { ufa_send("{\"ok\":1}"); break; }
        else ufa_send("{\"error\":\"unknown command\"}");
    }
    close(ufa_conn);
    close(ufa_listen);
    SDL_Quit();
    exit(0);    // skip writecfg(): hook runs never rewrite the working copy's config
}
