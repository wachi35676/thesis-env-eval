// ufa_server_hook.cpp: UFA lockstep hook for the Inexor dedicated server (fpsgame/server.cpp).
//
// Inert unless UFA_SERVER_PORT is set: server/main.cpp calls ufa_server_hook_main() just before
// run_server(), and it returns at once when the variable is unset, so the shipped loop runs.
// Armed, the server only advances when the client hook tells it to, one engine frame at a time,
// over a local TCP control connection. All game rules run in the shipped code.
//   t <ms> <vt>                          advance one frame of <ms>, ENet clock = <vt>
//   map <seed> <mode> <lastmillis> <totalmillis> <vt> <name>    the shipped server::changemap
//   bots <n> <skill>                     the shipped server::aiman::addai, n times
//   seed <seed>                          reseed the RNG
//   quit
#include <arpa/inet.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
#include <string>

#include <enet/enet.h>
#include "inexor/io/legacy/stream.hpp"
#include "inexor/shared/cube_types.hpp"
#include "inexor/util/legacy_time.hpp"
#include "inexor/util/random.hpp"

extern bool ufa_time_armed;
extern enet_uint32 ufa_vt;
namespace server { bool ufa_server_armed = false; }   // read by the guarded line in server/main.cpp serverslice

namespace server
{
    extern void serverslice(uint timeout);
    extern void changemap(const char *s, int mode);
    extern enet_uint32 lastsend;
    extern ENetHost *serverhost;
    namespace aiman { extern bool addai(int skill, int limit); }
}

static int conn = -1;
static std::string inbuf;

static bool readline(std::string &line)
{
    for(;;)
    {
        size_t nl = inbuf.find('\n');
        if(nl != std::string::npos) { line = inbuf.substr(0, nl); inbuf.erase(0, nl + 1); return true; }
        char buf[1024];
        ssize_t n = recv(conn, buf, sizeof(buf), 0);
        if(n <= 0) return false;
        inbuf.append(buf, n);
    }
}

static void reply(const char *fmt, int a)
{
    char buf[64];
    int n = snprintf(buf, sizeof(buf), fmt, a);
    send(conn, buf, n, 0);
}

static unsigned hostsent() { return server::serverhost ? (unsigned)server::serverhost->totalSentPackets : 0u; }

void ufa_server_hook_main()
{
    const char *portstr = getenv("UFA_SERVER_PORT");
    if(!portstr || !*portstr) return;
    ufa_time_armed = server::ufa_server_armed = true;
    addpackagedir("media/essential");    // so server::loaditems reads the item list from the map itself
    int lsn = socket(AF_INET, SOCK_STREAM, 0), one = 1;
    setsockopt(lsn, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    sockaddr_in a; memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET; a.sin_port = htons(atoi(portstr)); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if(bind(lsn, (sockaddr *)&a, sizeof(a)) < 0 || listen(lsn, 1) < 0)
    { printf("ufa: server cannot listen on %s\n", portstr); fflush(stdout); exit(3); }
    printf("ufa: server listening on %s\n", portstr); fflush(stdout);
    conn = accept(lsn, nullptr, nullptr);
    setsockopt(conn, IPPROTO_TCP, 1 /*TCP_NODELAY*/, &one, sizeof(one));
    std::string line;
    while(readline(line))
    {
        char cmd[16] = {0};
        sscanf(line.c_str(), "%15s", cmd);
        if(!strcmp(cmd, "t"))
        {
            int ms = 0; unsigned vt = 0, csent = 0;
            sscanf(line.c_str(), "%*s %d %u %u", &ms, &vt, &csent);
            ufa_vt = vt;
            for(int spin = 0; server::serverhost && server::serverhost->totalReceivedPackets < csent && spin < 2000000; spin++)
                enet_host_service(server::serverhost, nullptr, 0);   // queues, dispatches nothing
            elapsedtime = curtime = ms;
            lastmillis += ms;
            totalmillis += ms;
            server::serverslice(0);
            elapsedtime = curtime = 0;      // a second pass drains events still queued in ENet,
            server::serverslice(0);         // the shipped loop runs many passes per game frame
            { char b[64]; int n = snprintf(b, sizeof(b), "ok %d %u\n", gamemillis, hostsent()); send(conn, b, n, 0); }
        }
        else if(!strcmp(cmd, "map"))
        {
            int seed = 1, mode = 0, lm = 0, tm = 0; unsigned vt = 0; char name[128] = "";
            sscanf(line.c_str(), "%*s %d %d %d %d %u %127s", &seed, &mode, &lm, &tm, &vt, name);
            lastmillis = lm; totalmillis = tm; ufa_vt = vt;
            server::lastsend = vt;
            inexor::util::random::generator.seed(seed);
            srand(seed);
            server::changemap(name, mode);
            server::serverslice(0);
            reply("ok %d\n", gamemillis);
        }
        else if(!strcmp(cmd, "bots"))
        {
            int n = 0, skill = 60, ok = 0;
            sscanf(line.c_str(), "%*s %d %d", &n, &skill);
            for(int i = 0; i < n; i++) if(server::aiman::addai(skill, -1)) ok++;
            reply("ok %d\n", ok);
        }
        else if(!strcmp(cmd, "seed"))
        {
            int seed = 1;
            sscanf(line.c_str(), "%*s %d", &seed);
            inexor::util::random::generator.seed(seed);
            srand(seed);
            reply("ok %d\n", 0);
        }
        else if(!strcmp(cmd, "quit")) { reply("ok %d\n", 0); break; }
        else reply("error %d\n", 0);
    }
    _exit(0);
}
