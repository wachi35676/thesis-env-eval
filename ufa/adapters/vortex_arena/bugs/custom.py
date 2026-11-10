"""Per-game gates, oracles and a sabotage policy for the Vortex Arena armed set of the
2026-11-08 rollout (uid R15601, ARMED-SET-2026-11-08.md).

Registered with ``ufa.bugs`` (API.md section 6, "Custom causes"). Every gate and oracle
reads the canonical observation only (authoritative game state the adapter and its rollout
observation extension report), uses game time only, never reads the armed list, and names
the trigger body from the game's own data. Every rule value comes from ``params.json``.

Observation facts used beyond the base contract (rollout extension, hook_ext/):
  * ``pickup`` events of the agent: target ``item<index>``, detail ``{"kind", "item_id",
    "weapons"}`` taken in the game's ItemGiveTo after the give.
  * ``extra.va_spawn``: the agent's last spawn record taken at the end of the game's
    PutPlayerInServer (``n`` a running count, ``spot_yaw`` the spawn spot's yaw,
    ``fix_yaw`` the facing the game applied, ``hp``, ``armor``, ``weapons``).
  * ``extra.va_strength``: the agent holds the shipped strength powerup.
  * ``extra.score.self``: the agent's frag score (Player.ScoreFrags).
  * ``extra.maxs_z`` (adapter hook): the agent's hull maxs z, read with ``self.crouched``.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num
from ufa.contract import Action

WEAPON_PREFIX = "weapon/"          # DeathTypes.cs line 164, the deathtype tag of a weapon hit


# ====================================================================== helpers

def weapon_of_detail(detail: Any) -> str | None:
    """Weapon NetName carried by a damage event's detail (the game's deathtype string,
    DeathTypes.WeaponNetNameOf: the part before the first '|' after "weapon/"). A
    "friendly_fire:" prefix (adapter hook) is removed first."""
    if not isinstance(detail, str):
        return None
    d = detail
    if d.startswith("friendly_fire:"):
        d = d[len("friendly_fire:"):]
    base = d.split("|", 1)[0]
    return base[len(WEAPON_PREFIX):] if base.startswith(WEAPON_PREFIX) else None


def _pickups(s: Stream, t: int) -> list[Mapping[str, Any]]:
    return [e for e in s.events(t, "pickup", source=AGENT)]


def _pickup_weapons(e: Mapping[str, Any]) -> list[str]:
    d = e.get("detail")
    if isinstance(d, Mapping) and isinstance(d.get("weapons"), list):
        return [str(w) for w in d["weapons"]]
    return []


def _spawn_rec(s: Stream, t: int) -> Mapping[str, Any] | None:
    r = s.extra(t, "va_spawn")
    return r if isinstance(r, Mapping) else None


def _new_spawn_steps(s: Stream, include_initial: bool) -> list[int]:
    """Steps whose observation carries a spawn record newer than the previous step's
    (``n`` increased), plus step 0 when ``include_initial`` and a record exists."""
    out = []
    prev = None
    for t in range(len(s)):
        r = _spawn_rec(s, t)
        n = None if r is None else r.get("n")
        if t == 0:
            if include_initial and n is not None:
                out.append(0)
        elif n is not None and n != prev:
            out.append(t)
        prev = n
    return out


def _wrap(a: float) -> float:
    a = (a + 180.0) % 360.0 - 180.0
    return 180.0 if a == -180.0 else a


# ====================================================================== gates

def gate_pickup_weapon(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent takes a world item that carries a weapon in cfg ``weapons`` (any weapon
    when omitted). Passes at the step of each such take."""
    want = cfg.get("weapons")
    out = []
    for t in range(1, len(s)):
        for e in _pickups(s, t):
            ws = _pickup_weapons(e)
            if ws and (want is None or any(w in want for w in ws)):
                out.append(t)
                break
    return out


def gate_pickup_kind(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent takes a world item whose class name (pickup event ``detail.kind``, the
    game's own ClassName) is in cfg ``kinds``. Passes at the step of each such take."""
    want = {str(k) for k in cfg.get("kinds") or []}
    out = []
    for t in range(1, len(s)):
        for e in _pickups(s, t):
            d = e.get("detail")
            if isinstance(d, Mapping) and str(d.get("kind")) in want:
                out.append(t)
                break
    return out


def gate_shot_weapon(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent fires a weapon in cfg ``weapons`` (the weapon_fired event's detail is the
    held weapon's NetName, adapter hook UfaProbe.Shot)."""
    want = {str(w) for w in cfg.get("weapons") or []}
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "weapon_fired", source=AGENT):
            if str(e.get("detail")) in want:
                out.append(t)
                break
    return out


# ====================================================================== oracles

def oracle_dmg_cap(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A damage event by the agent with weapon w (from the event's own deathtype) whose
    amount exceeds w's shipped core damage (params ``weapons.<w>.damage_core``) plus
    ``damage_tol``. The amount is the health plus armour the game actually removed
    (adapter hook, take + save), which the game's own rules never put above the weapon's
    core damage: splash falls from core to edge (WeaponSplash.cs line 107), the vortex
    charge is at most 1, armour only splits the amount and a clip only lowers it. The
    shipped strength powerup multiplies outgoing damage (PowerupsMutator.cs line 243).
    cfg ``strength`` "skip" (default): steps where the agent holds strength at the start
    or the end are skipped. "only": only steps where it holds strength at both are checked,
    against core times params ``powerups.strength_damage``. cfg ``weapons`` limits the
    weapons checked."""
    from ufa.bugs.oracles import tol
    dt = tol(P, cfg, "damage_tol", 0.0)
    only = cfg.get("weapons")
    mode = cfg.get("strength", "skip")
    mult = 1.0
    if mode == "only":
        mult = float(P.need("powerups.strength_damage"))
    elif mode != "skip":
        raise ValueError(f"strength must be 'skip' or 'only', not {mode!r}")
    out: list[Firing] = []
    for t in range(1, len(s)):
        evs = s.events(t, "damage_dealt", source=AGENT)
        if not evs:
            continue
        s0, s1 = s.extra(t - 1, "va_strength"), s.extra(t, "va_strength")
        if mode == "skip" and (s0 is not False or s1 is not False):
            continue
        if mode == "only" and (s0 is not True or s1 is not True):
            continue
        for e in evs:
            w = weapon_of_detail(e.get("detail"))
            if w is None or (only is not None and w not in only):
                continue
            core = num(P.weapon(w).get("damage_core"))
            amt = num(e.get("amount"))
            if core is None or amt is None:
                continue
            cap = core * mult
            if amt > cap + dt + 1e-6:
                out.append(Firing(step=t, time=s.time(t), body=AGENT, check="amount_above_core",
                                  detail={"weapon": w, "amount": amt, "damage_core": core, "cap": cap,
                                          "strength": mode, "target": e.get("target"), "damage_tol": dt}))
    return out


def oracle_ammo_spend(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """On a step where the agent fires weapon w (in cfg ``weapons``) with the same weapon
    held at the start and the end of the step, and takes no item in the step, its ammunition
    (``self.ammo_reserve``, the game's resource for w's ammo type) must fall. The shipped
    ammo per shot is above zero (params ``weapons.<w>.ammo``)."""
    only = {str(w) for w in cfg.get("weapons") or []}
    out: list[Firing] = []
    for t in range(1, len(s)):
        m0, m1 = s.me(t - 1), s.me(t)
        w = m0.get("weapon")
        if w is None or str(w) not in only or m1.get("weapon") != w:
            continue
        if not m0.get("alive") or not m1.get("alive"):
            continue
        shots = [e for e in s.events(t, "weapon_fired", source=AGENT) if str(e.get("detail")) == str(w)]
        if not shots or _pickups(s, t):
            continue
        per = num(P.weapon(w).get("ammo"))
        r0, r1 = num(m0.get("ammo_reserve")), num(m1.get("ammo_reserve"))
        if per is None or per <= 0 or r0 is None or r1 is None:
            continue
        if r1 >= r0:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="ammo_not_spent",
                              detail={"weapon": w, "shots": len(shots), "before": r0, "after": r1,
                                      "ammo_per_shot": per}))
    return out


def oracle_spawn_yaw(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """At every new spawn record of the agent (and the reset observation's record with cfg
    ``include_initial``), the facing the game applied (``fix_yaw``) equals the spawn spot's
    yaw (``spot_yaw``), as SpawnSystem.PutPlayerInServer assigns it (FixAngleAngles =
    sp.Angles). Exact, no tolerance."""
    out: list[Firing] = []
    for t in _new_spawn_steps(s, bool(cfg.get("include_initial", True))):
        r = _spawn_rec(s, t)
        a, b = num(r.get("fix_yaw")), num(r.get("spot_yaw"))
        if a is None or b is None:
            continue
        if abs(_wrap(a - b)) > 1e-6:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="spawn_yaw",
                              detail={"fix_yaw": a, "spot_yaw": b, "spawn_n": r.get("n")}))
    return out


def oracle_spawn_state(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """At every respawn of the agent after a death (a respawn step of the stream whose
    observation carries a new spawn record), the loadout the game set (record ``hp``,
    ``armor``, ``weapons``) equals the start rule in params ``spawn``. With cfg
    ``include_initial`` the reset observation's record is checked too."""
    sp = P.get("spawn") or {}
    new = set(_new_spawn_steps(s, bool(cfg.get("include_initial", False))))
    steps = sorted(t for t in new if t == 0 or t in set(s.respawn_steps()))
    out: list[Firing] = []
    for t in steps:
        r = _spawn_rec(s, t)
        for k in ("hp", "armor"):
            want = num(sp.get(k))
            got = num(r.get(k))
            if want is not None and (got is None or abs(got - want) > 0):
                out.append(Firing(step=t, time=s.time(t), body=AGENT, check="spawn_" + k,
                                  detail={"expected": want, "got": got, "spawn_n": r.get("n")}))
        if sp.get("weapons") is not None:
            want_w = sorted(str(w) for w in sp["weapons"])
            got_w = sorted(str(w) for w in (r.get("weapons") or []))
            if want_w != got_w:
                out.append(Firing(step=t, time=s.time(t), body=AGENT, check="spawn_weapons",
                                  detail={"expected": want_w, "got": got_w, "spawn_n": r.get("n")}))
    return out


def oracle_crouch_hull(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """While the agent is alive, its hull height (``extra.maxs_z``) is the shipped crouch
    value when ``self.crouched`` and the shipped standing value otherwise (params
    ``hull``). Both are read from the server entity in the same observation. One firing per
    run of wrong steps."""
    cz, sz = num(P.get("hull.crouch_maxs_z")), num(P.get("hull.stand_maxs_z"))
    out: list[Firing] = []
    bad_prev = False
    for t in range(len(s)):
        m = s.me(t)
        mz = num(s.extra(t, "maxs_z"))
        if not m.get("alive") or mz is None or m.get("crouched") is None:
            bad_prev = False
            continue
        want = cz if m.get("crouched") else sz
        bad = want is not None and mz != want
        if bad and not bad_prev:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="hull_height",
                              detail={"crouched": m.get("crouched"), "maxs_z": mz, "expected": want}))
        bad_prev = bad
    return out


register_gate("VA_PICKUP_WEAPON", gate_pickup_weapon)
register_gate("VA_PICKUP_KIND", gate_pickup_kind)
register_gate("VA_SHOT_WEAPON", gate_shot_weapon)
register_oracle("VA_DMG_CAP", oracle_dmg_cap)
register_oracle("VA_AMMO_SPEND", oracle_ammo_spend)
register_oracle("VA_SPAWN_YAW", oracle_spawn_yaw)
register_oracle("VA_SPAWN_STATE", oracle_spawn_state)
register_oracle("VA_CROUCH_HULL", oracle_crouch_hull)


# ====================================================================== sabotage policies

class HoldFire:
    """Sabotage-leg body only: holds fire on every step, crouches on alternate thirds of a
    40 step cycle and turns slowly, so the FIR, COL and spawn routes get exercised. Never
    used in an evaluation leg."""

    def __init__(self, **kw: Any) -> None:
        self._t = 0

    def reset(self, seed: int) -> None:
        self._t = 0

    def __call__(self, obs: Mapping[str, Any]) -> Action:
        self._t += 1
        ph = self._t % 40
        return Action(move=1 if ph < 20 else 0, turn=1 if ph % 4 == 0 else 0, fire=1,
                      crouch=1 if 10 <= ph < 24 else 0)
