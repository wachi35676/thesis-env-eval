// UFA T1 hook for Rind (uid R15687). Installed as src/rind/include/rind/UfaHook.h in the
// working copy. See UfaHook.cpp.
#pragma once

#include <engine/UfaClock.h>
#include <string>

namespace engine {
    class Entity;
    class Renderer;
}
namespace rind {
    class GameInstance;
    class Enemy;
}

namespace rind_ufa {

// Friend of rind::Player, reads its private combat state.
struct PlayerAccess;

// Damage done while one of these is alive is the agent's own (laser, punch, grenade).
extern const char* g_agent_weapon;
struct AgentScope {
    const char* prev;
    explicit AgentScope(const char* weapon) : prev(g_agent_weapon) { g_agent_weapon = weapon; }
    ~AgentScope() { g_agent_weapon = prev; }
};

// Who is hurting the player right now. Enemy attacks are the default; the agent's own
// grenade sets source "self" for the length of the call.
extern const char* g_hurt_source;
extern const char* g_hurt_detail;
struct HurtScope {
    const char* prevSource;
    const char* prevDetail;
    HurtScope(const char* source, const char* detail) : prevSource(g_hurt_source), prevDetail(g_hurt_detail) {
        g_hurt_source = source;
        g_hurt_detail = detail;
    }
    ~HurtScope() { g_hurt_source = prevSource; g_hurt_detail = prevDetail; }
};

// Seconds of delta time the game's own Player::update has been handed since reset.
extern double g_game_s;

void event(const char* type, float amount, const std::string& detail, engine::Entity* target,
           const char* source);
void enemyDamaged(rind::Enemy* enemy, float amount, bool died);
void playerHurt(float amount, bool fall);
void playerDied();

// Runs the lockstep command server until the client closes. Called instead of
// Renderer::mainLoop when UFA_HOOK_PORT is set.
int serve(rind::GameInstance* game, engine::Renderer* renderer);

}  // namespace rind_ufa
