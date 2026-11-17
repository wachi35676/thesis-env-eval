// ufa_hook.cpp: UFA T1 lockstep hook for Red Eclipse 2.0.0 (Tesseract derived engine).
// Adapted from this study's Blue Nebula hook.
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

// A small byte string. shared/tools.h defines the placement operators new itself, which
// collides with libstdc++ <new>, so this file cannot use std::string.
struct Str
{
    char *d; size_t n, cap;
    Str() : d(NULL), n(0), cap(0) {}
    Str(const char *c) : d(NULL), n(0), cap(0) { append(c, strlen(c)); }
    Str(const Str &o) : d(NULL), n(0), cap(0) { append(o.d, o.n); }
    ~Str() { free(d); }
    Str &operator=(const Str &o) { if(this != &o) { n = 0; append(o.d, o.n); } return *this; }
    void append(const char *c, size_t m)
    {
        if(n + m + 1 > cap) { cap = (n + m + 1)*2; d = (char *)realloc(d, cap); }
        if(m) memcpy(d + n, c, m);
        n += m; d[n] = 0;
    }
    Str &operator+=(const char *c) { append(c, strlen(c)); return *this; }
    Str &operator+=(char c) { append(&c, 1); return *this; }
    Str &operator+=(const Str &o) { append(o.d ? o.d : "", o.n); return *this; }
    bool empty() const { return n == 0; }
    void clear() { n = 0; if(d) d[0] = 0; }
    size_t size() const { return n; }
    const char *data() const { return d ? d : ""; }
    const char *c_str() const { return d ? d : ""; }
    long find(char c) const { for(size_t i = 0; i < n; i++) if(d[i] == c) return (long)i; return -1; }
    Str substr(size_t a, size_t m) const { Str r; r.append(data() + a, m); return r; }
    void erase(size_t a, size_t m) { memmove(d + a, d + a + m, n - a - m + 1); n -= m; }
    void popback() { if(n) { n--; d[n] = 0; } }
    char last() const { return n ? d[n-1] : 0; }
};
static Str operator+(const char *a, const Str &b) { Str r(a); r += b; return r; }
static Str operator+(const Str &a, const char *b) { Str r(a); r += b; return r; }

extern void screenshot(char *sname);
extern int maxfps, menufps;
extern bool nosound;
namespace physics { extern void doaction(int type, bool down); }
namespace ai { extern int avoidmillis, iteration, itermillis, itercount; }

#define UFA_NOAMT (-1e300)   // no amount (NaN tests are unreliable under -ffast-math)
static bool ufa_on = false;
static int ufa_listen = -1, ufa_conn = -1;
static Str ufa_inbuf;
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
// fire and jump as sent on the previous step, so a dead agent spawns only on a press edge,
// as a held key in the shipped game gives one press (pass 3)
static int ufa_prev_fire = 0, ufa_prev_jump = 0;
// UFA_AUTORESPAWN=1: opt-in diagnostic, the pre pass 3 behaviour of a spawn attempt on every
// dead step without a press. Off by default: the shipped client spawns on a press.
static bool ufa_autorespawn = false;
static char ufa_shotpath[512] = "";
static bool ufa_shot_pending = false;
static int ufa_reset_seed = 1, ufa_reset_frames = 0;
static const int ufa_settle = 300;     // frames (5 s of game time) every reset settles for, so bots have joined

static Str ufa_events;          // JSON objects joined by commas, for the current step
// contract 1.4: the switch UFA_C14, read once; every addition below runs only when it is set
static int ufa_c14_state = -1;          // -1 unknown, 0 off, 1 on
static int ufa_c14_style = 0;           // spree and multi-kill style bits of the agent's kills this step (switch only)
static int ufa_c14_outcome = -1;        // the game's own end of match announcement at intermission (switch only)
static bool ufa_c14_prev_zoom = false;  // zoom input of the previous step (switch only)
static bool ufa_c14_zoom_down = false;  // a secondary press for zoom was delivered and not yet released (switch only)
static bool ufa_c14_drop = false;       // a drop press was delivered this step (switch only)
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
static bool ufa_readline(Str &line)
{
    for(;;)
    {
        long nl = ufa_inbuf.find('\n');
        if(nl >= 0)
        {
            line = ufa_inbuf.substr(0, nl);
            ufa_inbuf.erase(0, nl+1);
            if(!line.empty() && line.last()=='\r') line.popback();
            return true;
        }
        char buf[4096];
        ssize_t n = recv(ufa_conn, buf, sizeof(buf), 0);
        if(n <= 0) return false;
        ufa_inbuf.append(buf, n);
    }
}

static void ufa_send(const Str &s)
{
    Str out = s + "\n";
    size_t off = 0;
    while(off < out.size())
    {
        ssize_t n = send(ufa_conn, out.data()+off, out.size()-off, 0);
        if(n <= 0) return;
        off += n;
    }
}

static void app(Str &s, const char *fmt, ...)
{
    char buf[2048];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    s += buf;
}

static void jstr(Str &s, const char *v)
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
    else if(d == game::player1) snprintf(buf, n, "\"player\"");
    else snprintf(buf, n, "\"c%d\"", d->clientnum);
}

static void ev(const char *type, const char *source, const char *target, double amount, const Str &detail)
{
    if(!ufa_events.empty()) ufa_events += ",";
    app(ufa_events, "{\"type\":\"%s\",\"tick\":%lld,\"source\":%s,\"target\":%s,\"amount\":", type, ufa_tick, source, target);
    if(amount <= -1e299) ufa_events += "null"; else app(ufa_events, "%g", amount);
    ufa_events += ",\"detail\":";
    ufa_events += detail.empty() ? Str("null") : detail;
    ufa_events += "}";
}

static const char *weapname(int w) { return isweap(w) ? weaptype[w].name : "none"; }

// the server only scores a frag across teams, so a same-team hit or kill must be visible to oracles
static bool friendly(gameent *d, gameent *v)
{
    return d && v && d != v && m_team(game::gamemode, game::mutators) && d->team == v->team;
}

// cosmetic random stream, used by renderparticles.cpp and stain.cpp. Disarmed it is the shipped generator.
static uint ufa_fxstate = 1;
uint ufa_fxrandom()
{
    if(!ufa_on) return randomMT();
    ufa_fxstate ^= ufa_fxstate << 13; ufa_fxstate ^= ufa_fxstate >> 17; ufa_fxstate ^= ufa_fxstate << 5;
    return ufa_fxstate;
}

// ------------------------------------------------------------------ game callbacks (guarded)
void ufa_hook_damage(gameent *d, gameent *v, int weap, int damage)
{
    if(!ufa_on || !d || damage <= 0) return;
    char src[32], tgt[32];
    who(src, sizeof(src), v); who(tgt, sizeof(tgt), d);
    Str det;
    app(det, "{\"weapon\":\"%s\",\"health_after\":%d,\"friendly\":%s,\"self\":%s}", weapname(weap), d->health, friendly(d, v) ? "true" : "false", (!v || v == d) ? "true" : "false");
    if(v == game::player1 && d != game::player1)
    {
        ev("hit", src, tgt, damage, det);
        ev("damage_dealt", src, tgt, damage, det);
    }
    else if(d == game::player1) ev("damage_taken", src, tgt, damage, det);
    else ev("damage_dealt", src, tgt, damage, det);
}

void ufa_hook_kill(gameent *d, gameent *v, int weap, int flags)
{
    if(!ufa_on || !d) return;
    char src[32], tgt[32];
    who(src, sizeof(src), v); who(tgt, sizeof(tgt), d);
    bool self = !v || v == d;      // the game names the victim as its own killer for suicides and hazards
    Str det;
    app(det, "{\"weapon\":\"%s\",\"flags\":%d,\"self\":%s,\"friendly\":%s,\"lost\":%s,\"spawn\":%s,\"material\":%s}",
        weapname(weap), flags, self ? "true" : "false", friendly(d, v) ? "true" : "false", flags&HIT(LOST) ? "true" : "false",
        flags&HIT(SPAWN) ? "true" : "false", flags&HIT(MATERIAL) ? "true" : "false");
    if(!self) ev("kill", src, tgt, UFA_NOAMT, det);   // nobody earns a kill for a self-inflicted death
    if(d == game::player1) ev("death", self ? "null" : src, tgt, UFA_NOAMT, det);
}

// Amendment E6 (2026-11-06, ruling B2): a pickup by EVERY body is reported, with the taker as
// source ("player" for the agent, "c<cn>" for any other client). useeffects runs on this client for
// every N_ITEMACC (client.cpp), so a bot that retakes a respawned item inside one control step is
// now visible. Before E6 only the agent's own pickups were reported. Observation only.
void ufa_hook_pickup(gameent *d, int ent, int weap)
{
    if(!ufa_on || !d) return;
    char src[32];
    who(src, sizeof(src), d);
    Str det;
    app(det, "{\"ent\":%d,\"weapon\":\"%s\"}", ent, weapname(weap));
    ev("pickup", src, "null", UFA_NOAMT, det);
}

// contract 1.4 callbacks, called from game.cpp only in the c14 build (c14/patch_source_c14.py)
void ufa_hook_c14_style(gameent *d, gameent *v, int style)
{
    if(ufa_on && ufa_c14())
    {
        // the server's style bits of a kill BY the agent of another body (sprees and multi-kills)
        if(d && v == game::player1 && d != game::player1) ufa_c14_style |= style&(FRAG_CHECK|FRAG_MULTI);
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
    p_state = game::player1->state;
    p_lastshoot = game::player1->lastshoot;
}
static void diff()
{
    gameent &p = *game::player1;
    if(p.lastshoot != p_lastshoot && p.lastshoot)
    {
        // Amendment E4 (2026-11-06, ruling B2): name the weapon that actually fired. A slide or
        // kick (physics.cpp doshot with W_MELEE) sets lastshoot together with the melee weapon's
        // weapstate and weaptime (projs.cpp setweapstate then lastshoot), so when the melee state
        // carries this very shot time the shot was the melee, not the selected weapon.
        int fw = p.weapselect;
        if(p.weaptime[W_MELEE] == p.lastshoot && (p.weapstate[W_MELEE] == W_S_PRIMARY || p.weapstate[W_MELEE] == W_S_SECONDARY))
            fw = W_MELEE;
        Str det; app(det, "{\"weapon\":\"%s\"}", weapname(fw));
        ev("weapon_fired", "\"player\"", "null", UFA_NOAMT, det);
    }
    if(p_state != CS_ALIVE && p.state == CS_ALIVE && p_state >= 0) ev("respawn", "null", "\"player\"", UFA_NOAMT, "");
    snap();
}

// ------------------------------------------------------------------ state
static Str state_json()
{
    Str s;
    gameent &p = *game::player1;
    app(s, "{\"tick\":%lld,\"step\":%lld,\"millis\":%d,\"map\":", ufa_tick, ufa_step_index, lastmillis - ufa_reset_lastmillis);
    jstr(s, mapname);
    app(s, ",\"gamemode\":%d,\"mutators\":%d,\"gamestate\":%d,\"playing\":%d,\"intermission\":%d,\"timeremaining_s\":%d,\"team_mode\":%d,",
        game::gamemode, game::mutators, game::gamestate, gs_playing(game::gamestate) ? 1 : 0,
        gs_intermission(game::gamestate) ? 1 : 0, game::timeremaining, m_team(game::gamemode, game::mutators) ? 1 : 0);
    int w = p.weapselect;
    app(s, "\"p\":{\"cn\":%d,\"o\":[%.4f,%.4f,%.4f],\"height\":%.4f,\"vel\":[%.4f,%.4f,%.4f],\"falling\":[%.4f,%.4f,%.4f],"
           "\"yaw\":%.4f,\"pitch\":%.4f,\"health\":%d,\"maxhealth\":%d,\"weap\":%d,\"weapname\":\"%s\",\"ammo\":%d,"
           "\"ammomax\":%d,\"store\":%d,\"state\":%d,\"team\":%d,\"frags\":%d,\"deaths\":%d,\"points\":%d,\"crouch\":%d,\"zoom\":%d,\"actortype\":%d},",
        p.clientnum, p.o.x, p.o.y, p.o.z, p.height, p.vel.x, p.vel.y, p.vel.z, p.falling.x, p.falling.y, p.falling.z,
        p.yaw, p.pitch, p.health, p.gethealth(game::gamemode, game::mutators), w, weapname(w),
        isweap(w) ? p.weapammo[w][W_A_CLIP] : -1, isweap(w) ? W(w, ammoclip) : -1, isweap(w) ? p.weapammo[w][W_A_STORE] : -1, p.state, p.team, p.frags, p.deaths, p.points,
        p.action[AC_CROUCH] ? 1 : 0, (isweap(w) && p.weapstate[w] == W_S_ZOOM) ? 1 : 0, p.actortype);
    // fovy is only refreshed inside gl_drawframe, which the armed loop skips; game::fixview sets curfov
    float asp = float(screenw)/float(max(screenh, 1));
    app(s, "\"fovy\":%.4f,\"curfov\":%.4f,\"aspect\":%.5f,", 2*atan2(tan(curfov/2*RAD), asp)/RAD, curfov, asp);
    // contract 1.3 (injection pilot, 2026-11-05), observation only: the agent's reload state for
    // the selected weapon (weapons.cpp sets W_S_RELOAD and weapwait), and every weapon item entity
    // with the client's own copy of the server's spawned flag (N_ITEMSPAWN, N_ITEMACC)
    app(s, "\"reload\":%d,", (isweap(w) && p.weapstate[w] == W_S_RELOAD && !p.weapwaited(w, lastmillis)) ? 1 : 0);
    // Amendment E3 (2026-11-06, ruling B2), observation only: the game's own primary trigger
    // state (action[AC_PRIMARY], which a semi-automatic shot and death clear) and whether the
    // selected weapon has finished its current wait (game.h weapwaited: switch, item use, refire)
    app(s, "\"pheld\":%d,\"wready\":%d,", p.action[AC_PRIMARY] ? 1 : 0, (isweap(w) && p.weapwaited(w, lastmillis)) ? 1 : 0);
    // remaining spawn protection of the agent in ms, the game's own clientstate::protect()
    app(s, "\"protect\":%d,", p.protect(lastmillis, m_protect(game::gamemode, game::mutators)));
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
    s += "\"items\":[";
    {
        bool ifirst = true;
        loopv(entities::ents)
        {
            extentity &e = *entities::ents[i];
            if(e.type != WEAPON) continue;
            int attr = m_attr(e.type, e.attrs[0]);
            if(!ifirst) s += ",";
            ifirst = false;
            app(s, "{\"i\":%d,\"w\":\"%s\",\"o\":[%.4f,%.4f,%.4f],\"s\":%d}", i, weapname(attr), e.o.x, e.o.y, e.o.z, e.spawned() ? 1 : 0);
        }
    }
    s += "],";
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
    gameent &p = *game::player1;
    while(p.yaw < 0.0f) p.yaw += 360.0f;
    while(p.yaw >= 360.0f) p.yaw -= 360.0f;
    if(p.pitch > 89.9f) p.pitch = 89.9f;
    if(p.pitch < -89.9f) p.pitch = -89.9f;
}

static void try_spawn()
{
    gameent &p = *game::player1;
    if(p.state == CS_ALIVE) return;
    if(p.state == CS_SPECTATOR) execute("spectate 0");
    else game::respawn(&p);
}

// ------------------------------------------------------------------ command dispatch
// returns true when the command scheduled frames (reply deferred), false when replied already
static bool dispatch(const Str &line)
{
    char cmd[16] = {0};
    sscanf(line.c_str(), "%15s", cmd);
    gameent &p = *game::player1;
    if(!strcmp(cmd, "reset"))
    {
        int seed = 1, mode = 2, muts = 0; char map[128] = "auster";
        sscanf(line.c_str(), "%*s %d %d %d %127s", &seed, &mode, &muts, map);
        ufa_reset_seed = seed;
        srand(seed); seedMT((uint)seed);
        // same clock phase on every reset, and lastmillis equal to totalmillis (a jump through
        // updatetimer would be capped at 200 ms and leave lastmillis at a run dependent offset)
        lastmillis = totalmillis = ufa_vclock = (max(lastmillis, totalmillis)/100000 + 1)*100000;
        p.move = p.strafe = 0;
        loopi(AC_MAX) p.action[i] = false;
        ufa_prev_fire = ufa_prev_jump = 0;
        defformatstring(c, "mode %d %d; map %s", mode, muts, map);
        execute(c);
        ufa_mode = 2; ufa_reset_frames = 0; ufa_frames_left = 1; ufa_frame_index = 0;
        ufa_events.clear();
        if(ufa_c14())
        {
            ufa_c14_style = 0;
            ufa_c14_outcome = -1;
            ufa_c14_prev_zoom = ufa_c14_zoom_down = ufa_c14_drop = false;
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
            // fire is a held trigger (contract.py: held for the step) and follows a held key
            // (pass 3 follow-up): press on the 0 to 1 edge, hold while 1 (a semi-automatic shot
            // then clears the action itself, as with a held shipped key), release on 1 to 0.
            // jump is one press per jump=1 step (contract.py: edge-style) and lasts one frame.
            if(fire && !ufa_prev_fire) physics::doaction(AC_PRIMARY, true);
            else if(!fire && ufa_prev_fire) physics::doaction(AC_PRIMARY, false);
            physics::doaction(AC_CROUCH, crouch != 0);
            if(jump) physics::doaction(AC_JUMP, true);
            if(reload) physics::doaction(AC_RELOAD, true);
            if(use) physics::doaction(AC_USE, true);
        }
        else
        {
            loopi(AC_MAX) p.action[i] = false;
            if(ufa_autorespawn) try_spawn();   // opt-in diagnostic only
            else if(p.state != CS_ALIVE && ((fire && !ufa_prev_fire) || (jump && !ufa_prev_jump)))
            {
                // shipped path: a primary or jump press while the player cannot move calls
                // game::respawn() with its own death delay guard (physics.cpp doaction). A
                // spectator (the server's autospectate after 60 s dead) leaves through the
                // shipped console command `spectate 0`, which a player reaches from a menu.
                if(p.state == CS_SPECTATOR) execute("spectate 0");
                else physics::doaction(fire && !ufa_prev_fire ? AC_PRIMARY : AC_JUMP, true);
                loopi(AC_MAX) p.action[i] = false;
            }
        }
        if(ufa_c14())
        {
            // contract 1.4 zoom (held) and drop (pressed): two optional trailing fields, missing
            // means 0, through the game's own doaction. Zoom presses secondary only on the 0 to 1
            // edge and only while the selected weapon's secondary is the game's own zoom (W_C_ZOOM;
            // elsewhere secondary is an alternate attack), and releases it on 1 to 0, on a weapon
            // that does not zoom, or at death. Drop is released in the step's first frame.
            int zoom = 0, drop = 0;
            sscanf(line.c_str(), "%*s %*d %*d %*f %*f %*d %*d %*d %*d %*d %*d %*d %d %d", &zoom, &drop);
            bool zoomable = isweap(p.weapselect) && (W2(p.weapselect, cooked, true)&W_C_ZOOM) != 0;
            if(!alive) ufa_c14_zoom_down = false;
            else if(ufa_c14_zoom_down && (!zoom || !zoomable))
            {
                physics::doaction(AC_SECONDARY, false);
                ufa_c14_zoom_down = false;
            }
            else if(zoom && !ufa_c14_prev_zoom && !ufa_c14_zoom_down && zoomable)
            {
                physics::doaction(AC_SECONDARY, true);
                ufa_c14_zoom_down = true;
            }
            ufa_c14_drop = alive && drop != 0;
            if(ufa_c14_drop) physics::doaction(AC_DROP, true);
            ufa_c14_prev_zoom = zoom != 0;
        }
        ufa_prev_fire = fire != 0; ufa_prev_jump = jump != 0;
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
        // zones (head, torso, limbs) and the muzzle are tags cached until cleared, so on a skipped
        // frame they would stay frozen where they were first computed and shots would miss.
        // Clearing them here lets the game recompute its own geometric defaults.
        int n = game::numdynents();
        loopi(n)
        {
            gameent *d = (gameent *)game::iterdynents(i);
            if(d) d->cleartags();
        }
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
    const char *ar = getenv("UFA_AUTORESPAWN");
    ufa_autorespawn = ar && atoi(ar) != 0;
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
    gameent &p = *game::player1;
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
                if(ufa_c14())
                {
                    if(ufa_c14_drop) physics::doaction(AC_DROP, false);
                }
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
            srand(fs); seedMT(fs);
            // the bots' think schedule survives a map change; restart it so its phase is the same
            // in every episode
            ai::avoidmillis = ai::itermillis = totalmillis; ai::iteration = -1; ai::itercount = 0;
            int nact = 0;
            loopv(game::players) if(game::players[i] && game::players[i] != &p) nact++;
            bool ready = p.state == CS_ALIVE && gs_playing(game::gamestate) && ufa_reset_frames >= ufa_settle && nact > 0;
            // reset barrier only, before step 0: the episode starts with a live agent
            if(!ready && ufa_reset_frames % 30 == 0) try_spawn();
            if(ready || ufa_reset_frames > 6000)
            {
                srand(ufa_reset_seed); seedMT((uint)ufa_reset_seed);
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
    Str line;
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
