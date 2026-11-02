#!/usr/bin/env python3
"""Patch the build tree copy of the Inexor source (never the pristine clone).

Two kinds of change:
1. Remove CEF and gRPC from the build. The browser UI (CEF) and the tree RPC to inexor-flex are
   not game logic. The game's own legacy 3D menus, HUD, console and cubescript stay.
2. Add the UFA hook: one call before each main loop, and record-only observers. All of them are
   no-ops unless UFA_PORT is set.
"""
import re, sys
root = sys.argv[1]

def sub(path, fn):
    p = f"{root}/inexor/{path}"
    s = open(p, encoding="latin-1", newline="").read()
    t = fn(s)
    open(p, "w", encoding="latin-1", newline="").write(t)

def need(s, a, b, n=1):
    nl = "\r\n" if "\r\n" in s else "\n"
    a2, b2 = a.replace("\n", nl), b.replace("\n", nl)
    if a2 not in s:
        raise SystemExit(f"patch anchor not found: {a!r}")
    return s.replace(a2, b2, n) if n else s.replace(a2, b2)

def drop_lines(s, pat):
    return "".join(l for l in s.splitlines(True) if not re.search(pat, l))

# ---- rendergl.cpp: no CEF
def rendergl(s):
    s = drop_lines(s, r'#include "include/|#include "inexor/ui/Inexor|#include "inexor/ui/input/|#include "inexor/ui/layer/|using namespace inexor::ui')
    a = s.index("void cef_resize(int width, int height)")
    b = s.index("}", s.index("cef_app->GetMouseManager()->SetScreenSize", a))
    b = s.index("}", b + 1) + 1
    s = s[:a] + "void cef_resize(int width, int height) {}" + s[b:]
    a = s.index("void gl_rendercefmouse(")
    b = s.index("void gl_drawframe()")
    s = s[:a] + "void gl_rendercef() {}\n\n" + s[b:]
    return s
sub("engine/rendergl.cpp", rendergl)

def inputrouter(s):
    s = drop_lines(s, r'#include "include/|#include "inexor/ui/Inexor|using namespace inexor::ui')
    return re.sub(r'if \(inexor::ui::cef_app\.get\(\)\) \{.*?\}\s*\n', '\n', s, count=1, flags=re.S)
sub("io/input/InputRouter.cpp", inputrouter)

def main_client(s):
    s = drop_lines(s, r'SUBSYSTEM_REQUIRE|metapp\.(start|stop|initialize)\("(rpc|cef)"')
    # the UFA hook: one call before the shipped main loop
    s = need(s, "    // main game loop\n", "    { extern void ufa_hook_main(); ufa_hook_main(); }   // UFA hook, no-op unless UFA_PORT is set\n\n    // main game loop\n")
    return s
sub("engine/main.cpp", main_client)

def main_server(s):
    s = drop_lines(s, r'SUBSYSTEM_REQUIRE|metapp\.(start|stop|initialize)\("(rpc|cef)"')
    s = need(s, "    run_server(); // never returns\n", "    { extern void ufa_server_hook_main(); ufa_server_hook_main(); }   // UFA hook, no-op unless UFA_SERVER_PORT is set\n\n    run_server(); // never returns\n")
    return s
sub("server/main.cpp", main_server)

# ---- util/random.hpp: boost removed uuid/detail/seed_rng.hpp, seed from std::random_device instead
def randomhpp(s):
    s = drop_lines(s, r'boost/uuid/detail/seed_rng\.hpp')
    s = s.replace("#include <limits>", "#include <random>\n#include <limits>", 1)
    return need(s, "boost::uuids::detail::seed(*this);", "this->seed(std::random_device{}());")
sub("util/random.hpp", randomhpp)

# ---- the showapplayer variable lived in the CEF layer; it stays 0 without CEF
sub("engine/rendergl.cpp", lambda s: need(s, "if (!showapplayer && !hidehud)", "if (!hidehud)"))

# ---- server loop: armed, the hook advances the clock, not the wall clock
def main_server2(s):
    s = need(s, "    updatetime(server::ispaused(), server::gamespeed);\n",
             "    { extern bool ufa_server_armed; if(!ufa_server_armed) updatetime(server::ispaused(), server::gamespeed); }   // UFA\n")
    s = need(s, "    setup_network_sockets();\n",
             "    { const char *ufap = getenv(\"UFA_ENET_PORT\"); if(ufap) serverport = atoi(ufap); }   // UFA, unset in a shipped run\n\n    setup_network_sockets();\n")
    s = need(s, "    address.port = lan_info_port();\n",
             "    address.port = getenv(\"UFA_ENET_PORT\") ? atoi(getenv(\"UFA_ENET_PORT\")) + 2 : lan_info_port();   // UFA\n")
    return s
sub("server/main.cpp", main_server2)

# ---- observers (record only, NULL unless armed)
def fps(s):
    s = need(s, "    void damaged(int damage, fpsent *d, fpsent *actor, bool local)\n    {\n",
             "    extern void (*ufa_cb_damaged)(int, fpsent *, fpsent *);   // UFA observer, NULL unless armed\n"
             "    extern void (*ufa_cb_killed)(fpsent *, fpsent *);\n"
             "    void damaged(int damage, fpsent *d, fpsent *actor, bool local)\n    {\n"
             "        if(ufa_cb_damaged) ufa_cb_damaged(damage, d, actor);   // UFA observer\n")
    s = need(s, "    void killed(fpsent *d, fpsent *actor)\n    {\n",
             "    void killed(fpsent *d, fpsent *actor)\n    {\n"
             "        if(ufa_cb_killed) ufa_cb_killed(d, actor);   // UFA observer\n")
    return s
sub("fpsgame/fps.cpp", fps)
sub("fpsgame/entities.cpp", lambda s: need(s,
    "        if(!ents.inrange(n)) return;\n        int type = ents[n]->type;\n        if(type<I_SHELLS || type>I_QUAD) return;\n",
    "        if(!ents.inrange(n)) return;\n"
    "        { extern void (*ufa_cb_pickup)(int, fpsent *); if(ufa_cb_pickup) ufa_cb_pickup(n, d); }   // UFA observer\n"
    "        int type = ents[n]->type;\n        if(type<I_SHELLS || type>I_QUAD) return;\n"))

# ---- particles and decals are visual, but they drew from the game RNG, and the particle pool's
#      overflow branch made the number of draws vary, which moved the bots' aim. Armed, they get
#      their own stream, and with rendering off new particles are skipped (also a large speed gain).
PRND = """
extern bool ufa_time_armed;
bool ufa_noparticles = false;
static unsigned ufa_ps = 2463534242u;
static inline unsigned ufa_pnext() { ufa_ps ^= ufa_ps << 13; ufa_ps ^= ufa_ps >> 17; ufa_ps ^= ufa_ps << 5; return ufa_ps; }
static inline int ufa_prnd(int m) { return ufa_time_armed ? (m > 0 ? (int)(ufa_pnext() % (unsigned)m) : 0) : rnd(m); }
static inline float ufa_prndscale(float m) { return ufa_time_armed ? m * (ufa_pnext() / 4294967296.0f) : rndscale(m); }
"""
def particles(s):
    s = re.sub(r'(?<![A-Za-z_])rndscale\(', 'ufa_prndscale(', s)
    s = re.sub(r'(?<![A-Za-z_])rnd\(', 'ufa_prnd(', s)
    a = '#include "inexor/shared/tools.hpp"'
    i = s.index(a); i = s.index("\n", i) + 1
    # the helper needs every include of the file first
    last = [m.end() for m in re.finditer(r'^#include.*$', s, re.M)][-1]
    s = s[:last] + "\n" + PRND.replace("\n", "\r\n" if "\r\n" in s else "\n") + s[last:]
    return need(s, "bool canaddparticles()\n{\n", "bool canaddparticles()\n{\n    if(ufa_noparticles) return false;\n")
sub("engine/renderparticles.cpp", particles)
