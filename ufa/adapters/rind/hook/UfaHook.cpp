// UFA T1 hook for Rind (uid R15687). Installed as src/rind/UfaHook.cpp in the working copy.
//
// When UFA_HOOK_PORT is set, Renderer::run() calls serve() after Vulkan init instead of the
// frame loop. serve() listens on 127.0.0.1:UFA_HOOK_PORT, accepts ONE client and runs the
// game in lockstep. The client sends one text command per line and gets one JSON line back:
//
//   reset <seed> <difficulty 0..2>   seed Random::global, restart the clock, load the arena
//   step <mv> <tn> <pt> <fire> <jump> <punch> <heal> <grenade> <render> [<look> <dyaw> <dpitch>]
//                                    one control step: 8 ticks of 1/60 s (133.33 ms); the
//                                    optional look tail (contract 1.1, degrees, + = left / up)
//                                    replaces turn and pitch and is spread over the 8 ticks
//   draw                             render the current view (no simulation)
//   gfx <0|1>                        spawn particles and volumetrics (visual only)
//   close                            leave the loop
//
// One tick is the logic half of Renderer::drawFrame in the same order: input, pending
// deletions and additions, EntityManager::updateAll(1/60). Nothing depends on the wall
// clock: the game's steady_clock reads go to rind_ufa::now(). The input goes through
// Player::registerInput and Player::rotate, the code the mouse and keyboard reach.
//
// Hits are not render dependent. Every shot is Collider::raycastFirst against OBB
// colliders that are children of the entity; updateAll refreshes their world transforms.
// No hit box depends on a skeleton or on any render pass.
#include <rind/UfaHook.h>

#include <rind/GameInstance.h>
#include <rind/Player.h>
#include <rind/Enemy.h>
#include <rind/TempTrigger.h>

#include <engine/Renderer.h>
#include <engine/SceneManager.h>
#include <engine/EntityManager.h>
#include <engine/UIManager.h>
#include <engine/ParticleManager.h>
#include <engine/VolumetricManager.h>
#include <engine/Camera.h>
#include <engine/Collider.h>

#include <GLFW/glfw3.h>
#include <glm/glm.hpp>

#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>

#include <cmath>
#include <cstdio>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

namespace rind_ufa {

const char* g_agent_weapon = nullptr;
const char* g_hurt_source = nullptr;
const char* g_hurt_detail = nullptr;
double g_game_s = 0.0;

struct PlayerAccess {
    static bool dead(rind::Player* p) { return p->isDead; }
    static engine::Camera* camera(rind::Player* p) { return p->camera; }
    static float cooling(rind::Player* p) { return p->coolingTime; }
    static float strength(rind::Player* p) { return p->strengthMultiplier; }
    static float protection(rind::Player* p) { return p->protectionMultiplier; }
    static bool inHealZone(rind::Player* p) { return p->inHealZone; }
    static bool hasStatus(rind::Player* p) { return p->hasStatus; }
    static std::string statusText(rind::Player* p) { return p->currentStatusEffect.statusText; }
    static float grenadeReady(rind::Player* p) {
        float d = std::chrono::duration<float>(now() - p->lastGrenadeTime).count();
        return std::max(0.0f, p->grenadeCooldown - d);
    }
    static int32_t score(rind::Player* p);
    static int shotsHeld(rind::Player* p) {
        return static_cast<int>((p->shotTimesEnd + p->maxShotTimes - p->shotTimesFront) % p->maxShotTimes);
    }
};

}  // namespace rind_ufa

#include <rind/ScoreCounter.h>

namespace rind_ufa {

int32_t PlayerAccess::score(rind::Player* p) { return p->scoreCounter->getScore(); }

namespace {

struct Ev {
    std::string type;
    float amount;
    std::string detail;
    int target;
    std::string source;
    int64_t t_ms;
};

constexpr int kSubticks = 8;
constexpr float kTickS = 1.0f / 60.0f;

bool g_serving = false;
std::vector<Ev> g_events;
std::map<std::string, int> g_ids;
int g_next_id = 1;
int g_steps = 0;
int g_ticks = 0;
int g_other_deaths = 0;
bool g_death_reported = false;
std::string g_last_hurt_source;
std::string g_last_hurt_detail;
rind::Player* g_player = nullptr;
int g_move_held = 0;

int64_t game_ms() { return (g_virtual_ns - kClockBaseNs) / 1000000LL; }

int ent_id(engine::Entity* e) {
    if (!e) return -1;
    auto it = g_ids.find(e->getName());
    if (it != g_ids.end()) return it->second;
    int id = g_next_id++;
    g_ids[e->getName()] = id;
    return id;
}

std::string json_esc(const std::string& s) {
    std::string r;
    for (char c : s) {
        if (c == '"' || c == '\\') { r += '\\'; r += c; }
        else if (static_cast<unsigned char>(c) < 0x20) r += ' ';
        else r += c;
    }
    return r;
}

void put_f(std::ostringstream& o, float v) {
    if (!std::isfinite(v)) { o << "null"; return; }
    o << std::fixed << std::setprecision(4) << v;
}

void put_v(std::ostringstream& o, const glm::vec3& v) {
    o << "[";
    put_f(o, v.x); o << ","; put_f(o, v.y); o << ","; put_f(o, v.z);
    o << "]";
}

rind::Player* find_player(engine::EntityManager* em) {
    for (engine::Entity* e : em->getRootEntities()) {
        if (e->getType() == engine::Entity::EntityType::Player) return static_cast<rind::Player*>(e);
    }
    return nullptr;
}

void refresh_transforms(engine::EntityManager* em) {
    auto walk = [](auto& self, engine::Entity* e, const glm::mat4& parent) -> void {
        e->updateWorldTransform(parent);
        for (engine::Entity* c : e->getChildren()) self(self, c, e->getWorldTransform());
    };
    for (engine::Entity* r : em->getRootEntities()) walk(walk, r, glm::mat4(1.0f));
    em->updateDynamicColliders();
}

// The game's own hit test, the one Player::shoot uses, from the eye to the body centre.
bool los(engine::EntityManager* em, rind::Player* p, rind::Enemy* e) {
    glm::vec3 from = PlayerAccess::camera(p)->getWorldPosition();
    glm::vec3 to = e->getCollider()->getWorldPosition();
    glm::vec3 d = to - from;
    float len = glm::length(d);
    if (len < 1e-4f) return true;
    engine::Collider::Collision hit =
        engine::Collider::raycastFirst(em, from, d / len, len + 2.0f, p->getCollider());
    return hit.other != nullptr && hit.other->getParent() == e;
}

const char* state_name(rind::EnemyState s) {
    switch (s) {
        case rind::EnemyState::Spawning: return "spawning";
        case rind::EnemyState::Idle: return "idle";
        case rind::EnemyState::Chasing: return "chasing";
        case rind::EnemyState::Attacking: return "attacking";
    }
    return "?";
}

std::string state_json(engine::Renderer* r) {
    engine::EntityManager* em = r->getEntityManager();
    rind::Player* p = g_player;
    std::ostringstream o;
    refresh_transforms(em);
    engine::Camera* cam = PlayerAccess::camera(p);
    glm::vec3 eye = cam->getWorldPosition();
    glm::vec3 fwd = -glm::normalize(glm::vec3(cam->getWorldTransform()[2]));
    float feet = p->getCollider()->getWorldPosition().y - p->getCollider()->getHalfSize().y;
    glm::vec3 root = glm::vec3(p->getTransform()[3]);
    float rootFeet = root.y;
    {
        // The collider offset from the root is fixed; the body may be scaled at death.
        rootFeet = feet;
    }
    o << "{\"t\":" << game_ms() << ",\"gt\":";
    { char b[32]; std::snprintf(b, sizeof(b), "%.6f", g_game_s); o << b; }
    o << ",\"steps\":" << g_steps << ",\"ticks\":" << g_ticks
      << ",\"alive\":" << (PlayerAccess::dead(p) ? "false" : "true")
      << ",\"hp\":"; put_f(o, p->getHealth());
    o << ",\"hp_max\":"; put_f(o, p->getMaxHealth());
    o << ",\"score\":" << PlayerAccess::score(p)
      << ",\"grounded\":" << (p->isGrounded() ? "true" : "false")
      << ",\"cooling\":"; put_f(o, PlayerAccess::cooling(p));
    o << ",\"shots_held\":" << PlayerAccess::shotsHeld(p)
      << ",\"gren_cd\":"; put_f(o, PlayerAccess::grenadeReady(p));
    o << ",\"strength\":"; put_f(o, PlayerAccess::strength(p));
    o << ",\"protection\":"; put_f(o, PlayerAccess::protection(p));
    o << ",\"heal_zone\":" << (PlayerAccess::inHealZone(p) ? "true" : "false")
      << ",\"status\":\"" << (PlayerAccess::hasStatus(p) ? json_esc(PlayerAccess::statusText(p)) : "") << "\""
      << ",\"others_died\":" << g_other_deaths
      << ",\"fov\":"; put_f(o, cam->getFovY());
    o << ",\"aspect\":"; put_f(o, cam->getAspectRatio());
    o << ",\"feet\":"; put_v(o, glm::vec3(root.x, rootFeet, root.z));
    o << ",\"eye\":"; put_v(o, eye);
    o << ",\"fwd\":"; put_v(o, fwd);
    o << ",\"vel\":"; put_v(o, p->getVelocity());
    o << ",\"ents\":[";
    bool first = true;
    std::ostringstream proj, zones;
    bool pf = true, zf = true;
    for (engine::Entity* e : em->getRootEntities()) {
        if (e->getType() == engine::Entity::EntityType::Enemy) {
            rind::Enemy* en = static_cast<rind::Enemy*>(e);
            if (en->getHealth() <= 0.0f) continue;   // dead, pending deletion
            engine::OBBCollider* c = en->getCollider();
            glm::vec3 centre = c->getWorldPosition();
            float hy = c->getHalfSize().y;
            if (!first) o << ",";
            first = false;
            o << "[" << ent_id(e) << ",\"" << json_esc(e->getName()) << "\",";
            put_v(o, centre); o << ","; put_f(o, hy); o << ",";
            put_f(o, en->getHealth()); o << ","; put_f(o, en->getMaxHealth());
            o << ",\"" << state_name(en->getState()) << "\","
              << (los(em, p, en) ? 1 : 0) << "]";
        } else if (auto* t = dynamic_cast<rind::TempTrigger*>(e)) {
            if (!zf) zones << ",";
            zf = false;
            put_v(zones, t->getWorldPosition());
        } else {
            const std::string& n = e->getName();
            const char* kind = nullptr;
            if (n.rfind("grenade", 0) == 0 && n.rfind("grenadeBoss", 0) != 0) kind = "grenade";
            else if (n.rfind("missile", 0) == 0 && n.rfind("missileBoss", 0) != 0) kind = "missile";
            else if (n.find("Bullet") != std::string::npos || n.find("bullet") != std::string::npos) kind = "slow_bullet";
            if (kind) {
                if (!pf) proj << ",";
                pf = false;
                proj << "[\"" << kind << "\",";
                put_v(proj, e->getWorldPosition());
                proj << "]";
            }
        }
    }
    o << "],\"proj\":[" << proj.str() << "],\"zones\":[" << zones.str() << "],\"ev\":[";
    for (size_t i = 0; i < g_events.size(); ++i) {
        if (i) o << ",";
        const Ev& ev = g_events[i];
        o << "[\"" << json_esc(ev.type) << "\","; put_f(o, ev.amount);
        o << ",\"" << json_esc(ev.detail) << "\"," << ev.target << ",\"" << json_esc(ev.source)
          << "\"," << ev.t_ms << "]";
    }
    o << "]}";
    g_events.clear();
    return o.str();
}

engine::InputEvent key_event(engine::InputEvent::Type t, int key) {
    engine::InputEvent e{};
    e.type = t;
    e.keyEvent.key = key;
    e.keyEvent.scancode = 0;
    e.keyEvent.mods = 0;
    return e;
}

engine::InputEvent button_event(int button) {
    engine::InputEvent e{};
    e.type = engine::InputEvent::Type::MouseButtonPress;
    e.mouseButtonEvent.button = button;
    e.mouseButtonEvent.mods = 0;
    return e;
}

int move_key(int mv) {
    switch (mv) {
        case 1: return GLFW_KEY_W;
        case 2: return GLFW_KEY_S;
        case 3: return GLFW_KEY_A;
        case 4: return GLFW_KEY_D;
        default: return 0;
    }
}

void tick(engine::Renderer* r, const std::vector<engine::InputEvent>& input) {
    engine::EntityManager* em = r->getEntityManager();
    ++g_ticks;
    // Exact: 8 ticks are 133333333 ns.
    g_virtual_ns = kClockBaseNs + (static_cast<int64_t>(g_ticks) * 400000000LL) / 24LL;
    g_player->registerInput(input);
    em->processPendingDeletions();
    em->processPendingAdditions();
    r->getUIManager()->processPendingRemovals();
    r->ufaSetDeltaTime(kTickS);
    em->updateAll(kTickS);
    if (g_gfx) {
        r->getParticleManager()->updateAll(kTickS);
        r->getVolumetricManager()->updateAll(kTickS);
    }
    em->deletePendingVkObjects(true);   // the GPU is idle: draw() waits for it
}

void do_step(engine::Renderer* r, int mv, int tn, int pt, int fire, int jump, int punch, int heal, int gren,
             int has_look, float look_yaw_deg, float look_pitch_deg) {
    static const float kTurnDeg[5] = {0.0f, 9.2f, -9.2f, 27.5f, -27.5f};
    ++g_steps;
    rind::Player* p = g_player;
    bool alive = !PlayerAccess::dead(p);
    float dyaw = glm::radians((tn >= 0 && tn <= 4) ? kTurnDeg[tn] : 0.0f) / kSubticks;
    float dpitch = glm::radians(pt == 1 ? 9.2f : (pt == 2 ? -9.2f : 0.0f)) / kSubticks;
    if (has_look) {
        // Contract 1.1 look: a rate spread evenly over the 8 ticks (ruling R10), never one
        // snap. Canonical +yaw is left and +pitch up, the same signs as turn and pitch 1.
        // CharacterEntity::rotate clamps the head pitch to its own limits.
        dyaw = glm::radians(std::isfinite(look_yaw_deg) ? look_yaw_deg : 0.0f) / kSubticks;
        dpitch = glm::radians(std::isfinite(look_pitch_deg) ? look_pitch_deg : 0.0f) / kSubticks;
    }
    std::vector<engine::InputEvent> ev;
    for (int s = 0; s < kSubticks; ++s) {
        ev.clear();
        alive = !PlayerAccess::dead(p);
        if (s == 0 && alive) {
            using T = engine::InputEvent::Type;
            if (mv != g_move_held) {
                if (g_move_held) ev.push_back(key_event(T::KeyRelease, move_key(g_move_held)));
                if (mv) ev.push_back(key_event(T::KeyPress, move_key(mv)));
                g_move_held = mv;
            }
            if (fire) ev.push_back(button_event(GLFW_MOUSE_BUTTON_LEFT));
            if (heal) ev.push_back(button_event(GLFW_MOUSE_BUTTON_RIGHT));
            if (jump) ev.push_back(key_event(T::KeyPress, GLFW_KEY_SPACE));
            if (punch) ev.push_back(key_event(T::KeyPress, GLFW_KEY_F));
            if (gren) ev.push_back(key_event(T::KeyPress, GLFW_KEY_Q));
        }
        if (alive && (dyaw != 0.0f || dpitch != 0.0f)) {
            r->ufaSetDeltaTime(kTickS);
            p->rotate(glm::vec3(0.0f, dyaw, dpitch));
        }
        if (alive) tick(r, ev);
        else {
            // A dead body takes no input (Player::registerInput unregisters itself).
            std::vector<engine::InputEvent> none;
            ++g_ticks;
            g_virtual_ns = kClockBaseNs + (static_cast<int64_t>(g_ticks) * 400000000LL) / 24LL;
            engine::EntityManager* em = r->getEntityManager();
            em->processPendingDeletions();
            em->processPendingAdditions();
            r->ufaSetDeltaTime(kTickS);
            em->updateAll(kTickS);
            em->deletePendingVkObjects(true);
        }
    }
}

void do_reset(rind::GameInstance* game, engine::Renderer* r, uint32_t seed, int diff) {
    g_events.clear();
    g_ids.clear();
    g_next_id = 1;
    g_steps = 0;
    g_ticks = 0;
    g_other_deaths = 0;
    g_death_reported = false;
    g_last_hurt_source.clear();
    g_last_hurt_detail.clear();
    g_game_s = 0.0;
    g_move_held = 0;
    g_virtual_ns = kClockBaseNs;
    g_hash_tick = 0;
    game->ufaSetDifficulty(static_cast<uint32_t>(diff));
    engine::Random::global().seed(seed);
    r->getSceneManager()->setActiveScene(1);
    r->getEntityManager()->processPendingAdditions();
    g_player = find_player(r->getEntityManager());
    if (!g_player) throw std::runtime_error("ufa: no player in the arena scene");
    event("round_start", 1.0f, "arena", nullptr, "");
    // Register transforms and colliders, the job of the first frame of a real session.
    tick(r, {});
}

void render(engine::Renderer* r) {
    r->setPaused(true);
    r->ufaFrame();
    r->ufaFrame();
    r->setPaused(false);
    vkDeviceWaitIdle(r->getDevice());
}

bool send_all(int fd, const std::string& s) {
    size_t off = 0;
    while (off < s.size()) {
        ssize_t n = send(fd, s.data() + off, s.size() - off, MSG_NOSIGNAL);
        if (n <= 0) return false;
        off += static_cast<size_t>(n);
    }
    return true;
}

}  // namespace

void event(const char* type, float amount, const std::string& detail, engine::Entity* target,
           const char* source) {
    if (!g_serving) return;
    g_events.push_back({type, amount, detail, ent_id(target), source ? source : "", game_ms()});
}

void enemyDamaged(rind::Enemy* enemy, float amount, bool died) {
    if (!g_serving) return;
    if (g_agent_weapon) {
        if (amount <= 0.0f) return;   // the blast edge calls damage(0)
        // Laser and punch report their hit at the shot; a grenade has no other site.
        if (std::strcmp(g_agent_weapon, "grenade") == 0) event("hit", amount, g_agent_weapon, enemy, "self");
        event("damage_dealt", amount, g_agent_weapon, enemy, "self");
        if (died) event("kill", 1.0f, g_agent_weapon, enemy, "self");
    } else if (died) {
        ++g_other_deaths;   // shot by another enemy, or fell out of the arena
    }
}

// amount is the damage after protection, a heal is negative. The game itself calls damage(0)
// at a blast edge, which is neither a hurt nor a heal.
void playerHurt(float amount, bool fall) {
    if (!g_serving || amount == 0.0f) return;
    if (amount < 0.0f) {
        event("pickup", -amount, "heal", nullptr, "self");
        return;
    }
    g_last_hurt_source = fall ? "environment" : (g_hurt_source ? g_hurt_source : "enemy");
    g_last_hurt_detail = fall ? "fall" : (g_hurt_detail ? g_hurt_detail : "attack");
    event("damage_taken", amount, g_last_hurt_detail, nullptr, g_last_hurt_source.c_str());
}

void playerDied() {
    if (!g_serving) return;
    event("death", 1.0f, g_last_hurt_detail, nullptr, g_last_hurt_source.c_str());
    event("round_end", 1.0f, "player_dead", nullptr, "");
}

int serve(rind::GameInstance* game, engine::Renderer* r) {
    int port = std::atoi(std::getenv("UFA_HOOK_PORT"));
    int srv = socket(AF_INET, SOCK_STREAM, 0);
    int one = 1;
    setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    sockaddr_in a;
    std::memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons(static_cast<unsigned short>(port));
    a.sin_addr.s_addr = inet_addr("127.0.0.1");
    if (bind(srv, reinterpret_cast<sockaddr*>(&a), sizeof(a)) != 0 || listen(srv, 1) != 0) {
        std::cerr << "[ufa] bind/listen failed on port " << port << std::endl;
        return 1;
    }
    std::cout << "[ufa] listening on " << port << std::endl;
    fd_set rs; FD_ZERO(&rs); FD_SET(srv, &rs);
    timeval tv; tv.tv_sec = 300; tv.tv_usec = 0;
    if (select(srv + 1, &rs, nullptr, nullptr, &tv) <= 0) {
        std::cerr << "[ufa] no client in 300 s, exiting" << std::endl;
        return 1;
    }
    int fd = accept(srv, nullptr, nullptr);
    close(srv);
    if (fd < 0) return 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    g_serving = true;

    std::string buf;
    char rb[4096];
    while (true) {
        size_t nl;
        while ((nl = buf.find('\n')) == std::string::npos) {
            ssize_t n = recv(fd, rb, sizeof(rb), 0);
            if (n <= 0) { close(fd); return 0; }
            buf.append(rb, static_cast<size_t>(n));
        }
        std::string line = buf.substr(0, nl);
        buf.erase(0, nl + 1);
        std::istringstream in(line);
        std::string cmd;
        in >> cmd;
        std::string reply;
        try {
            if (cmd == "reset") {
                uint32_t seed = 1; int diff = 1;
                in >> seed >> diff;
                do_reset(game, r, seed, diff);
                reply = state_json(r);
            } else if (cmd == "step") {
                int mv = 0, tn = 0, pt = 0, fi = 0, ju = 0, pu = 0, he = 0, gr = 0, re = 0;
                in >> mv >> tn >> pt >> fi >> ju >> pu >> he >> gr >> re;
                // Optional contract 1.1 tail: "<has_look> <dyaw_deg> <dpitch_deg>".
                int hl = 0; float ly = 0.0f, lp = 0.0f;
                if (in >> hl) { if (!(in >> ly >> lp)) { hl = 0; } }
                else hl = 0;
                if (!g_player) {
                    reply = "{\"error\":\"step before reset\"}";
                } else {
                    do_step(r, mv, tn, pt, fi, ju, pu, he, gr, hl, ly, lp);
                    if (re) render(r);
                    reply = state_json(r);
                }
            } else if (cmd == "draw") {
                render(r);
                reply = "{\"ok\":1}";
            } else if (cmd == "gfx") {
                int v = 0;
                in >> v;
                g_gfx = v != 0;
                reply = "{\"ok\":1}";
            } else if (cmd == "close") {
                send_all(fd, "{\"ok\":1}\n");
                close(fd);
                return 0;
            } else {
                reply = "{\"error\":\"unknown command\"}";
            }
        } catch (const std::exception& e) {
            reply = std::string("{\"error\":\"") + json_esc(e.what()) + "\"}";
        }
        if (!send_all(fd, reply + "\n")) { close(fd); return 0; }
    }
}

}  // namespace rind_ufa
