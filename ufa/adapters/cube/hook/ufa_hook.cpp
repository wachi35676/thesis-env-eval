// ufa_hook.cpp: UFA T1 lockstep hook for the Cube engine (2005_08_29).
//
// Added to a WORKING COPY of the game source by hook/apply.sh. It is inert unless the
// environment variable UFA_PORT is set: main.cpp calls ufa_hook_main() just before the
// game's own main loop, and that function returns immediately when UFA_PORT is unset,
// so the shipped real-time loop runs unchanged.
//
// When armed, it replaces the real-time main loop with a lockstep loop driven over one
// TCP connection (127.0.0.1:UFA_PORT, newline-delimited text commands, one JSON reply
// line per command). Game time is a virtual clock: every control step advances exactly
// 133 or 134 ms (cumulative round(k*400/3)), split into 8 engine frames, so the game
// runs as fast as the CPU allows and is independent of wall time.
//
// Commands:
//   reset <seed> <mode> <skill> <map>      load <map> in game mode <mode> through the game's own
//                                          map-change path, srand(seed), reply with state
//   step <move> <strafe> <dyaw> <dpitch> <fire> <jump> <weapon> <render_every> [<look>]
//                                          one control step; dyaw/dpitch in Cube degrees
//   shot <path>                            render one frame and write it as binary PPM
//   quit
//
// Only reads and drives game state through the game's own functions; it changes no rule.
// apply.sh adds two small instrument edits to the game source, both no-ops when disarmed:
// ufa_on_hit() in weapon.cpp hit() (who damaged whom, for honest attribution) and
// ufa_mphase() in clientextras.cpp renderclient() (the shipped animation phase comes from
// the entity's heap address, which reached the aim point through the depth buffer).

#include <string>          // system headers first: cube.h defines min/max/loop macros
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <stdarg.h>
#include <math.h>
#include "cube.h"

extern int framesinmap;
extern int scr_w, scr_h;
extern int fov;
extern bool intermission;
extern dvector monsters;
extern int numkilled, monstertotal, spawnremain;
extern void attack(bool on);
extern void jumpn(bool on);
extern void fixplayer1range();
extern bool los(float lx, float ly, float lz, float bx, float by, float bz, vec &v);

static int ufa_listen = -1, ufa_conn = -1;
static std::string ufa_inbuf;
static int vmillis = 1000;             // virtual game clock (ms)
static long long ufa_step_index = 0;   // control steps since reset
static long long ufa_tick = 0;         // engine frames since reset
static int ufa_reset_millis = 0;
static bool ufa_armed = false;
const int UFA_RENDER_EPOCH = 60000;    // rendering always sees time since reset plus this

static const char *gunname[NUMGUNS] = { "fist", "shotgun", "chaingun", "rocketlauncher", "rifle",
                                        "fireball", "iceball", "slimeball", "bite" };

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
    char buf[1024];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    s += buf;
}

// ------------------------------------------------------------------ events (per frame diff)
struct mon_snap { int health, state; };
static vector<mon_snap> msnap;
static int p_health = 0, p_armour = 0, p_state = 0, p_lastaction = 0, p_frags = 0;
static vector<uchar> esnap;
static std::string ufa_events;     // JSON objects joined by commas, for the current step
static bool ufa_level_loaded = false;

// who damaged whom in this engine frame, recorded by ufa_on_hit() from the game's own hit()
struct dmg_rec { dynent *victim, *attacker; int damage; };
static vector<dmg_rec> frame_hits;

void ufa_on_hit(int damage, dynent *d, dynent *at)
{
    if(!ufa_armed) return;
    dmg_rec r = { d, at, damage };
    frame_hits.add(r);
}

// the shipped renderclient() uses the entity's address as its animation phase
int ufa_mphase(dynent *d)
{
    if(!ufa_armed) return (int)(size_t)d;
    loopv(monsters) if(monsters[i]==d) return i*1237;
    return 0;
}

static int mon_index(dynent *d)
{
    loopv(monsters) if(monsters[i]==d) return i;
    return -1;
}

static void snap_all()
{
    msnap.setsize(0);
    loopv(monsters) { mon_snap m = { monsters[i]->health, monsters[i]->state }; msnap.add(m); }
    p_health = player1->health; p_armour = player1->armour; p_state = player1->state;
    p_lastaction = player1->lastaction; p_frags = player1->frags;
    esnap.setsize(0);
    loopv(ents) esnap.add(ents[i].spawned ? 1 : 0);
}

static void ev(const char *type, const char *source, const char *target, double amount, const char *detail)
{
    if(!ufa_events.empty()) ufa_events += ",";
    app(ufa_events, "{\"type\":\"%s\",\"tick\":%lld,\"source\":%s,\"target\":%s,\"amount\":",
        type, ufa_tick, source, target);
    if(amount != amount) ufa_events += "null"; else app(ufa_events, "%g", amount);
    ufa_events += ",\"detail\":";
    ufa_events += detail ? detail : "null";
    ufa_events += "}";
}

static void diff_events()
{
    char tgt[64], det[160];
    // player fired: shoot() stamps lastaction and sets lastattackgun=-1 when out of ammo
    if(player1->lastaction != p_lastaction && player1->lastattackgun >= 0)
    {
        snprintf(det, sizeof(det), "{\"weapon\":\"%s\"}", gunname[player1->lastattackgun]);
        ev("weapon_fired", "\"player\"", "null", NAN, det);
    }
    if(ufa_level_loaded)
    {
        ev("level_change", "null", "null", NAN, NULL);
        if(p_state == CS_DEAD && player1->state == CS_ALIVE) ev("respawn", "null", "\"player\"", NAN, NULL);
        frame_hits.setsize(0);
        snap_all();
        return;
    }
    // monsters: every damage record comes from the game's own hit(). Only damage whose
    // attacker is the player is a hit; monster infighting and a monster's own splash are not.
    char src[64];
    dynent *p_attacker = NULL;
    bool p_self = false;
    loopv(frame_hits)
    {
        dmg_rec &r = frame_hits[i];
        if(r.victim == player1)
        {
            p_attacker = r.attacker;
            if(r.attacker == player1) p_self = true;
            continue;
        }
        int mi = mon_index(r.victim);
        if(mi < 0) continue;                           // no other victim exists in SP modes
        dynent *m = r.victim;
        bool byp = r.attacker == player1;
        bool selfd = r.attacker == m;
        snprintf(tgt, sizeof(tgt), "\"m%d\"", mi);
        if(byp) snprintf(src, sizeof(src), "\"player\"");
        else snprintf(src, sizeof(src), "\"m%d\"", mon_index(r.attacker));
        snprintf(det, sizeof(det), "{\"monster\":\"%s\",\"attribution\":\"hit()\",\"attacker\":\"%s\",\"self_damage\":%s}",
                 m->name, byp ? "player" : "monster", selfd ? "true" : "false");
        if(byp) ev("hit", src, tgt, r.damage, det);
        ev("damage_dealt", src, tgt, r.damage, det);
        // the game only damages a living entity, so the last record on a now dead monster is the kill
        bool last = true;
        for(int j = i+1; j < frame_hits.length(); j++) if(frame_hits[j].victim == m) last = false;
        if(last && mi < msnap.length() && msnap[mi].state != CS_DEAD && m->state == CS_DEAD)
            ev("kill", src, tgt, NAN, det);
    }
    if(p_attacker == player1) snprintf(src, sizeof(src), "\"player\"");
    else if(p_attacker) snprintf(src, sizeof(src), "\"m%d\"", mon_index(p_attacker));
    else snprintf(src, sizeof(src), "null");
    const char *selfs = p_self ? "true" : "false";
    // player damage, death, respawn
    int dhp = (p_health + p_armour) - (player1->health + player1->armour);
    if(p_state == CS_ALIVE && player1->state == CS_ALIVE && dhp > 0)
    {
        snprintf(det, sizeof(det), "{\"health\":%d,\"armour\":%d,\"self_damage\":%s}", p_health - player1->health, p_armour - player1->armour, selfs);
        ev("damage_taken", src, "\"player\"", dhp, det);
    }
    if(p_state == CS_DEAD && player1->state == CS_ALIVE) ev("respawn", "null", "\"player\"", NAN, NULL);
    if(p_state == CS_ALIVE && player1->state == CS_DEAD)
    {
        snprintf(det, sizeof(det), "{\"health_before\":%d,\"self_damage\":%s}", p_health, selfs);
        ev("damage_taken", src, "\"player\"", p_health + p_armour, det);
        ev("death", src, "\"player\"", NAN, det);
    }
    // pickups: a map item stops being spawned while the player is alive
    if(player1->state == CS_ALIVE)
    {
        loopv(ents) if(i < esnap.length() && esnap[i] && !ents[i].spawned &&
                       ents[i].type >= I_SHELLS && ents[i].type <= I_QUAD)
        {
            snprintf(det, sizeof(det), "{\"item_type\":%d,\"ent\":%d}", ents[i].type, i);
            ev("pickup", "\"player\"", "null", NAN, det);
        }
    }
    frame_hits.setsize(0);
    snap_all();
}

// ------------------------------------------------------------------ frames
static void ufa_pump_sdl()
{
    SDL_Event e;
    while(SDL_PollEvent(&e)) {}
}

// Rendering reads the absolute clock (item spin and bob, water, model animation), and the
// depth buffer feeds the aim point. Draw with the clock at time since reset, so that the
// same step of the same episode gives the same depth whatever ran before it.
static void ufa_draw()
{
    int shift = ufa_reset_millis - UFA_RENDER_EPOCH;
    int saved = lastmillis;
    lastmillis -= shift;
    if(player1->lastaction) player1->lastaction -= shift;
    loopv(monsters) if(monsters[i]->lastaction) monsters[i]->lastaction -= shift;
    gl_drawframe(scr_w, scr_h, 30.0f);
    if(player1->lastaction) player1->lastaction += shift;
    loopv(monsters) if(monsters[i]->lastaction) monsters[i]->lastaction += shift;
    lastmillis = saved;
}

static void ufa_render()
{
    computeraytable(player1->o.x, player1->o.y);
    ufa_draw();
    readdepth(scr_w, scr_h);      // crosshair world target for shoot(), as in the shipped loop
    SDL_GL_SwapBuffers();
}

static void ufa_frame(int ms, bool render)
{
    if(render) ufa_render();
    vmillis += ms;
    cleardlights();
    int fim = framesinmap;
    updateworld(vmillis);
    if(!demoplayback) serverslice(vmillis/1000, 0);
    if(framesinmap < fim) { ufa_level_loaded = true; }
    framesinmap++;
    ufa_tick++;
    diff_events();
    ufa_level_loaded = false;
}

static int step_ms(long long k)   // ms of control step k: round((k+1)*400/3) - round(k*400/3)
{
    long long a = (k*400 + 1)/3, b = ((k+1)*400 + 1)/3;
    return (int)(b - a);
}

// ------------------------------------------------------------------ state
static std::string state_json()
{
    std::string s;
    dynent *p = player1;
    app(s, "{\"tick\":%lld,\"step\":%lld,\"millis\":%d,\"map\":\"%s\",\"mode\":%d,", ufa_tick, ufa_step_index,
        lastmillis - ufa_reset_millis, getclientmap(), gamemode);
    app(s, "\"p\":{\"o\":[%.4f,%.4f,%.4f],\"vel\":[%.4f,%.4f,%.4f],\"yaw\":%.4f,\"pitch\":%.4f,"
           "\"health\":%d,\"armour\":%d,\"armourtype\":%d,\"gun\":%d,\"ammo\":%d,\"state\":%d,"
           "\"frags\":%d,\"onfloor\":%d,\"inwater\":%d,\"eyeheight\":%.3f,\"quad\":%d,\"ammo_all\":[",
        p->o.x, p->o.y, p->o.z, p->vel.x, p->vel.y, p->vel.z, p->yaw, p->pitch,
        p->health, p->armour, p->armourtype, p->gunselect, p->ammo[p->gunselect], p->state,
        p->frags, p->onfloor ? 1 : 0, p->inwater ? 1 : 0, p->eyeheight, p->quadmillis);
    loopi(NUMGUNS) app(s, i ? ",%d" : "%d", p->ammo[i]);
    float fovy = (float)fov*scr_h/scr_w;                    // as gl_drawframe() computes it
    if(p->o.z < hdr.waterlevel-0.3f) fovy += (float)sin((lastmillis-ufa_reset_millis+UFA_RENDER_EPOCH)/1000.0)*2.0f;
    app(s, "]},\"fovy\":%.4f,\"aspect\":%.5f,", fovy, scr_w/(float)scr_h);
    s += "\"mon\":[";
    loopv(monsters)
    {
        dynent *m = monsters[i];
        vec v;
        bool l = m->state != CS_DEAD && los(p->o.x, p->o.y, p->o.z, m->o.x, m->o.y, m->o.z, v);
        app(s, "%s{\"i\":%d,\"t\":%d,\"name\":\"%s\",\"o\":[%.4f,%.4f,%.4f],\"health\":%d,\"state\":%d,"
               "\"ms\":%d,\"los\":%d,\"yaw\":%.3f,\"eh\":%.3f}",
            i ? "," : "", i, m->mtype, m->name, m->o.x, m->o.y, m->o.z, m->health, m->state,
            m->monsterstate, l ? 1 : 0, m->yaw, m->eyeheight);
    }
    app(s, "],\"numkilled\":%d,\"monstertotal\":%d,\"spawnremain\":%d,\"intermission\":%d,",
        numkilled, monstertotal, spawnremain, intermission ? 1 : 0);
    s += "\"events\":[" + ufa_events + "]}";
    return s;
}

// ------------------------------------------------------------------ commands
static void do_reset(int seed, int mode, int sk, const char *map)
{
    attack(false);
    jumpn(false);
    player1->move = player1->strafe = 0;
    vmillis = ((vmillis / 60000) + 1) * 60000;   // align the clock so phases match across resets
    lastmillis = vmillis;   // no 60 s curtime spike, and startmap()'s monsterclear() timers
                            // (nextmonster = lastmillis+10000) start from the aligned clock
    srand(seed);            // seed BEFORE the load: spawnplayer() picks the spawn spot with rnd()
    setvar("skill", sk);
    nextmode = mode;
    framesinmap = 1 << 28;
    changemap((char *)map);
    for(int i = 0; i < 2000 && framesinmap >= (1 << 27); i++) ufa_frame(17, false);
    srand(seed);
    ufa_frame(17, true);                         // one rendered frame: valid crosshair depth
    ufa_step_index = 0;
    ufa_tick = 0;
    ufa_reset_millis = lastmillis;
    ufa_events.clear();
    frame_hits.setsize(0);
    snap_all();
}

static void do_step(int mv, int st, float dyaw, float dpitch, int fire, int jump, int weap, int render_every, int look)
{
    ufa_events.clear();
    bool live = player1->state != CS_DEAD && !intermission;
    if(live)
    {
        player1->move = mv; player1->strafe = st;
        // contract 1.1 and pass 3: every view change, look AND the discrete turn and pitch
        // verbs, is a RATE applied as dyaw/8, dpitch/8 before each of the step's 8 engine
        // frames (ruling R10); no one-frame snap. The look flag is kept for the record only.
        (void)look;
        fixplayer1range();
    }
    else { player1->move = player1->strafe = 0; }
    if(weap) selectgun();
    if((bool)fire != player1->attacking) attack(fire != 0);   // attack(true) also respawns in SP
    jumpn(jump != 0);
    int total = step_ms(ufa_step_index);
    if(render_every < 1) render_every = 1;
    for(int f = 0; f < 8; f++)
    {
        int ms = total / 8 + (f < total % 8 ? 1 : 0);
        if(live && player1->state != CS_DEAD && !intermission)
        {
            player1->yaw += dyaw / 8.0f; player1->pitch += dpitch / 8.0f;
            fixplayer1range();   // Cube's own pitch limit, +-90
        }
        ufa_frame(ms, f % render_every == 0);
        if(f == 0) jumpn(false);   // a press, not a hold
    }
    ufa_step_index++;
    ufa_pump_sdl();
}

static bool do_shot(const char *path)
{
    ufa_draw();
    unsigned char *px = new unsigned char[scr_w*scr_h*3];
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, scr_w, scr_h, GL_RGB, GL_UNSIGNED_BYTE, px);
    SDL_GL_SwapBuffers();
    FILE *f = fopen(path, "wb");
    if(!f) { delete[] px; return false; }
    fprintf(f, "P6\n%d %d\n255\n", scr_w, scr_h);
    for(int y = scr_h - 1; y >= 0; y--) fwrite(px + y*scr_w*3, 1, scr_w*3, f);
    fclose(f);
    delete[] px;
    return true;
}

void ufa_hook_main()
{
    const char *portstr = getenv("UFA_PORT");
    if(!portstr || !*portstr) return;              // disarmed: shipped loop runs unchanged
    int port = atoi(portstr);
    ufa_armed = true;
    ufa_listen = socket(AF_INET, SOCK_STREAM, 0);
    int one = 1;
    setsockopt(ufa_listen, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    sockaddr_in a; memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET; a.sin_port = htons(port); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if(bind(ufa_listen, (sockaddr *)&a, sizeof(a)) < 0 || listen(ufa_listen, 1) < 0)
    { printf("ufa: cannot listen on %d\n", port); fflush(stdout); exit(3); }
    printf("ufa: listening on %d\n", port); fflush(stdout);
    // let the initial map (loaded by main) settle with a few frames
    for(int i = 0; i < 10; i++) ufa_frame(17, i == 9);
    ufa_conn = accept(ufa_listen, NULL, NULL);
    setsockopt(ufa_conn, IPPROTO_TCP, 1 /*TCP_NODELAY*/, &one, sizeof(one));
    std::string line;
    while(ufa_readline(line))
    {
        char cmd[16] = {0};
        sscanf(line.c_str(), "%15s", cmd);
        if(!strcmp(cmd, "reset"))
        {
            int seed = 1, mode = -1, sk = 3; char map[128] = "metl3";
            sscanf(line.c_str(), "%*s %d %d %d %127s", &seed, &mode, &sk, map);
            do_reset(seed, mode, sk, map);
            ufa_send(state_json());
        }
        else if(!strcmp(cmd, "step"))
        {
            int mv = 0, st = 0, fire = 0, jump = 0, weap = 0, re = 8, lk = 0; float dy = 0, dp = 0;
            sscanf(line.c_str(), "%*s %d %d %f %f %d %d %d %d %d", &mv, &st, &dy, &dp, &fire, &jump, &weap, &re, &lk);
            do_step(mv, st, dy, dp, fire, jump, weap, re, lk);
            ufa_send(state_json());
        }
        else if(!strcmp(cmd, "shot"))
        {
            char path[512] = {0};
            sscanf(line.c_str(), "%*s %511s", path);
            ufa_send(do_shot(path) ? "{\"ok\":1}" : "{\"ok\":0}");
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
    SDL_Quit();
    exit(0);    // skip writecfg(): the working copy's config is not rewritten by hook runs
}
