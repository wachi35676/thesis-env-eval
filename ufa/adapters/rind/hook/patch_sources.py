#!/usr/bin/env python3
"""Apply the UFA hook edits to the WORKING COPY of Rind (uid R15687). Run by apply.sh.

Usage: patch_sources.py <working copy root>

Every edit is an exact, unique text replacement and the script stops if an anchor is
missing, so a changed upstream cannot be patched silently. All added behaviour is behind
rind_ufa::on(), which is false unless UFA_HOOK_PORT is set.
"""
import pathlib
import re
import sys

root = pathlib.Path(sys.argv[1])
HOOK = '#include <rind/UfaHook.h>\n'
CLOCK = '#include <engine/UfaClock.h>\n'


def edit(rel, pairs):
    p = root / rel
    s = p.read_text(encoding="utf-8")
    for old, new in pairs:
        if s.count(old) != 1:
            raise SystemExit(f"{rel}: anchor found {s.count(old)} times: {old[:70]!r}")
        s = s.replace(old, new)
    p.write_text(s, encoding="utf-8", newline="\n")


# gcc on Linux is case sensitive; the repository writes engine/IO.h for the file io.h.
for p in list((root / "src").rglob("*.cpp")) + list((root / "src").rglob("*.h")) + \
        list((root / "include" / "engine").glob("*.h")):
    s = p.read_text(encoding="utf-8", errors="surrogateescape")
    t = s.replace("<engine/IO.h>", "<engine/io.h>")
    if t != s:
        p.write_text(t, encoding="utf-8", errors="surrogateescape", newline="\n")
edit("include/engine/io.h", [("#pragma once\n", "#pragma once\n#include <filesystem>\n")])

# Virtual clock: every game clock read under src/rind (engine FPS counter excluded).
rind = root / "src" / "rind"
for p in list(rind.rglob("*.cpp")) + list(rind.rglob("*.h")):
    if p.name.startswith(("Steam", "Ufa", "Leaderboard")):
        continue
    s = p.read_text(encoding="utf-8", errors="surrogateescape")
    t = s.replace("std::chrono::steady_clock::now()", "rind_ufa::now()")
    t = t.replace("std::chrono::high_resolution_clock::now().time_since_epoch().count()",
                  "rind_ufa::hashTick()")
    if t != s:
        p.write_text(t, encoding="utf-8", errors="surrogateescape", newline="\n")

# ---------------------------------------------------------------- engine
edit("include/engine/Random.h", [
    ("    int randomInt(int min, int max) {\n",
     "    void seed(uint32_t s) { rng.seed(s); }\n\n    int randomInt(int min, int max) {\n"),
])
edit("include/engine/Renderer.h", [
    ("        float getDeltaTime() const { return deltaTime; }\n",
     "        float getDeltaTime() const { return deltaTime; }\n"
     "        // UFA hook (inert unless ufaLoop is set)\n"
     "        std::function<void()> ufaLoop;\n"
     "        void ufaSetDeltaTime(float dt) { deltaTime = dt; }\n"
     "        void ufaFrame() { drawFrame(); }\n"),
])
edit("src/engine/Renderer.cpp", [
    ("    initVulkan();\n    mainLoop();\n}",
     "    initVulkan();\n    if (ufaLoop) {\n        ufaLoop();\n        vkDeviceWaitIdle(device);\n"
     "        return;\n    }\n    mainLoop();\n}"),
])
edit("include/engine/ParticleManager.h", [
    ("#include <engine/Random.h>\n", "#include <engine/Random.h>\n" + CLOCK),
    ("        Random& random = Random::global();\n",
     "        Random ufaRandom;   // particles are visual; under the hook they draw from their own stream\n"
     "        Random& random = rind_ufa::on() ? ufaRandom : Random::global();\n"),
])
edit("src/engine/ParticleManager.cpp", [
    ("float spread, float size) {\n    if (particles.count() >= hardCap) return;\n",
     "float spread, float size) {\n    if (rind_ufa::gfxOff()) return;\n    if (particles.count() >= hardCap) return;\n"),
    ("float lifetime, float fakeAge) {\n    if (particles.count() >= hardCap) return;\n",
     "float lifetime, float fakeAge) {\n    if (rind_ufa::gfxOff()) return;\n    if (particles.count() >= hardCap) return;\n"),
])
edit("include/engine/VolumetricManager.h", [
    ("            if (volumetrics.size() >= hardCap) return;\n",
     "            if (rind_ufa::gfxOff()) return;\n            if (volumetrics.size() >= hardCap) return;\n"),
    ("#pragma once\n", "#pragma once\n" + CLOCK),
])
# Audio cannot reach gameplay; under the hook no sound is played, so nothing is decoded
# and no pitch variation is drawn from the shared stream.
edit("include/engine/AudioManager.h", [("#include <engine/Random.h>\n", "#include <engine/Random.h>\n" + CLOCK)])
edit("src/engine/AudioManager.cpp", [
    ("float volume, float pitchVariation) {\n    if (!m_initialized) return;\n",
     "float volume, float pitchVariation) {\n    if (rind_ufa::on()) return;\n    if (!m_initialized) return;\n"),
    ("float pitchVariation, bool persistent) {\n    if (!m_initialized) return;\n",
     "float pitchVariation, bool persistent) {\n    if (rind_ufa::on()) return;\n    if (!m_initialized) return;\n"),
])

# ---------------------------------------------------------------- game
edit("src/rind/include/rind/GameInstance.h", [
    ("        uint32_t getDifficultyLevel() const { return difficulty; }\n",
     "        uint32_t getDifficultyLevel() const { return difficulty; }\n"
     "        void ufaSetDifficulty(uint32_t d) { difficulty = d; }\n"),
])
edit("src/rind/GameInstance.cpp", [
    ("#include <rind/GameInstance.h>\n", "#include <rind/GameInstance.h>\n" + HOOK),
    ("void rind::GameInstance::run() {\n    renderer->run();\n}",
     "void rind::GameInstance::run() {\n    if (rind_ufa::on()) {\n"
     "        renderer->ufaLoop = [this]() { rind_ufa::serve(this, renderer.get()); };\n    }\n"
     "    renderer->run();\n}"),
])
edit("src/rind/include/rind/Enemy.h", [("#include <engine/Random.h>\n", "#include <engine/Random.h>\n" + CLOCK)])
edit("src/rind/include/rind/Player.h", [
    ("#include <engine/Random.h>\n", "#include <engine/Random.h>\n" + HOOK),
    ("    class Player : public CharacterEntity {\n    public:\n",
     "    class Player : public CharacterEntity {\n        friend struct ::rind_ufa::PlayerAccess;\n    public:\n"),
    ("            if (!isMain) {\n",
     "            if (!isMain) {\n                if (rind_ufa::on()) rind_ufa::event(\"pickup\", 1.0f, std::string(\"status:\") + status.statusText, nullptr, \"self\");\n"),
])
edit("src/rind/include/rind/Grenade.h", [
    ("#include <engine/Random.h>\n", "#include <engine/Random.h>\n" + HOOK),
    ("                    enemy->damage(damage);\n                    if (player) {\n",
     "                    {\n                        rind_ufa::AgentScope ufaScope(player ? \"grenade\" : nullptr);\n"
     "                        enemy->damage(damage);\n                    }\n                    if (player) {\n"),
    # the blast hits the thrower too: never report that as an enemy attack
    ("                    static_cast<rind::Player*>(other)->damage(damage);\n",
     "                    rind_ufa::HurtScope ufaHurt(player ? \"self\" : \"enemy\", player ? \"own_grenade\" : \"boss_grenade\");\n"
     "                    static_cast<rind::Player*>(other)->damage(damage);\n"),
])
# The Missile's player member is the target (MissileBoss passes targetPlayer), so enemies it
# hits stay unattributed and the blast on the player is an enemy attack.
edit("src/rind/include/rind/Missile.h", [
    ("#include <engine/Random.h>\n", "#include <engine/Random.h>\n" + HOOK),
    ("                    static_cast<rind::Player*>(other)->damage(damage);\n",
     "                    rind_ufa::HurtScope ufaHurt(\"enemy\", \"boss_missile\");\n"
     "                    static_cast<rind::Player*>(other)->damage(damage);\n"),
])
edit("src/rind/Enemy.cpp", [
    ("    setHealth(getHealth() - amount);\n    if (getHealth() <= 0.0f) {\n",
     "    setHealth(getHealth() - amount);\n"
     "    if (rind_ufa::on()) rind_ufa::enemyDamaged(this, amount, getHealth() <= 0.0f);\n"
     "    if (getHealth() <= 0.0f) {\n"),
    ("#include <rind/Player.h>\n", "#include <rind/Player.h>\n" + HOOK),
])
edit("src/rind/Player.cpp", [
    # the delta the game itself receives: game_time_s is the sum of these, not a counter
    ("void rind::Player::update(float deltaTime) {\n",
     "void rind::Player::update(float deltaTime) {\n"
     "    if (rind_ufa::on()) rind_ufa::g_game_s += deltaTime;\n"),
    # a real shot left the gun (the overheating shot returned above)
    ("    glm::vec3 gunPos = glm::vec3(gunEndPosition->getWorldTransform()[3]);\n"
     "    particleManager->burstParticles(\n        gunPos,\n        trailColor,\n        rayDir * 10.0f,\n",
     "    glm::vec3 gunPos = glm::vec3(gunEndPosition->getWorldTransform()[3]);\n"
     "    if (rind_ufa::on()) rind_ufa::event(\"weapon_fired\", 1.0f, \"laser\", nullptr, \"self\");\n"
     "    particleManager->burstParticles(\n        gunPos,\n        trailColor,\n        rayDir * 10.0f,\n"),
    ("            character->damage(damageAmount);\n            if (character->getState() == EnemyState::Idle) {\n",
     "            if (rind_ufa::on() && character->getHealth() > 0.0f) rind_ufa::event(\"hit\", damageAmount, \"laser\", character, \"self\");\n"
     "            {\n                rind_ufa::AgentScope ufaScope(\"laser\");\n"
     "                character->damage(damageAmount);\n            }\n"
     "            if (character->getState() == EnemyState::Idle) {\n"),
    ("            character->damage(damageAmount);\n            audioManager->playSound(\"punch_hit\", 0.75f, 0.1f);\n",
     "            if (rind_ufa::on() && character->getHealth() > 0.0f) rind_ufa::event(\"hit\", damageAmount, \"punch\", character, \"self\");\n"
     "            {\n                rind_ufa::AgentScope ufaScope(\"punch\");\n"
     "                character->damage(damageAmount);\n            }\n"
     "            audioManager->playSound(\"punch_hit\", 0.75f, 0.1f);\n"),
    ("    setHealth(std::min(getHealth() - amount, getMaxHealth()));\n",
     "    setHealth(std::min(getHealth() - amount, getMaxHealth()));\n"
     "    if (rind_ufa::on()) rind_ufa::playerHurt(amount, getWorldPosition().y < -30);\n"),
    ("        isDead = true;\n#if RIND_ENABLE_STEAM\n",
     "        isDead = true;\n"
     "        if (rind_ufa::on()) rind_ufa::playerDied();\n"
     "#if RIND_ENABLE_STEAM\n"),
])
print("patched", root)
