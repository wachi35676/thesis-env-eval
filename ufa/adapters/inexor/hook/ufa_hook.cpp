// ufa_hook.cpp: UFA T1 lockstep hook for the Inexor client (fork of Cube 2: Sauerbraten).
//
// Added to the BUILD TREE of the game source by hook/apply.sh. Inert unless UFA_PORT is set:
// engine/main.cpp calls ufa_hook_main() just before the shipped main loop, and it returns at once
// when UFA_PORT is unset, so the shipped loop runs. The observer callbacks that apply.sh adds to
// fpsgame (damaged, killed, pickupeffects) are NULL unless armed and only RECORD.
//
// Inexor removed the in-process local server of its parent game, so this game always runs as two
// programs: this client and inexor-core-server, talking the game's own ENet protocol over
// loopback. Armed, the client owns the clock. Each engine frame it runs the shipped client update,
// then tells the server hook over a TCP control connection to run one matching server frame and
// waits for it. A control step k advances round((k+1)*400/3) - round(k*400/3) ms (133 or 134),
// split into 8 engine frames. ENet's own clock is virtual in both programs.
//
// Commands (one JSON reply line each):
//   reset <seed> <mode> <nbots> <skill> <map>
//   step <move> <strafe> <dyaw> <dpitch> <fire> <jump> <weapon> <respawn> <render_every> [<lyaw> <lpitch>]
//        dyaw/dpitch are applied at the start of the step (discrete turn). lyaw/lpitch (contract 1.1
//        look, game convention) are a RATE: lyaw/8 and lpitch/8 are added before each of the
//        step's 8 engine frames, never assigned in one frame (ruling R10). Absent means 0.
//   shot <path>      render one frame, write a binary PPM
//   state, quit
#include <arpa/inet.h>
#include <limits.h>
#include <netinet/in.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>
#include <algorithm>
#include <cmath>
#include <string>

#include <enet/enet.h>
#include "SDL.h"
#include "SDL_opengl.h"
#include "inexor/client/gamemode/gamemode_client.hpp"
#include "inexor/client/network.hpp"
#include "inexor/engine/frame.hpp"
#include "inexor/engine/rendergl.hpp"
#include "inexor/engine/renderparticles.hpp"
#include "inexor/fpsgame/ai.hpp"
#include "inexor/fpsgame/client.hpp"
#include "inexor/fpsgame/entities.hpp"
#include "inexor/fpsgame/fps.hpp"
#include "inexor/fpsgame/fpsent.hpp"
#include "inexor/fpsgame/fpsstate.hpp"
#include "inexor/fpsgame/guns.hpp"
#include "inexor/fpsgame/weapon.hpp"
#include "inexor/gamemode/gamemode.hpp"
#include "inexor/physics/physics.hpp"
#include "inexor/shared/cube_loops.hpp"
#include "inexor/shared/ents.hpp"
#include "inexor/shared/tools.hpp"
#include "inexor/ui/legacy/menus.hpp"
#include "inexor/ui/screen/ScreenManager.hpp"
#include "inexor/util/legacy_time.hpp"

using inexor::rendering::screen::screen_manager;

extern bool ufa_time_armed;
extern enet_uint32 ufa_vt;
extern void connectserv(const char *servername, int serverport, const char *serverpassword, const char *mapwish, int modewish);
extern void checksleep(int millis);
extern void setcammatrix();
extern ENetHost *clienthost;
extern bool ufa_noparticles;
extern int lastphysframe, spawncycle;

namespace game
{
    extern void respawn(int gamemode);
    extern void nextweapon(int dir, bool force);
    extern void c2sinfo(bool force);
    extern fpsent *spawnstate(fpsent *d);
    void (*ufa_cb_damaged)(int damage, fpsent *d, fpsent *actor) = nullptr;
    void (*ufa_cb_killed)(fpsent *d, fpsent *actor) = nullptr;
}
namespace entities { void (*ufa_cb_pickup)(int n, fpsent *d) = nullptr; }
namespace ai { extern int updatemillis, iteration, itermillis; }

using namespace game;

static int ufa_conn = -1, ufa_ctrl = -1;
static std::string ufa_inbuf, ctrl_inbuf;
static long long ufa_step_index = 0, ufa_tick = 0;
static int ufa_reset_millis = 0, srv_gamemillis = 0, srv_reset_gamemillis = 0;
static std::string ufa_events;
static int ufa_sync_misses = 0;

// ------------------------------------------------------------------ io
static bool sockline(int fd, std::string &buf, std::string &line)
{
    for(;;)
    {
        size_t nl = buf.find('\n');
        if(nl != std::string::npos)
        {
            line = buf.substr(0, nl);
            buf.erase(0, nl + 1);
            if(!line.empty() && line.back() == '\r') line.pop_back();
            return true;
        }
        char tmp[4096];
        ssize_t n = recv(fd, tmp, sizeof(tmp), 0);
        if(n <= 0) return false;
        buf.append(tmp, n);
    }
}

static void sockall(int fd, const std::string &s)
{
    size_t off = 0;
    while(off < s.size())
    {
        ssize_t n = send(fd, s.data() + off, s.size() - off, 0);
        if(n <= 0) return;
        off += n;
    }
}

static void ufa_send(const std::string &s) { sockall(ufa_conn, s + "\n"); }

// one request and reply on the server control connection; returns the reply's integer
static unsigned srv_sent = 0;
static int srv(const char *fmt, ...)
{
    char buf[256];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    sockall(ufa_ctrl, buf);
    std::string line;
    if(!sockline(ufa_ctrl, ctrl_inbuf, line)) { printf("ufa: server control lost\n"); fflush(stdout); _exit(4); }
    int v = 0;
    sscanf(line.c_str(), "%*s %d %u", &v, &srv_sent);
    return v;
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

// called from the shipped damaged(); the N_DAMAGE path carries the server's own attribution
static void cb_damaged(int damage, fpsent *d, fpsent *actor)
{
    if(!d || !actor) return;
    if((d->state != CS_ALIVE && d->state != CS_LAGGED && d->state != CS_SPAWNING) || intermission) return;
    char det[192];
    snprintf(det, sizeof(det), "{\"health_after\":%d,\"armour_after\":%d,\"gun\":%d,\"self\":%s}",
             d->health, d->armour, actor->gunselect, d == actor ? "true" : "false");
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
    if((d->state != CS_ALIVE && d->state != CS_LAGGED && d->state != CS_SPAWNING) || intermission) return;
    if(actor == player1 && d != player1) ev("kill", actor->clientnum, d->clientnum, -1, nullptr);
    if(d == player1) ev("death", actor->clientnum, d->clientnum, -1, d == actor ? "{\"suicide\":true}" : nullptr);
}

static void cb_pickup(int n, fpsent *d)
{
    if(d != player1 || !entities::ents.inrange(n)) return;
    char det[96];
    snprintf(det, sizeof(det), "{\"item_type\":%d,\"ent\":%d}", entities::ents[n]->type, n);
    ev("pickup", d->clientnum, INT_MIN, -1, det);
}

static int p_state = CS_DEAD, p_lastaction = 0;

static void diff_events()
{
    if(player1->lastaction != p_lastaction && player1->lastattackgun >= 0 && player1->lastattackgun < NUMGUNS)
    {
        char det[96];
        snprintf(det, sizeof(det), "{\"weapon\":\"%s\"}", guns[player1->lastattackgun].name);
        ev("weapon_fired", player1->clientnum, INT_MIN, -1, det);
    }
    if(p_state != CS_ALIVE && player1->state == CS_ALIVE) ev("respawn", INT_MIN, player1->clientnum, -1, nullptr);
    p_state = player1->state;
    p_lastaction = player1->lastaction;
}

// ------------------------------------------------------------------ frames
// Drawing a frame draws from the game RNG (shadows, grass, sparkles), so a render or a screenshot
// would change the game. The stream is put back afterwards.
static void ufa_render()
{
    if(mainmenu) return;
    auto saved = inexor::util::random::generator;
    inbetweenframes = false;
    gl_drawframe();
    screen_manager.swapbuffers();
    renderedframe = inbetweenframes = true;
    inexor::util::random::generator = saved;
}

static void ufa_frame(int ms, bool render)
{
    elapsedtime = ms;
    curtime = ms;
    lastmillis += ms;
    totalmillis += ms;
    ufa_vt += ms;
    if(lastmillis) game::updateworld();
    checksleep(lastmillis);
    // Each side tells the other how many datagrams it has sent and waits for all of them before
    // it runs, so what a frame sees never depends on socket timing.
    srv_gamemillis = srv("t %d %u %u\n", ms, ufa_vt, clienthost ? (unsigned)clienthost->totalSentPackets : 0u);
    if(clienthost)
    {
        Uint32 t0 = SDL_GetTicks();
        while(clienthost->totalReceivedPackets < srv_sent)
        {
            enet_host_service(clienthost, nullptr, 0);     // queues, dispatches nothing
            if(SDL_GetTicks() - t0 > 2000) { ufa_sync_misses++; break; }
        }
    }
    recomputecamera();
    updateparticles();
    if(render) ufa_render();
    else setcammatrix();          // keeps worldpos (the aim point shoot() uses) current
    ufa_tick++;
    diff_events();
}

static int step_ms(long long k)
{
    long long a = (k * 400 + 1) / 3, b = ((k + 1) * 400 + 1) / 3;
    return (int)(b - a);
}

// ------------------------------------------------------------------ state
static std::string json_text(const char *t)
{
    std::string o;
    for(; *t; t++)
    {
        unsigned char c = (unsigned char)*t;
        if(c == '"' || c == '\\') { o += '\\'; o += (char)c; }
        else if(c >= 0x20 && c < 0x7f) o += (char)c;
    }
    return o;
}

static std::string state_json()
{
    std::string s;
    fpsent *p = player1;
    int sw = screen_manager.screenw, sh = std::max(screen_manager.screenh, 1);
    float fy = 2 * atan(tan(curfov / 2 * RAD) / (sw / (float)sh)) / RAD;
    app(s, "{\"tick\":%lld,\"step\":%lld,\"millis\":%d,\"server_gamemillis\":%d,\"map\":\"%s\",\"mode\":%d,\"intermission\":%d,"
           "\"timeleft_ms\":%d,\"mainmenu\":%d,\"connected\":%d,\"sync_misses\":%d,",
        ufa_tick, ufa_step_index, lastmillis - ufa_reset_millis, srv_gamemillis - srv_reset_gamemillis,
        getclientmap(), (int)gamemode, intermission ? 1 : 0, maplimit - lastmillis, (int)mainmenu, connected ? 1 : 0, ufa_sync_misses);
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
    { auto g = inexor::util::random::generator; app(s, "]},\"rng\":%u,", (unsigned)g()); }
    app(s, "\"fovx\":%.4f,\"fovy\":%.4f,\"aspect\":%.5f,", (float)curfov, fy, sw / (float)sh);
    s += "\"others\":[";
    bool first = true;
    loopv(players)
    {
        fpsent *d = players[i];
        if(d == p) continue;
        vec hit;
        bool l = d->state == CS_ALIVE && p->state != CS_SPECTATOR && raycubelos(p->o, d->o, hit);
        app(s, "%s{\"cn\":%d,\"ai\":%d,\"name\":\"%s\",\"team\":\"%s\",\"o\":[%.4f,%.4f,%.4f],"
               "\"eyeheight\":%.3f,\"health\":%d,\"armour\":%d,\"state\":%d,\"los\":%d,\"yaw\":%.6f,\"pitch\":%.6f,\"vel\":[%.5f,%.5f,%.5f],"
               "\"frags\":%d,\"skill\":%d,\"gun\":%d,\"teammate\":%d}",
            first ? "" : ",", d->clientnum, d->aitype, json_text(d->name).c_str(), json_text(d->team).c_str(),
            d->o.x, d->o.y, d->o.z, d->eyeheight, d->health, d->armour, d->state, l ? 1 : 0, d->yaw, d->pitch, d->vel.x, d->vel.y, d->vel.z, d->frags,
            d->skill, d->gunselect, (m_teammode && isteam(d->team, p->team)) ? 1 : 0);
        first = false;
    }
    s += "],\"events\":["; s += ufa_events; s += "]}";
    return s;
}

// ------------------------------------------------------------------ commands
static void settle(int frames) { loopi(frames) ufa_frame(17, false); }

static void seed_all(int seed)
{
    inexor::util::random::generator.seed(seed);
    srand(seed);
}

static int alive_bots()
{
    int alive = 0;
    loopv(players) if(players[i] != player1 && players[i]->aitype != AI_NONE && players[i]->state == CS_ALIVE) alive++;
    return alive;
}

static const char *do_reset(int seed, int mode, int nbots, int skill, const char *map, int enetport)
{
    player1->attacking = false;
    player1->jumping = false;
    player1->move = player1->strafe = 0;
    if(!connected)
    {
        connectserv("127.0.0.1", enetport, nullptr, nullptr, 0);
        for(int i = 0; i < 1200 && !(connected && player1->clientnum >= 0); i++) ufa_frame(17, false);
        if(!connected || player1->clientnum < 0) return "client could not connect to the server";
    }
    // align the virtual clocks so the phase of every timer is the same at every reset
    lastmillis = ((lastmillis / 60000) + 1) * 60000;
    totalmillis = ((totalmillis / 60000) + 1) * 60000;
    ufa_vt = ((ufa_vt / 1000) + 1) * 1000;
    lastphysframe = lastmillis;
    spawncycle = -1;               // the shipped spawn picker walks a global cursor
    inbetweenframes = false;       // skip the loading-screen renders
    seed_all(seed);
    clientmap[0] = '\0';           // cleared so a reload of the same map is seen
    srv("map %d %d %d %d %u %s\n", seed, mode, lastmillis, totalmillis, ufa_vt, map);
    srv_gamemillis = 0;
    for(int i = 0; i < 1200 && (strcmp(getclientmap(), map) || mainmenu); i++) ufa_frame(17, false);
    if(strcmp(getclientmap(), map)) return "map did not load";
    settle(10);
    while(lastmillis % 1000) ufa_frame(std::min(17, 1000 - lastmillis % 1000), false);
    seed_all(seed);
    srv("seed %d\n", seed);
    ai::updatemillis = ai::itermillis = ai::iteration = 0;   // the bot think scheduler's phase
    srv("bots %d %d\n", nbots, skill);
    for(int i = 0; i < 1800; i++)
    {
        ufa_frame(17, false);
        if(alive_bots() >= nbots && player1->state == CS_ALIVE) break;
        if(player1->state == CS_DEAD) game::respawn(0);
    }
    if(player1->state != CS_ALIVE) return "agent did not spawn";
    if(alive_bots() < nbots) return "bots did not spawn";
    inbetweenframes = true;
    ufa_frame(17, true);           // one rendered frame
    // finish on a tenth of a second, so physics and send timers enter step 0 in the same phase
    while(lastmillis % 100) ufa_frame(std::min(17, 100 - lastmillis % 100), false);
    game::c2sinfo(true);
    ai::updatemillis = ai::itermillis = lastmillis - 1001;
    ai::iteration = 0;
    // everything random from here on, including the agent's spawn, follows the seed alone
    seed_all(seed);
    srv("seed %d\n", seed);
    // The order in which the two programs bring the bots in is not reproducible, so start every
    // body again from the shipped spawn picker and spawn state, the agent first, then the bots
    // by client number. spawnstate gives the same values the server gave at the spawn.
    spawncycle = -1;
    // out of the way first: entinmap nudges a body that lands on another one, and that draws
    // from the RNG, so the old positions must not take part in the new picks
    loopv(players) players[i]->o = vec(-1e4f, -1e4f, -1e4f - 20 * i);
    cleardynentcache();
    game::spawnstate(player1);
    player1->o = vec(0, 0, 0);
    if(cmode) cmode->pickspawn(player1); else findplayerspawn(player1, -1);
    for(int cn = 0; cn < clients.length(); cn++)
    {
        fpsent *d = clients[cn];
        if(!d || d == player1 || d->aitype == AI_NONE || d->state != CS_ALIVE) continue;
        game::spawnstate(d);
        d->o = vec(0, 0, 0);
        cleardynentcache();
        if(cmode) cmode->pickspawn(d); else findplayerspawn(d, -1);
        d->ai->wipe(true);         // also clears the previous-node memory, which spawned() keeps
        ai::spawned(d);
    }
    // the bot think scheduler walks this list, so its order must not depend on the join order
    for(int i = 1; i < players.length(); i++)
        for(int j = i; j > 0 && players[j-1]->clientnum > players[j]->clientnum; j--)
            std::swap(players[j-1], players[j]);
    recomputecamera();
    setcammatrix();
    ufa_step_index = 0;
    ufa_tick = 0;
    ufa_reset_millis = lastmillis;
    srv_reset_gamemillis = srv_gamemillis;
    ufa_events.clear();
    p_state = player1->state;
    p_lastaction = player1->lastaction;
    return nullptr;
}

static void do_step(int mv, int st, float dyaw, float dpitch, int fire, int jump, int weap, int autorespawn, int render_every, float lyaw = 0, float lpitch = 0)
{
    ufa_events.clear();
    if(player1->state == CS_ALIVE && !intermission)
    {
        player1->move = mv; player1->strafe = st;
        player1->yaw += dyaw;
        while(player1->yaw < 0) player1->yaw += 360;
        while(player1->yaw >= 360) player1->yaw -= 360;
        player1->pitch = clamp(player1->pitch + dpitch, -90.0f, 90.0f);
        if(weap) nextweapon(1, false);
    }
    else { player1->move = player1->strafe = 0; }
    if((bool)fire != (bool)player1->attacking) doattack(fire != 0);   // also respawns when dead
    if(player1->state == CS_DEAD && autorespawn) game::respawn(0);
    if(jump && canjump()) player1->jumping = true;
    ufa_noparticles = render_every <= 0;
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
    if(!jump) player1->jumping = false;
    ufa_step_index++;
    SDL_Event e;
    while(SDL_PollEvent(&e)) {}
}

static bool do_shot(const char *path)
{
    if(mainmenu) return false;
    auto saved = inexor::util::random::generator;
    inbetweenframes = false;
    gl_drawframe();
    int w = screen_manager.screenw, h = screen_manager.screenh;
    unsigned char *px = new unsigned char[w * h * 3];
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, w, h, GL_RGB, GL_UNSIGNED_BYTE, px);
    screen_manager.swapbuffers();
    renderedframe = inbetweenframes = true;
    inexor::util::random::generator = saved;
    FILE *f = fopen(path, "wb");
    if(!f) { delete[] px; return false; }
    fprintf(f, "P6\n%d %d\n255\n", w, h);
    for(int y = h - 1; y >= 0; y--) fwrite(px + y * w * 3, 1, w * 3, f);
    fclose(f);
    delete[] px;
    return true;
}

void ufa_hook_main()
{
    const char *portstr = getenv("UFA_PORT");
    if(!portstr || !*portstr) return;              // disarmed: shipped loop runs unchanged
    const char *ctrlstr = getenv("UFA_SERVER_PORT"), *enetstr = getenv("UFA_ENET_PORT");
    if(!ctrlstr || !enetstr) { printf("ufa: UFA_SERVER_PORT and UFA_ENET_PORT are required\n"); fflush(stdout); _exit(3); }
    ufa_time_armed = true;
    ufa_noparticles = true;
    game::ufa_cb_damaged = cb_damaged;
    game::ufa_cb_killed = cb_killed;
    entities::ufa_cb_pickup = cb_pickup;

    int one = 1;
    ufa_ctrl = socket(AF_INET, SOCK_STREAM, 0);
    sockaddr_in c; memset(&c, 0, sizeof(c));
    c.sin_family = AF_INET; c.sin_port = htons(atoi(ctrlstr)); c.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    bool ok = false;
    for(int i = 0; i < 600 && !ok; i++)
    {
        if(connect(ufa_ctrl, (sockaddr *)&c, sizeof(c)) == 0) ok = true;
        else usleep(100000);
    }
    if(!ok) { printf("ufa: no server control port\n"); fflush(stdout); _exit(3); }
    setsockopt(ufa_ctrl, IPPROTO_TCP, 1 /*TCP_NODELAY*/, &one, sizeof(one));

    int port = atoi(portstr), lsn = socket(AF_INET, SOCK_STREAM, 0);
    setsockopt(lsn, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    sockaddr_in a; memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET; a.sin_port = htons(port); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if(bind(lsn, (sockaddr *)&a, sizeof(a)) < 0 || listen(lsn, 1) < 0)
    { printf("ufa: cannot listen on %d\n", port); fflush(stdout); _exit(3); }
    printf("ufa: listening on %d\n", port); fflush(stdout);
    ufa_conn = accept(lsn, nullptr, nullptr);
    setsockopt(ufa_conn, IPPROTO_TCP, 1 /*TCP_NODELAY*/, &one, sizeof(one));
    std::string line;
    while(sockline(ufa_conn, ufa_inbuf, line))
    {
        char cmd[16] = {0};
        sscanf(line.c_str(), "%15s", cmd);
        if(!strcmp(cmd, "reset"))
        {
            int seed = 1, mode = 0, nb = 3, sk = 60; char map[128] = "star";
            sscanf(line.c_str(), "%*s %d %d %d %d %127s", &seed, &mode, &nb, &sk, map);
            const char *err = do_reset(seed, mode, nb, sk, map, atoi(enetstr));
            if(err) { std::string e = "{\"error\":\""; e += err; e += "\"}"; ufa_send(e); }
            else ufa_send(state_json());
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
        else if(!strcmp(cmd, "quit")) { ufa_send("{\"ok\":1}"); break; }
        else ufa_send("{\"error\":\"unknown command\"}");
    }
    sockall(ufa_ctrl, "quit\n");
    close(ufa_conn);
    close(ufa_ctrl);
    SDL_Quit();
    _exit(0);    // skip writecfg(): hook runs never rewrite the config
}
