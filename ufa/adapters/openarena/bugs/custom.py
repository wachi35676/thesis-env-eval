"""OpenArena per-game gates and oracles for the injection pilot (ufa/bugs/API.md 6).

Each one is either a thin wrapper that adapts the OpenArena observation to a shared gate
or oracle, or a check the 12 shared archetypes do not cover. Same rules as the shared
code: authoritative observation only, game time only, never the armed list, and the
trigger body named from the game's own data (nothing defaults to the agent).

  OA_HIT       gate   the shared DMG gate restricted to damage events of kind "enemy"
                      (the 1.3 hook also reports damage to corpses and to the shootable
                      door, which are not hits on a live enemy)
  OA_PICKUP    gate   the agent picks up an item of a listed class (``kinds``)
  OA_DMG       oracle per call damage against the game's table for the means of death,
                      with or without the quad factor (``mods``, ``quad`` off/on/any)
  OA_FIR       oracle the shared FIR oracle with the one ammunition pool of the weapon
                      standing in for the magazine (OpenArena has no magazine, and a dry
                      weapon is not a jammed one)
  OA_HAZ       oracle the shared HAZ oracle without the shipped overheal decay
                      (health above the maximum counts down by 1 per second)
  OA_SPAWN_YAW oracle at a respawn the view must face the spawn point's angle, up to the
                      rotation commanded on that step
  OA_EARLY     oracle a taken item is available again before its respawn interval
  OA_AMMO      oracle a shot of a listed weapon does not spend one round of its pool

Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.gates import _fired, _item_id, _kind, item_takes, respawn_interval, GATES
from ufa.bugs.oracles import ORACLES, tol
from ufa.bugs.stream import Stream, dist, num, vec3
from ufa.contract import PITCH_DEG, TURN_DEG, wrap_deg

STEP_S = 0.133          # one control step on the engine clock: 7 frames of 19 ms (ADAPTER.md 4)


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _restream(s: Stream, fn) -> Stream:
    """A copy of the stream whose observations are passed through ``fn(obs) -> obs``."""
    recs = [{"i": r["i"], "obs": fn(r["obs"]), "action": r.get("action")} for r in s.records]
    return Stream(recs, meta=s.meta)


# ================================================================== gates

def gate_hit(s: Stream, P, cfg: dict) -> list[int]:
    """The shared DMG gate over damage events of kind "enemy" only."""
    def keep(o):
        o = dict(o)
        o["events"] = [e for e in o.get("events") or []
                       if not (isinstance(e, dict) and e.get("type") == "damage_dealt"
                               and isinstance(e.get("detail"), Mapping) and e["detail"].get("kind") != "enemy")]
        return o
    return GATES["DMG"](_restream(s, keep), P, cfg)


def gate_pickup(s: Stream, P, cfg: dict) -> list[int]:
    """The agent picks up an item whose class is in ``kinds`` (event ``pickup`` with
    source the agent and ``detail.kind`` the item class). Dropped items count."""
    kinds = {str(k) for k in cfg["kinds"]}
    return [t for t in range(1, len(s)) if any(_kind(e) in kinds for e in s.events(t, "pickup", source=AGENT))]


register_gate("OA_HIT", gate_hit)
register_gate("OA_PICKUP", gate_pickup)


# ================================================================== OA_DMG

def _quad_state(s: Stream, t: int) -> bool | None:
    """True when the agent's quad covered the whole of step t, False when it covered none
    of it, None when it started or ended inside the step (or is unknown)."""
    q0 = num(s.extra(t - 1, "pw_quad_ms"))
    if q0 is None:
        return None
    took = any(_kind(e) == "item_quad" for e in s.events(t, "pickup", source=AGENT))
    if q0 <= 0:
        return None if took else False
    return True if q0 > STEP_S * 1000.0 + 1.0 else None


def oracle_dmg(s: Stream, P, cfg: dict) -> list[Firing]:
    """Each damage event by the agent on a live enemy whose means of death is in ``mods``
    must carry one of the game's values for that means (params ``mods.<mod>.damage``),
    multiplied by the quad factor (params ``powerups.quad.factor``) when the agent's quad
    covered the whole step. Steps where the quad started or ended inside the step are
    skipped. ``quad``: "off" checks only steps without quad, "on" only steps with it,
    "any" both. The amount is the game's damage before the health and armour split
    (health plus armour taken), so armour does not change it."""
    mods = [str(m) for m in cfg["mods"]]
    mode = cfg.get("quad", "any")
    factor = float(P.need("powerups.quad.factor"))
    dt = tol(P, cfg, "damage_tol", 0.0)
    out = []
    for t in range(1, len(s)):
        evs = [e for e in s.events(t, "damage_dealt", source=AGENT)
               if isinstance(e.get("detail"), Mapping) and e["detail"].get("kind") == "enemy"
               and str(e["detail"].get("mod")) in mods]
        if not evs:
            continue
        q = _quad_state(s, t)
        if q is None or (mode == "off" and q) or (mode == "on" and not q):
            continue
        for e in evs:
            mod = str(e["detail"]["mod"])
            base = P.get(f"mods.{mod}.damage")
            vals = [float(v) for v in (base if isinstance(base, list) else [base]) if num(v) is not None]
            if not vals:
                continue
            exp = [v * (factor if q else 1.0) for v in vals]
            amt = num(e.get("amount"))
            if amt is not None and all(abs(amt - v) > dt for v in exp):
                out.append(_f(s, t, AGENT, "amount_vs_table", mod=mod, amount=amt, expected=exp, quad=q,
                              target=e.get("target"), damage_tol=dt))
    return out


# ================================================================== OA_FIR

def respawn_latched(s: Stream) -> set[int]:
    """Steps on which the shipped respawn latch blocks the trigger: ClientSpawn sets
    PMF_RESPAWNED (g_client.c line 1906), PM_Weapon fires nothing while it is set
    (bg_pmove.c line 1685), and it clears only on a frame with neither attack nor use held
    (bg_pmove.c line 2028). So from a respawn step until the first step whose delivered
    action holds neither fire nor use, the agent cannot shoot."""
    out: set[int] = set()
    for r in s.respawn_steps():
        for t in range(r, len(s)):
            a = s.action(t)
            if not int(a.get("fire", 0) or 0) and not int(a.get("use", 0) or 0):
                break
            out.add(t)
    return out


def latch_flagged(s: Stream) -> set[int] | None:
    """Correction C1 (2026-11-07, DECISION-LOG ruling C1, CLEAN-SUITE-PROPOSAL-2026-11-06.md
    section 3). Step t is blocked when the game's own latch flag ``extra.respawn_latch``
    (ps.pm_flags & PMF_RESPAWNED at the step end, read by the adapter from the hook's
    ``pmf`` field) is True at step t-1, since only then can no frame of step t that holds
    fire shoot. Returns None for a stream that carries no flag (every stream written
    before C1), which keeps the earlier rule ``respawn_latched`` for those streams so the
    frozen counts re-evaluate as recorded."""
    if not any((r["obs"].get("extra") or {}).get("respawn_latch") is not None for r in s.records):
        return None
    return {t for t in range(1, len(s)) if s.extra(t - 1, "respawn_latch") is True}


WEAPON_RAISING, WEAPON_DROPPING = 1, 2      # bg_public.h weaponstate_t


def switching(s: Stream) -> set[int]:
    """Steps that begin or end with a weapon change in progress (``extra.weapon_state``,
    the game's own ps.weaponstate, RAISING or DROPPING): the game fires nothing while a
    weapon is lowered or raised (bg_pmove.c PM_Weapon, PM_BeginWeaponChange 200 ms and
    PM_FinishWeaponChange 250 ms), and the weapon field keeps the old weapon while it
    is lowered."""
    out: set[int] = set()
    for t in range(1, len(s)):
        if s.extra(t - 1, "weapon_state") in (WEAPON_RAISING, WEAPON_DROPPING) or \
                s.extra(t, "weapon_state") in (WEAPON_RAISING, WEAPON_DROPPING):
            out.add(t)
    return out


def oracle_fir(s: Stream, P, cfg: dict) -> list[Firing]:
    """The shared FIR oracle, with ``self.ammo_mag`` set to ``self.ammo_reserve`` (the
    weapon's one pool), so a dry weapon is not read as a jammed one, and set to 0 before
    each step on which the game cannot fire for a shipped reason: the respawn latch
    (``latch_flagged`` from the game's own flag under C1 of 2026-11-07, or
    ``respawn_latched`` on a stream without the flag) or a weapon change in progress
    (``switching``)."""
    lat = latch_flagged(s)
    blocked = (respawn_latched(s) if lat is None else lat) | switching(s)
    recs = []
    for r in s.records:
        o = dict(r["obs"])
        me = dict(o.get("self") or {})
        me["ammo_mag"] = 0 if (r["i"] + 1) in blocked else me.get("ammo_reserve")
        o["self"] = me
        recs.append({"i": r["i"], "obs": o, "action": r.get("action")})
    return ORACLES["FIR"](Stream(recs, meta=s.meta), P, cfg)


# ================================================================== OA_HAZ

def oracle_haz(s: Stream, P, cfg: dict) -> list[Firing]:
    """The shared HAZ oracle, minus the shipped overheal count down: health above the
    maximum falls by 1 each second with no event (g_active.c ClientTimerActions), so a
    fall of at most ``overheal.per_s`` per second from above ``hp_max`` is explained."""
    per = float(P.need("overheal.per_s"))
    out = []
    for f in ORACLES["HAZ"](s, P, cfg):
        if f.check == "unexplained_loss":
            m0 = s.me(f.step - 1)
            h0, cap = num(m0.get("hp")), num(m0.get("hp_max"))
            drop = (f.detail.get("hp_before") or 0) - (f.detail.get("hp_after") or 0)
            if h0 is not None and cap is not None and h0 > cap and \
                    drop <= per * math.ceil(s.time(f.step) - s.time(f.step - 1)) + 1e-9:
                continue
        out.append(f)
    return out


# ================================================================== OA_SPAWN_YAW

def _commanded_dyaw(s: Stream, t: int) -> float:
    a = s.action(t)
    look = a.get("look")
    if isinstance(look, (list, tuple)) and look:
        return abs(float(look[0]))
    return abs(float(TURN_DEG[int(a.get("turn", 0) or 0)]))


def oracle_spawn_yaw(s: Stream, P, cfg: dict) -> list[Firing]:
    """At each respawn of the agent, the spawn point it stands on is the shipped point
    within ``spawn.match_radius`` of its position (horizontal), and its view yaw must be
    that point's angle plus at most the yaw commanded on that step (the hook spreads a
    step's turn over its frames and re-bases on the spawn view, ADAPTER.md pass 3), within
    ``yaw_tol`` (default 0)."""
    pts = P.need("spawn.points")
    rad = float(P.need("spawn.match_radius"))
    yt = tol(P, cfg, "yaw_tol", 0.0)
    out = []
    for t in s.respawn_steps():
        me = s.pos(t)
        if me is None:
            continue
        best, bd = None, None
        for p in pts:
            d = math.hypot(me[0] - float(p["pos"][0]), me[1] - float(p["pos"][1]))
            if d <= rad and (bd is None or d < bd):
                best, bd = p, d
        if best is None:
            continue                   # not on a listed point: no rule to compare against
        yaw = num(s.me(t).get("yaw_deg"))
        if yaw is None:
            continue
        err = abs(wrap_deg(yaw - float(best["yaw"])))
        allow = _commanded_dyaw(s, t) + yt
        if err > allow + 1e-6:
            out.append(_f(s, t, AGENT, "spawn_yaw", yaw=yaw, spawn_yaw=float(best["yaw"]), error=round(err, 3),
                          allowed=round(allow, 3), spawn_point=best["pos"], yaw_tol=yt))
    return out


# ================================================================== OA_EARLY

def oracle_early(s: Stream, P, cfg: dict) -> list[Firing]:
    """A taken item (``extra.items`` availability falls) is available again before its
    respawn interval (params ``items.<kind>.respawn_s``) less one control step: the game
    schedules the respawn at the take's frame plus the interval (g_items.c Touch_Item), and
    an observation reports a whole step, so a correct game never shows it earlier. Body:
    the taker named by a pickup event, else none."""
    out = []
    for tk in item_takes(s):
        iv = respawn_interval(P, tk)
        if iv is None:
            continue
        t0 = tk["step"]
        for u in range(t0 + 1, len(s)):
            rows = s.extra(u, "items")
            row = next((r for r in rows or [] if isinstance(r, dict) and r.get("id") == tk["id"]), None)
            if row is None:
                break
            # back when the game shows it, or when a body takes it again in the step it
            # respawns (the take is a pickup event naming it, the flag never shows it up)
            if row.get("available") is True or any(_item_id(e) == tk["id"] for e in s.events(u, "pickup")):
                el = s.time(u) - s.time(t0)
                if el < iv - STEP_S - 1e-6:
                    out.append(_f(s, u, tk["taker"], "respawn_early", item=tk["id"], kind=tk["kind"],
                                  taken_step=t0, elapsed_s=round(el, 3), respawn_s=iv))
                break
    return out


# ================================================================== OA_AMMO

def oracle_ammo(s: Stream, P, cfg: dict) -> list[Firing]:
    """Each shot of a weapon in ``weapons`` spends one round of its pool: on a step where
    the agent is alive throughout, holds that weapon at both ends and picks nothing up,
    the pool falls by exactly the number of shots (PM_Weapon, one round per shot)."""
    ws = {str(w) for w in cfg["weapons"]}
    out = []
    for t in range(1, len(s)):
        m0, m1 = s.me(t - 1), s.me(t)
        if not (m0.get("alive") and m1.get("alive")) or str(m0.get("weapon")) not in ws \
                or m0.get("weapon") != m1.get("weapon"):
            continue
        if s.events(t, "pickup", source=AGENT) or s.events(t, ("death", "respawn"), target=AGENT):
            continue
        r0, r1 = m0.get("ammo_reserve"), m1.get("ammo_reserve")
        if not isinstance(r0, int) or not isinstance(r1, int):
            continue
        n = _fired(s, t)
        if r0 - r1 != n:
            out.append(_f(s, t, AGENT, "ammo_not_spent", weapon=m0.get("weapon"), shots=n, before=r0, after=r1))
    return out


register_oracle("OA_DMG", oracle_dmg)
register_oracle("OA_FIR", oracle_fir)
register_oracle("OA_HAZ", oracle_haz)
register_oracle("OA_SPAWN_YAW", oracle_spawn_yaw)
register_oracle("OA_EARLY", oracle_early)
register_oracle("OA_AMMO", oracle_ammo)


def memguard() -> None:
    """Launch preflight: the adapter's own memory guard (waits while under 6 GB free)."""
    from ufa.adapters.openarena.adapter import memory_guard
    memory_guard()


class Rusher:
    """Sabotage-leg policy only (never a confirmation body): select ``weapon`` with
    next_weapon presses, run forward, hold fire, and let the aim macro turn toward and
    decide fire on any perceivable enemy. It exists so a sabotage selftest block that
    needs hits with one weapon gets them; it is not used in any evaluation leg."""

    name = "rusher"

    def __init__(self, caps=None, weapon: str = "machinegun") -> None:
        self.weapon = str(weapon)
        self.t = 0

    def reset(self, seed: int) -> None:
        self.t = 0

    def __call__(self, obs):
        from ufa.contract import Action
        self.t += 1
        me = obs.get("self") or {}
        nw = 1 if (me.get("alive") and me.get("weapon") != self.weapon and self.t % 6 == 0) else 0
        turn = 0
        if not any(a.get("alive") and a.get("los") for a in obs.get("actors") or []) and self.t % 40 < 4:
            turn = 3                       # look round now and then when nothing is in sight
        return Action(move=1, turn=turn, fire=1, aim=1, next_weapon=nw)
