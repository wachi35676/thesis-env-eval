"""Unvanquished per-game gate and oracles, rollout of 2026-11-08 (ufa/bugs/API.md 6).

Same rules as the shared code and as ufa/adapters/et_legacy/bugs/custom.py: authoritative
observation only (the hook's agent record, bugs/apply_obs_rollout.py), game time only, never
the armed list, the trigger body named from the game's own data.

  UNV_REFILL      gate    every step at which the agent's ammunition refill count rises
                          (G_RefillAmmo ran for the agent, which it does only when the
                          magazine or the clips are below the maximum and a powered friendly
                          armoury is within ENTITY_USE_RANGE, sg_weapon.cpp G_FindAmmo)
  UNV_REFILL      oracle  at those steps the magazine and the clips just after the refill must
                          equal the weapon's shipped maxAmmo and maxClips (G_RefillAmmo calls
                          GiveMaxClips and GiveFullClip, sg_weapon.cpp lines 147 to 176)
  UNV_HAZ         oracle  the shared HAZ oracle, unexplained losses only. Gains are not checked,
                          because the shipped medistation and medkit heal with no pickup event
  UNV_SPAWN_YAW   oracle  at a respawn, the view must face the yaw the shipped ClientSpawn was
                          about to set (hook record spawn.yaw), up to the rotation commanded on
                          that step plus ``yaw_tol``. Steps with the aim macro on are skipped.
  Runner          policy  sabotage legs only: run forward and fire, aim macro off.

Standard library only.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.oracles import ORACLES, tol
from ufa.bugs.stream import Stream, num
from ufa.contract import TURN_DEG, wrap_deg


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _ex(s: Stream, t: int, key: str) -> Any:
    return (s.obs(t).get("extra") or {}).get(key)


def _rises(s: Stream, key: str) -> list[int]:
    out = []
    for t in range(1, len(s)):
        n0, n1 = _ex(s, t - 1, key), _ex(s, t, key)
        if isinstance(n0, int) and isinstance(n1, int) and n1 > n0:
            out.append(t)
    return out


def gate_refill(s: Stream, P, cfg: dict) -> list[int]:
    return _rises(s, "refill_n")


def oracle_refill(s: Stream, P, cfg: dict) -> list[Firing]:
    out = []
    for t in _rises(s, "refill_n"):
        r = _ex(s, t, "refill") or {}
        a, c, ma, mc = (num(r.get(k)) for k in ("ammo", "clips", "max_ammo", "max_clips"))
        if None in (a, c, ma, mc):
            continue
        if a != ma or c != mc:
            out.append(_f(s, t, AGENT, "refill_short", ammo=a, clips=c, max_ammo=ma, max_clips=mc))
    return out


def oracle_haz(s: Stream, P, cfg: dict) -> list[Firing]:
    return [f for f in ORACLES["HAZ"](s, P, cfg) if f.check == "unexplained_loss"]


def _commanded_dyaw(s: Stream, t: int) -> float:
    a = s.action(t)
    look = a.get("look")
    if isinstance(look, (list, tuple)) and look:
        return abs(float(look[0]))
    return abs(float(TURN_DEG[int(a.get("turn", 0) or 0)]))


def oracle_spawn_yaw(s: Stream, P, cfg: dict) -> list[Firing]:
    yt = tol(P, cfg, "yaw_tol", 0.0)
    out = []
    for t in _rises(s, "spawn_n"):
        if not s.alive(t) or int(s.action(t).get("aim", 0) or 0) == 1:
            continue
        want = num((_ex(s, t, "spawn") or {}).get("yaw"))
        yaw = num(s.me(t).get("yaw_deg"))
        if want is None or yaw is None:
            continue
        err = abs(wrap_deg(yaw - want))
        allow = _commanded_dyaw(s, t) + yt
        if err > allow + 1e-6:
            out.append(_f(s, t, AGENT, "spawn_yaw", yaw=yaw, spawn_yaw=want, error=round(err, 3),
                          allowed=round(allow, 3), yaw_tol=yt))
    return out


register_gate("UNV_REFILL", gate_refill)
register_oracle("UNV_REFILL", oracle_refill)
register_oracle("UNV_HAZ", oracle_haz)
register_oracle("UNV_SPAWN_YAW", oracle_spawn_yaw)


class Runner:
    """Sabotage-leg policy only (never a confirmation body): run forward and hold fire, with
    the aim macro off, turning a little now and then."""

    name = "runner"

    def __init__(self, caps=None) -> None:
        self.t = 0

    def reset(self, seed: int) -> None:
        self.t = 0

    def __call__(self, obs):
        from ufa.contract import Action
        self.t += 1
        return Action(move=1, turn=3 if self.t % 40 < 4 else 0, fire=1, aim=0)


# ================================================================== UNV-DMG-01 (2026-11-09, ruling H13)
# R-b with the base read per hit. The hook's per call record on an agent damage against a client
# (group 2 of bugs/apply_obs_rollout.py) carries perp (floor of the target's horizontal speed across
# the agent's horizontal view direction at the damage tap), base (g_speed times the target class's
# speed, ThesisCtl_ClassSpeed) and raw (the damage before modifiers).
#
#   UNV_RB          gate    an agent rifle hit (mod MOD_MACHINEGUN, 4) on an enemy client with
#                           perp at least base
#   UNV_DMG_FACTOR  oracle  an agent rifle hit on a client whose raw damage is not the shipped rifle
#                           damage (params weapons.rifle.damage, 5). Reports the ratio, which the
#                           cause makes 2 (E3, the oracle names its injected value, disclosed)

MOD_MACHINEGUN = 4      # meansOfDeath_t, shared/bg_public.h line 1180 (MOD_UNKNOWN is 0)


def _rifle_hits(s: Stream, t: int) -> list[dict]:
    out = []
    for e in s.events(t, "damage_dealt", source=AGENT):
        d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        if d.get("mod") == MOD_MACHINEGUN and d.get("kind") == "client":
            out.append(d)
    return out


def gate_rb(s: Stream, P, cfg: dict) -> list[int]:
    out = []
    for t in range(1, len(s)):
        for d in _rifle_hits(s, t):
            perp, base = num(d.get("perp")), num(d.get("base"))
            if d.get("rel") == "enemy" and perp is not None and base is not None and base > 0 and perp >= base:
                out.append(t)
                break
    return out


def oracle_dmg_factor(s: Stream, P, cfg: dict) -> list[Firing]:
    want = float(P.need("weapons.rifle.damage"))
    out = []
    for t in range(1, len(s)):
        for d in _rifle_hits(s, t):
            raw = num(d.get("raw"))
            if raw is None or abs(raw - want) <= 1e-6:
                continue
            out.append(_f(s, t, AGENT, "dmg_factor", raw=raw, shipped=want, ratio=round(raw / want, 4),
                          perp=d.get("perp"), base=d.get("base")))
    return out


register_gate("UNV_RB", gate_rb)
register_oracle("UNV_DMG_FACTOR", oracle_dmg_factor)
