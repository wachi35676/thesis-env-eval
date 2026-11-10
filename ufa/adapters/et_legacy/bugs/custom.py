"""ET: Legacy per-game oracles and the sabotage policy, rollout of 2026-11-08 (ufa/bugs/API.md 6).

Built after the World of Padman rollout checks (ufa/adapters/world_of_padman/bugs/custom.py),
with the ET game module's own rules. Same rules as the shared code: authoritative observation
only (the hook's agent record, bugs/apply_obs_rollout.py), game time only, never the armed
list, and the trigger body named from the game's own data. Every number is in params.json with
its source.

  ET_REVIVE      oracle  at each revive the agent completes (extra.revive_n rises), the revived
                         teammate's health must equal the shipped rule of ReviveEntity
                         (g_weapon.c lines 356 to 363): STAT_MAX_HEALTH when the agent has the
                         skill SK_MEDIC_FULL_REVIVE, else (int)(STAT_MAX_HEALTH * 0.5), both read
                         before ClientSpawn by the hook.
  ET_HAZ         oracle  the shared HAZ oracle's unexplained losses, minus the shipped count down
                         above the maximum, plus a regeneration check: a rise of the agent's health
                         on a step with no damage taken, no own pickup, no trigger_heal heal and
                         no respawn, death or round event must be the shipped medic regeneration
                         from the previous health (g_active.c ClientTimerActions lines 915 to 935),
                         and a body of any other class must not rise at all.
  ET_SPAWN_YAW   oracle  at a respawn that is not a revive, the view must face the yaw the
                         shipped ClientSpawn was about to set (hook record spawn.yaw), up to the
                         rotation commanded on that step plus ``yaw_tol``. Steps with the aim
                         macro on are skipped, because the macro sets the view itself.
  ET_CAPTURE     gate    the agent captured a spawn flag (extra.capture_n rises), 2026-11-09.
  ET_CAPTURE_SPAWN oracle at that capture, all own targeted spawns enabled and no other team one.
  Runner         policy  sabotage legs only: run forward and fire without the aim macro.

Standard library only.
"""
from __future__ import annotations

import math
from typing import Any

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.gates import register_gate
from ufa.bugs.oracles import ORACLES, tol
from ufa.bugs.stream import Stream, num
from ufa.contract import TURN_DEG, wrap_deg


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _ex(s: Stream, t: int, key: str) -> Any:
    return (s.obs(t).get("extra") or {}).get(key)


# ================================================================== ET_REVIVE

def revive_expected(max0: float, full: bool, frac: float) -> int:
    """The shipped rule, int truncation as the C cast."""
    return int(max0) if full else int(float(max0) * frac)


def oracle_revive(s: Stream, P, cfg: dict) -> list[Firing]:
    frac = float(P.need("revive.partial_frac"))
    out = []
    for t in range(1, len(s)):
        n0, n1 = _ex(s, t - 1, "revive_n"), _ex(s, t, "revive_n")
        if not isinstance(n0, int) or not isinstance(n1, int) or n1 <= n0:
            continue
        rec = _ex(s, t, "revive") or {}
        hp, mx = num(rec.get("hp")), num(rec.get("hp_max_before"))
        if hp is None or mx is None:
            continue
        want = revive_expected(mx, bool(rec.get("full_skill")), frac)
        if int(hp) != want:
            out.append(_f(s, t, AGENT, "revive_health", target=rec.get("target"), hp=int(hp),
                          expected=want, hp_max_before=int(mx), full_skill=bool(rec.get("full_skill"))))
    return out


# ================================================================== ET_HAZ

def regen_expected(h0: int, mx: int, P) -> int:
    """Health after one shipped medic regeneration tick from h0 below the maximum."""
    hi_div = float(P.need("regen.hi_div"))       # 1.11
    lo_cap_div = float(P.need("regen.lo_cap_div"))  # 1.1
    if h0 > mx / hi_div:
        return min(h0 + int(P.need("regen.hi_per_tick")), mx)
    e = h0 + int(P.need("regen.lo_per_tick"))
    if e > mx / lo_cap_div:
        e = int(mx / lo_cap_div)
    return e


def oracle_haz(s: Stream, P, cfg: dict) -> list[Firing]:
    per = float(P.need("overheal.per_s"))
    medic = int(P.need("regen.medic_class"))
    out = []
    for f in ORACLES["HAZ"](s, P, cfg):
        if f.check != "unexplained_loss":
            continue
        m0 = s.me(f.step - 1)
        h0, cap = num(m0.get("hp")), num(m0.get("hp_max"))
        drop = (f.detail.get("hp_before") or 0) - (f.detail.get("hp_after") or 0)
        if h0 is not None and cap is not None and h0 > cap and \
                drop <= per * math.ceil(s.time(f.step) - s.time(f.step - 1)) + 1e-9:
            continue
        out.append(f)
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)):
            continue
        if s.events(t, ("respawn", "death", "round_start", "level_change")):
            continue
        if s.events(t, "damage_taken", target=AGENT) or s.events(t, "pickup", source=AGENT) \
                or s.events(t, "pickup", target=AGENT):
            continue
        heal = _ex(s, t, "heal_in")
        if not isinstance(heal, int) or heal != 0:
            continue                       # not a hook with the heal record, or a cabinet heal
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        mx0, mx1 = num(s.me(t - 1).get("hp_max")), num(s.me(t).get("hp_max"))
        if h0 is None or h1 is None or mx0 is None or h1 <= h0 or mx0 != mx1:
            continue
        if _ex(s, t - 1, "class") != medic:
            out.append(_f(s, t, AGENT, "unexplained_gain", hp_before=h0, hp_after=h1,
                          cls=_ex(s, t - 1, "class")))
            continue
        if h0 >= mx0:
            continue                       # at or above the maximum the timer does not heal
        want = regen_expected(int(h0), int(mx0), P)
        if int(h1) != want:
            out.append(_f(s, t, AGENT, "regen_mismatch", hp_before=h0, hp_after=h1,
                          expected=want, hp_max=mx0))
    return out


# ================================================================== ET_SPAWN_YAW

def _commanded_dyaw(s: Stream, t: int) -> float:
    a = s.action(t)
    look = a.get("look")
    if isinstance(look, (list, tuple)) and look:
        return abs(float(look[0]))
    return abs(float(TURN_DEG[int(a.get("turn", 0) or 0)]))


def oracle_spawn_yaw(s: Stream, P, cfg: dict) -> list[Firing]:
    yt = tol(P, cfg, "yaw_tol", 0.0)
    out = []
    for t in range(1, len(s)):
        n0, n1 = _ex(s, t - 1, "spawn_n"), _ex(s, t, "spawn_n")
        if not isinstance(n0, int) or not isinstance(n1, int) or n1 <= n0 or not s.alive(t):
            continue
        sp = _ex(s, t, "spawn") or {}
        if sp.get("revived") or sp.get("yaw") is None:
            continue
        if int(s.action(t).get("aim", 0) or 0) == 1:
            continue
        yaw = num(s.me(t).get("yaw_deg"))
        if yaw is None:
            continue
        want = float(sp["yaw"])
        err = abs(wrap_deg(yaw - want))
        allow = _commanded_dyaw(s, t) + yt
        if err > allow + 1e-6:
            out.append(_f(s, t, AGENT, "spawn_yaw", yaw=yaw, spawn_yaw=want, error=round(err, 3),
                          allowed=round(allow, 3), yaw_tol=yt))
    return out


# ================================================================== ET_CAPTURE (2026-11-09, ruling H9)

def _capture_steps(s: Stream) -> list[int]:
    """Steps where the agent's spawn flag capture count rises (hook record of
    bugs/apply_obs_capture.py, taken at the end of the shipped checkpoint_spawntouch)."""
    out = []
    for t in range(1, len(s)):
        n0, n1 = _ex(s, t - 1, "capture_n"), _ex(s, t, "capture_n")
        if isinstance(n0, int) and isinstance(n1, int) and n1 > n0:
            out.append(t)
    return out


def gate_capture(s: Stream, P, cfg: dict) -> list[int]:
    """P gate of ET-OBJ-02: the agent captured a spawn flag. On oasis the Old City flag starts
    neutral and is a two step chain, the body must reach the flag alive while it is not
    held by its own team (checkpoint_spawntouch returns early for a dead body or the holder)."""
    return _capture_steps(s)


def oracle_capture_spawn(s: Stream, P, cfg: dict) -> list[Firing]:
    """At each spawn flag capture by the agent, the shipped consequence (the toggle loop of
    checkpoint_spawntouch, g_team.c) must hold: every targeted spawn point of the agent's
    team enabled (spawnflags bit 2) and every targeted spawn point of the other team not.
    No number, only the shipped rule."""
    out = []
    for t in _capture_steps(s):
        c = _ex(s, t, "capture") or {}
        on, n = num(c.get("own_on")), num(c.get("own_n"))
        oo, on_n = num(c.get("opp_on")), num(c.get("opp_n"))
        if None in (on, n, oo, on_n):
            continue
        if int(on) != int(n) or int(oo) != 0:
            out.append(_f(s, t, AGENT, "capture_spawns", own_on=int(on), own_n=int(n),
                          opp_on=int(oo), opp_n=int(on_n)))
    return out


# ================================================================== ET_HIT_PERP, ET_DMG_FACTOR (2026-11-09, E1)

def _mp40_calls(s: Stream, t: int, P) -> list:
    """The agent's MP40 damage calls on a client alive before the call, from the hook's per
    call record (bugs/apply_obs_dmgcall.py, extra.dmg_calls)."""
    mod = int(P.need("dmg.mod_mp40"))
    out = []
    for c in _ex(s, t, "dmg_calls") or []:
        if isinstance(c, dict) and c.get("alive_before") and num(c.get("mod")) == mod:
            out.append(c)
    return out


def gate_hit_perp(s: Stream, P, cfg: dict) -> list[int]:
    """R-b gate of ET-DMG-01: an agent MP40 damage call on a live client whose recorded speed
    across the agent's view (floor of ThesisCtl_PerpSpeed at the damage tap) is at least
    g_speed, 320 (params dmg.min_perp)."""
    v0 = float(cfg.get("min_perp", P.need("dmg.min_perp")))
    out = []
    for t in range(1, len(s)):
        if any((num(c.get("perp_v")) or -1) >= v0 for c in _mp40_calls(s, t, P)):
            out.append(t)
    return out


def oracle_dmg_factor(s: Stream, P, cfg: dict) -> list[Firing]:
    """At each agent MP40 damage call on a live client, the damage passed to G_DamageExt must be
    the table damage, 18. A value of factor (2, ruling E3) times it fires. Names its injected
    value (E3, E6), disclosed."""
    base = int(P.need("dmg.mp40_damage"))
    f = int(cfg.get("factor", P.need("dmg.factor")))
    out = []
    for t in range(1, len(s)):
        for c in _mp40_calls(s, t, P):
            d = num(c.get("dmg_in"))
            if d is not None and int(d) == f * base:
                out.append(_f(s, t, AGENT, "damage_factor", dmg_in=int(d), table=base, factor=f,
                              target=c.get("target"), perp_v=c.get("perp_v")))
    return out


register_oracle("ET_REVIVE", oracle_revive)
register_oracle("ET_DMG_FACTOR", oracle_dmg_factor)
register_gate("ET_HIT_PERP", gate_hit_perp)
register_oracle("ET_CAPTURE_SPAWN", oracle_capture_spawn)
register_gate("ET_CAPTURE", gate_capture)
register_oracle("ET_HAZ", oracle_haz)
register_oracle("ET_SPAWN_YAW", oracle_spawn_yaw)


class Runner:
    """Sabotage-leg policy only (never a confirmation body): run forward and hold fire, with
    the aim macro off so the view is the commanded one, turning a little now and then. While
    dead it presses jump on every other step (an edge press), the shipped way to limbo."""

    name = "runner"

    def __init__(self, caps=None) -> None:
        self.t = 0

    def reset(self, seed: int) -> None:
        self.t = 0

    def __call__(self, obs):
        from ufa.contract import Action
        self.t += 1
        if not (obs.get("self") or {}).get("alive"):
            # the shipped way out of the downed state: the body's own jump press takes it to
            # limbo and the next reinforcement wave respawns it (adapter respawn_jump note)
            return Action(jump=1 if self.t % 2 else 0)
        return Action(move=1, turn=3 if self.t % 40 < 4 else 0, fire=1, aim=0)
