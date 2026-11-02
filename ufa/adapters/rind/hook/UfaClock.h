// UFA hook for Rind (uid R15687): virtual clock and switches.
//
// Installed as include/engine/UfaClock.h in the WORKING COPY only. Every value here is
// inert unless the environment variable UFA_HOOK_PORT is set: on() is false, now() is
// the real steady clock and hashTick() is the real high resolution clock, so a build
// run without the variable behaves as the shipped game does.
#pragma once

#include <chrono>
#include <cstdint>
#include <cstdlib>

namespace rind_ufa {

inline bool on() {
    static const bool v = [] {
        const char* p = std::getenv("UFA_HOOK_PORT");
        return p != nullptr && *p != 0;
    }();
    return v;
}

// Game time in nanoseconds. It starts at 1000 s so that timers initialised to the
// clock's epoch (Player::shotTimes) are as old as they are in a real session.
inline constexpr int64_t kClockBaseNs = 1000000000000LL;
inline int64_t g_virtual_ns = kClockBaseNs;
inline uint32_t g_hash_tick = 0;
inline bool g_gfx = false;   // spawn particles and volumetrics (visual only)

inline std::chrono::steady_clock::time_point now() {
    if (on()) {
        return std::chrono::steady_clock::time_point(std::chrono::nanoseconds(g_virtual_ns));
    }
    return std::chrono::steady_clock::now();
}

// Replaces the wall clock salt in the unique entity names of Grenade and Missile.
inline uint32_t hashTick() {
    if (on()) return ++g_hash_tick;
    return static_cast<uint32_t>(std::chrono::high_resolution_clock::now().time_since_epoch().count());
}

inline bool gfxOff() { return on() && !g_gfx; }

}  // namespace rind_ufa
