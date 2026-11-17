// ufa_hook.cpp: UFA T1 lockstep hook for Blue Nebula 1.6.1 (Red Eclipse 1.x, Cube 2 engine).
//
// Added to a WORKING COPY of the game source by hook/apply.sh. It is inert unless the
// environment variable UFA_PORT is set: every entry point below returns at once when the
// hook is not armed, so the shipped real-time loop, clock and rendering run unchanged.
//
// When armed:
//  * the engine clock (getclockmillis) returns a VIRTUAL clock that the hook advances by a
//    fixed number of milliseconds per main-loop iteration, so game time is independent of
//    wall time (lockstep; the game runs as fast as the CPU allows);
//  * the main loop blocks at the top of each iteration until the controller has asked for
//    frames over one TCP connection (127.0.0.1:UFA_PORT, newline-delimited text commands,
//    one JSON reply line per command);
//  * a control step is 133 or 134 ms of game time (cumulative round(k*400/3)) split into
//    UFA_FRAMES engine frames (default 8); rendering is skipped except on frames the
//    controller asks for (aiming does not depend on rendering: game::recomputecamera
//    computes worldpos every frame).
//
// Commands:
//   reset <seed> <mode> <muts> <map>   change map through the game's own `mode`/`map` commands,
//                                      srand(seed), wait until the player is alive, reply state
//   step <move> <strafe> <dyaw> <dpitch> <fire> <jump> <crouch> <reload> <use> <nextweap> <render>
//                                      one control step; dyaw/dpitch in Cube degrees, applied
//                                      evenly over the step's frames
//   cmd <cubescript...>                execute a console command, reply {"ok":1}
//   shot <path>                        render one frame and save it with the engine's own
//                                      screenshot() (PNG), reply {"ok":1}
//   state                              reply state without advancing
//   quit
//
// Only reads and drives game state through the game's own functions; it changes no rule.

#include "game.h"
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <string>

extern void screenshot(char *sname);
extern int maxfps, menufps;
extern bool nosound;
extern void ufa_seed_rnd(uint s);   // shared/tools.cpp: the game's rnd() is a std::mt19937, not rand()
namespace physics { extern void doaction(int type, bool down); }
namespace ai { extern int avoidmillis, iteration, itermillis, itercount; }

#define UFA_NOAMT (-1e300)   // no amount (NaN tests are unreliable under -ffast-math)
static bool ufa_on = false;
static int ufa_listen = -1, ufa_conn = -1;
static std::string ufa_inbuf;
static int ufa_vclock = 0;              // virtual clock (ms)
static long long ufa_step_index = 0;    // control steps since reset
static long long ufa_tick = 0;          // engine frames since reset
static int ufa_reset_lastmillis = 0;
static int ufa_frames_per_step = 8;

// pending work for the main loop
static int ufa_frames_left = 0;         // frames still to run for the current command
static int ufa_frame_index = 0;         // frame index within a step
static int ufa_step_total_ms = 0;
static int ufa_mode = 0;                // 0 idle, 1 step, 2 reset, 3 shot
static int ufa_render_mask = 0;         // 1: render the last frame of the step, 2: render every frame
static bool ufa_render_now = false;
static float ufa_dyaw = 0, ufa_dpitch = 0;
static int ufa_jump = 0, ufa_reload = 0, ufa_use = 0;
static char ufa_shotpath[512] = "";
static bool ufa_shot_pending = false;
static int ufa_reset_seed = 1, ufa_reset_frames = 0;
static const int ufa_settle = 300;     // frames (5 s of game time) every reset settles for, so bots have joined

static std::string ufa_events;          // JSON objects joined by commas, for the current step
// contract 1.4: the switch UFA_C14, read once; every addition below runs only when it is set
static int ufa_c14_state = -1;          // -1 unknown, 0 off, 1 on
static int ufa_c14_style = 0;           // spree and multi-kill style bits of the agent's kills this step (switch only)
static int ufa_c14_outcome = -1;        // the game's own end of match announcement at intermission (switch only)
static bool ufa_c14()
{
    if(ufa_c14_state < 0)
    {
        const char *v = getenv("UFA_C14");
        ufa_c14_state = (v && !strcmp(v, "1")) ? 1 : 0;
    }
    return ufa_c14_state == 1;
}
// the game's own obituary words for the spree and multi-kill style bits (game.cpp killed)
static const struct { int bit; const char *name; } ufa_c14_styles[] = {
    { FRAG_SPREE1, "carnage" }, { FRAG_SPREE2, "slaughter" }, { FRAG_SPREE3, "massacre" }, { FRAG_SPREE4, "bloodbath" },
    { FRAG_MKILL1, "double-killing" }, { FRAG_MKILL2, "triple-killing" }, { FRAG_MKILL3, "multi-killing" }
};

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

static void jstr(std::string &s, const char *v)
{
    s += '"';
    for(const char *p = v ? v : ""; *p; p++)
    {
        unsigned char c = (unsigned char)*p;
        if(c == '"' || c == '\\') { s += '\\'; s += (char)c; }
        else if(c < 0x20 || c >= 0x7f) continue;   // drop colour codes and control bytes
        else s += (char)c;
    }
    s += '"';
}

static void who(char *buf, size_t n, gameent *d)
{
    if(!d) snprintf(buf, n, "null");
    else if(d == &game::player1) snprintf(buf, n, "\"player\"");
    else snprintf(buf, n, "\"c%d\"", d->clientnum);
}

static void ev(const char *type, const char *source, const char *target, double amount, const std::string &detail)
{
    if(!ufa_events.empty()) ufa_events += ",";
    app(ufa_events, "{\"type\":\"%s\",\"tick\":%lld,\"source\":%s,\"target\":%s,\"amount\":", type, ufa_tick, source, target);
    if(amount <= -1e299) ufa_events += "null"; else app(ufa_events, "%g", amount);
    ufa_events += ",\"detail\":";
    ufa_events += detail.empty() ? std::string("null") : detail;
    ufa_events += "}";
}

static const char *weapname(int w) { return isweap(w) ? weaptype[w].name : "none"; }

// cosmetic random stream, used by renderparticles.cpp and decal.cpp. Disarmed it is the shipped generator.
static uint ufa_fxstate = 1;
int ufa_fxrnd(int x)
{
    if(!ufa_on) return rnd(x);
    ufa_fxstate ^= ufa_fxstate << 13; ufa_fxstate ^= ufa_fxstate >> 17; ufa_fxstate ^= ufa_fxstate << 5;
    return x > 0 ? (int)((ufa_fxstate&0x7FFFFFFF)%(uint)x) : 0;
}

// the server only scores a frag across teams, so a same-team hit or kill must be visible to oracles
static bool friendly(gameent *d, gameent *v)
{
    return d && v && d != v && m_team(game::gamemode, game::mutators) && d->team == v->team;
}

// ------------------------------------------------------------------ game callbacks (guarded)
void ufa_hook_damage(gameent *d, gameent *v, int weap, int damage)
{
    if(!ufa_on || !d || damage <= 0) return;
    char src[32], tgt[32];
    who(src, sizeof(src), v); who(tgt, sizeof(tgt), d);
    std::string det;
    app(det, "{\"weapon\":\"%s\",\"health_after\":%d,\"friendly\":%s,\"self\":%s}", weapname(weap), d->health, friendly(d, v) ? "true" : "false",
        !v || v == d ? "true" : "false");
    if(v == &game::player1 && d != &game::player1)
    {
        ev("hit", src, tgt, damage, det);
        ev("damage_dealt", src, tgt, damage, det);
    }
    else if(d == &game::player1) ev("damage_taken", src, tgt, damage, det);
    else ev("damage_dealt", src, tgt, damage, det);
}

void ufa_hook_kill(gameent *d, gameent *v, int weap, int flags)
{
    if(!ufa_on || !d) return;
    char src[32], tgt[32];
    who(src, sizeof(src), v); who(tgt, sizeof(tgt), d);
    bool self = !v || v == d;      // the game names the victim as its own killer for suicides and hazards
    std::string det;
    app(det, "{\"weapon\":\"%s\",\"flags\":%d,\"self\":%s,\"friendly\":%s,\"lost\":%s,\"spawn\":%s,\"material\":%s}",
        weapname(weap), flags, self ? "true" : "false", friendly(d, v) ? "true" : "false", flags&HIT_LOST ? "true" : "false",
        flags&HIT_SPAWN ? "true" : "false", flags&HIT_MATERIAL ? "true" : "false");
    if(!self) ev("kill", src, tgt, UFA_NOAMT, det);   // nobody earns a kill for a self-inflicted death
    if(d == &game::player1) ev("death", self ? "null" : src, tgt, UFA_NOAMT, det);
}

void ufa_hook_pickup(gameent *d, int ent, int weap)
{
    if(!ufa_on || d != &game::player1) return;
    std::string det;
    app(det, "{\"ent\":%d,\"weapon\":\"%s\"}", ent, weapname(weap));
    ev("pickup", "\"player\"", "null", UFA_NOAMT, det);
}

// contract 1.4 callbacks, called from game.cpp only in the c14 build (c14/patch_source_c14.py)
void ufa_hook_c14_style(gameent *d, gameent *v, int style)
{
    if(ufa_on && ufa_c14())
    {
        // the server's style bits of a kill BY the agent of another body (sprees and multi-kills)
        if(d && v == &game::player1 && d != &game::player1) ufa_c14_style |= style&(FRAG_CHECK|FRAG_MULTI);
    }
}

void ufa_hook_c14_announce(int idx)
{
    if(ufa_on && ufa_c14())
    {
        // the first end of match announcement the game makes after it entered intermission
        // (scoreboard.cpp showscores); a round end announcement during play is not latched
        if(ufa_c14_outcome < 0 && gs_intermission(game::gamestate) && (idx == S_V_YOUWIN || idx == S_V_YOULOSE || idx == S_V_DRAW)) ufa_c14_outcome = idx;
    }
}

// ------------------------------------------------------------------ per-frame diff
static int p_state = -1, p_lastshoot = 0;
static void snap()
{
    p_state = game::player1.state;
    p_lastshoot = game::player1.lastshoot;
}
static void diff()
{
    gameent &p = game::player1;
    if(p.lastshoot != p_lastshoot && p.lastshoot)
    {
        std::string det; app(det, "{\"weapon\":\"%s\"}", weapname(p.weapselect));
        ev("weapon_fired", "\"player\"", "null", UFA_NOAMT, det);
    }
    if(p_state != CS_ALIVE && p.state == CS_ALIVE && p_state >= 0) ev("respawn", "null", "\"player\"", UFA_NOAMT, "");
    snap();
}

// ------------------------------------------------------------------ state
static std::string state_json()
{
    std::string s;
    gameent &p = game::player1;
    app(s, "{\"tick\":%lld,\"step\":%lld,\"millis\":%d,\"map\":", ufa_tick, ufa_step_index, lastmillis - ufa_reset_lastmillis);
    jstr(s, mapname);
    app(s, ",\"gamemode\":%d,\"mutators\":%d,\"gamestate\":%d,\"playing\":%d,\"intermission\":%d,\"timeremaining_s\":%d,\"team_mode\":%d,",
        game::gamemode, game::mutators, game::gamestate, gs_playing(game::gamestate) ? 1 : 0,
        gs_intermission(game::gamestate) ? 1 : 0, game::timeremaining, m_team(game::gamemode, game::mutators) ? 1 : 0);
    int w = p.weapselect;
    app(s, "\"p\":{\"cn\":%d,\"o\":[%.4f,%.4f,%.4f],\"height\":%.4f,\"vel\":[%.4f,%.4f,%.4f],\"falling\":[%.4f,%.4f,%.4f],"
           "\"yaw\":%.4f,\"pitch\":%.4f,\"health\":%d,\"maxhealth\":%d,\"weap\":%d,\"weapname\":\"%s\",\"ammo\":%d,"
           "\"ammomax\":%d,\"state\":%d,\"team\":%d,\"frags\":%d,\"deaths\":%d,\"points\":%d,\"crouch\":%d,\"zoom\":%d,\"actortype\":%d},",
        p.clientnum, p.o.x, p.o.y, p.o.z, p.height, p.vel.x, p.vel.y, p.vel.z, p.falling.x, p.falling.y, p.falling.z,
        p.yaw, p.pitch, p.health, m_health(game::gamemode, game::mutators, p.actortype), w, weapname(w),
        isweap(w) ? p.ammo[w] : -1, isweap(w) ? W(w, ammomax) : -1, p.state, p.team, p.frags, p.deaths, p.points,
        p.action[AC_CROUCH] ? 1 : 0, (isweap(w) && p.weapstate[w] == W_S_ZOOM) ? 1 : 0, p.actortype);
    app(s, "\"fovy\":%.4f,\"curfov\":%.4f,\"aspect\":%.5f,", fovy, curfov, aspect);
    if(ufa_c14())
    {
        // contract 1.4, observation only, in its own app() buffer: the game's own floor test
        // (physstate >= PHYS_SLOPE, physics.cpp), ladder and liquid flags (updatematerial), the
        // client's copy of the agent's spree, the style words of the agent's kills this step and
        // the latched end of match announcement
        app(s, "\"c14\":{\"v\":1,\"floor\":%d,\"ladder\":%d,\"liquid\":%d,\"spree\":%d,\"announced\":[",
            p.physstate >= PHYS_SLOPE ? 1 : 0, p.onladder ? 1 : 0, p.inliquid ? 1 : 0, p.spree);
        bool afirst = true;
        loopi(int(sizeof(ufa_c14_styles)/sizeof(ufa_c14_styles[0]))) if(ufa_c14_style&ufa_c14_styles[i].bit)
        {
            if(!afirst) s += ",";
            afirst = false;
            app(s, "\"%s\"", ufa_c14_styles[i].name);
        }
        app(s, "],\"outcome\":%s},", ufa_c14_outcome == S_V_YOUWIN ? "\"youwin\"" : (ufa_c14_outcome == S_V_YOULOSE ? "\"youlose\"" : (ufa_c14_outcome == S_V_DRAW ? "\"draw\"" : "null")));
    }
    s += "\"actors\":[";
    bool first = true;
    loopv(game::players)
    {
        gameent *d = game::players[i];
        if(!d || d == &p) continue;
        vec hit;
        bool l = d->state == CS_ALIVE && p.state == CS_ALIVE && raycubelos(p.o, d->o, hit);
        if(!first) s += ",";
        first = false;
        app(s, "{\"cn\":%d,\"name\":", d->clientnum);
        jstr(s, d->name);
        app(s, ",\"actortype\":%d,\"team\":%d,\"o\":[%.4f,%.4f,%.4f],\"height\":%.4f,\"yaw\":%.3f,\"health\":%d,\"state\":%d,"
               "\"los\":%d,\"frags\":%d,\"weap\":%d}",
            d->actortype, d->team, d->o.x, d->o.y, d->o.z, d->height, d->yaw, d->health, d->state, l ? 1 : 0, d->frags, d->weapselect);
    }
    s += "],\"events\":[" + ufa_events + "]}";
    return s;
}

// ------------------------------------------------------------------ helpers
static int step_ms(long long k)   // ms of control step k: round((k+1)*400/3) - round(k*400/3)
{
    long long a = (k*400 + 1)/3, b = ((k+1)*400 + 1)/3;
    return (int)(b - a);
}

static void fixangles()
{
    gameent &p = game::player1;
    while(p.yaw < 0.0f) p.yaw += 360.0f;
    while(p.yaw >= 360.0f) p.yaw -= 360.0f;
    if(p.pitch > 89.9f) p.pitch = 89.9f;
    if(p.pitch < -89.9f) p.pitch = -89.9f;
}

static void try_spawn()
{
    gameent &p = game::player1;
    if(p.state == CS_ALIVE) return;
    execute("cleargui 1");
    if(p.state == CS_SPECTATOR) execute("spectate 0");
    else game::respawn(&p);
}

// ------------------------------------------------------------------ command dispatch
// returns true when the command scheduled frames (reply deferred), false when replied already
static bool dispatch(const std::string &line)
{
    char cmd[16] = {0};
    sscanf(line.c_str(), "%15s", cmd);
    gameent &p = game::player1;
    if(!strcmp(cmd, "reset"))
    {
        int seed = 1, mode = 2, muts = 0; char map[128] = "abuse";
        sscanf(line.c_str(), "%*s %d %d %d %127s", &seed, &mode, &muts, map);
        ufa_reset_seed = seed;
        srand(seed); ufa_seed_rnd((uint)seed);
        // same clock phase on every reset, and lastmillis equal to totalmillis (a jump through
        // updatetimer is capped at 200 ms and would leave lastmillis at a run dependent offset)
        lastmillis = totalmillis = ufa_vclock = (max(lastmillis, totalmillis)/100000 + 1)*100000;
        p.move = p.strafe = 0;
        loopi(AC_TOTAL) p.action[i] = false;
        defformatstring(c, "mode %d %d; map %s", mode, muts, map);
        execute(c);
        ufa_mode = 2; ufa_reset_frames = 0; ufa_frames_left = 1; ufa_frame_index = 0;
        ufa_events.clear();
        if(ufa_c14())
        {
            ufa_c14_style = 0;
            ufa_c14_outcome = -1;
        }
        return true;
    }
    if(!strcmp(cmd, "step"))
    {
        int mv = 0, st = 0, fire = 0, jump = 0, crouch = 0, reload = 0, use = 0, nw = 0, render = 0;
        float dy = 0, dp = 0;
        sscanf(line.c_str(), "%*s %d %d %f %f %d %d %d %d %d %d %d", &mv, &st, &dy, &dp, &fire, &jump, &crouch, &reload, &use, &nw, &render);
        ufa_events.clear();
        if(ufa_c14())
        {
            ufa_c14_style = 0;
        }
        bool alive = p.state == CS_ALIVE && gs_playing(game::gamestate);
        p.move = alive ? clamp(mv, -1, 1) : 0;
        p.strafe = alive ? clamp(st, -1, 1) : 0;
        ufa_dyaw = alive ? dy / ufa_frames_per_step : 0;
        ufa_dpitch = alive ? dp / ufa_frames_per_step : 0;
        if(alive)
        {
            if(nw) execute("weapon -1 1");
            physics::doaction(AC_PRIMARY, fire != 0);
            physics::doaction(AC_CROUCH, crouch != 0);
            if(jump) physics::doaction(AC_JUMP, true);
            if(reload) physics::doaction(AC_RELOAD, true);
            if(use) physics::doaction(AC_USE, true);
        }
        else
        {
            loopi(AC_TOTAL) p.action[i] = false;
            if(fire || jump) try_spawn();
        }
        ufa_jump = jump; ufa_reload = reload; ufa_use = use;
        ufa_render_mask = render;
        ufa_step_total_ms = step_ms(ufa_step_index);
        ufa_mode = 1; ufa_frames_left = ufa_frames_per_step; ufa_frame_index = 0;
        return true;
    }
    if(!strcmp(cmd, "cmd"))
    {
        const char *c = line.c_str() + 3;
        while(*c == ' ') c++;
        execute(c);
        ufa_send("{\"ok\":1}");
        return false;
    }
    if(!strcmp(cmd, "shot"))
    {
        ufa_shotpath[0] = 0;
        sscanf(line.c_str(), "%*s %511s", ufa_shotpath);
        ufa_shot_pending = true;
        ufa_mode = 3; ufa_frames_left = 1; ufa_frame_index = 0;
        return true;
    }
    if(!strcmp(cmd, "state")) { ufa_send(state_json()); return false; }
    if(!strcmp(cmd, "quit"))
    {
        ufa_send("{\"ok\":1}");
        close(ufa_conn); close(ufa_listen);
        SDL_Quit();
        _exit(0);    // skip writecfg(): the working copy's config is not rewritten by hook runs
    }
    ufa_send("{\"error\":\"unknown command\"}");
    return false;
}

// ------------------------------------------------------------------ engine entry points
bool ufa_hook_clock(int &millis)
{
    if(!ufa_on) return false;
    millis = ufa_vclock;
    return true;
}

bool ufa_hook_render()
{
    if(!ufa_on) return true;
    if(!ufa_render_now)
    {
        // game::render() and renderavatar() are the only callers of gameent::cleartags(). The hit
        // zones (head, torso, limbs), the muzzle and the origin are tags cached until cleared, so
        // on a skipped frame they would stay frozen where they were first computed: shots would
        // leave from the old muzzle and hit the old body. Clearing them here lets the game
        // recompute its own geometric defaults from gameent::hitboxes() and muzzlepos().
        game::player1.cleartags();
        loopv(game::players) if(game::players[i]) game::players[i]->cleartags();
    }
    return ufa_render_now;
}

void ufa_hook_postdraw()
{
    if(!ufa_on || !ufa_shot_pending) return;
    ufa_shot_pending = false;
    screenshot(ufa_shotpath);
}

void ufa_hook_init()
{
    const char *portstr = getenv("UFA_PORT");
    if(!portstr || !*portstr) return;              // disarmed: shipped behaviour
    const char *fs = getenv("UFA_FRAMES");
    if(fs && atoi(fs) > 0) ufa_frames_per_step = atoi(fs);
    int port = atoi(portstr);
    ufa_listen = socket(AF_INET, SOCK_STREAM, 0);
    int one = 1;
    setsockopt(ufa_listen, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    sockaddr_in a; memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET; a.sin_port = htons(port); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if(bind(ufa_listen, (sockaddr *)&a, sizeof(a)) < 0 || listen(ufa_listen, 1) < 0)
    { printf("ufa: cannot listen on %d\n", port); fflush(stdout); _exit(3); }
    maxfps = 0; menufps = 0;                       // limitfps() would otherwise add real sleeps to the clock
    nosound = true;                                // SDL_mixer channels run on the wall clock, and starting a sound draws from the game RNG
    // a fixed clock base: real loading time must not set the phase of anything in the game
    lastmillis = totalmillis = 100000;
    ufa_vclock = totalmillis;
    ufa_on = true;
    printf("ufa: listening on %d\n", port); fflush(stdout);
    ufa_conn = accept(ufa_listen, NULL, NULL);
    setsockopt(ufa_conn, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    snap();
}

// Called at the top of every main-loop iteration. Finishes the bookkeeping of the frame that
// just ran, replies when the current command's frames are done, then blocks for the next
// command if nothing is pending, and finally advances the virtual clock for the next frame.
void ufa_hook_frame()
{
    if(!ufa_on) return;
    static bool started = false;
    gameent &p = game::player1;
    if(started && ufa_mode != 0)
    {
        // a frame just ran
        ufa_tick++;
        diff();
        if(ufa_mode == 1)
        {
            if(ufa_frame_index == 0)
            {   // presses last one frame
                if(ufa_jump) physics::doaction(AC_JUMP, false);
                if(ufa_reload) physics::doaction(AC_RELOAD, false);
                if(ufa_use) physics::doaction(AC_USE, false);
            }
            ufa_frame_index++;
            if(--ufa_frames_left <= 0)
            {
                ufa_step_index++;
                ufa_mode = 0;
                ufa_send(state_json());
            }
        }
        else if(ufa_mode == 2)
        {
            ufa_reset_frames++;
            // the shared RNG is re-seeded every settle frame, so what map loading and the previous
            // episode consumed from it cannot reach the new episode
            uint fs = (uint)ufa_reset_seed * 2654435761u + (uint)ufa_reset_frames;
            srand(fs); ufa_seed_rnd(fs);
            // the bots' think schedule survives a map change; restart it so its phase is the same
            // in every episode
            ai::avoidmillis = ai::itermillis = totalmillis; ai::iteration = -1; ai::itercount = 0;
            int nact = 0;
            loopv(game::players) if(game::players[i] && game::players[i] != &p) nact++;
            bool ready = p.state == CS_ALIVE && gs_playing(game::gamestate) && ufa_reset_frames >= ufa_settle && nact > 0;
            if(!ready && ufa_reset_frames % 30 == 0) try_spawn();
            if(ready || ufa_reset_frames > 6000)
            {
                srand(ufa_reset_seed); ufa_seed_rnd((uint)ufa_reset_seed);
                ufa_step_index = 0;
                ufa_tick = 0;
                ufa_reset_lastmillis = lastmillis;
                ufa_events.clear();
                if(ufa_c14())
                {
                    ufa_c14_style = 0;
                    ufa_c14_outcome = -1;
                }
                if(!ready) ev("error", "null", "null", UFA_NOAMT, "{\"reason\":\"reset did not reach a live player\"}");
                snap();
                ufa_mode = 0;
                ufa_send(state_json());
            }
            else ufa_frames_left = 1;
        }
        else if(ufa_mode == 3)
        {
            ufa_mode = 0;
            ufa_send("{\"ok\":1}");
        }
    }
    started = true;
    std::string line;
    while(ufa_mode == 0)
    {
        if(!ufa_readline(line)) { SDL_Quit(); _exit(0); }   // controller went away
        dispatch(line);
    }
    // schedule the next frame
    int ms = 17;
    ufa_render_now = false;
    if(ufa_mode == 1)
    {
        int f = ufa_frame_index;
        ms = ufa_step_total_ms / ufa_frames_per_step + (f < ufa_step_total_ms % ufa_frames_per_step ? 1 : 0);
        if(p.state == CS_ALIVE)
        {
            p.yaw += ufa_dyaw; p.pitch += ufa_dpitch;
            fixangles();
        }
        ufa_render_now = ufa_render_mask >= 2 || (ufa_render_mask == 1 && ufa_frames_left == 1);
    }
    else if(ufa_mode == 3) { ms = 0; ufa_render_now = true; }
    ufa_vclock += ms;
}
