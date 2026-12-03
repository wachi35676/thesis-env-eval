"""Custom gates and oracles for the Rexuiz bug set of 2026-12-03 (bug worker for rexuiz_nexuiz_classic).

Everything here reads the authoritative stream only (self fields, actors, events, extra), never the armed list and never a wall clock.
Registered on import. Written and committed before the first evaluation of any cause it serves (batch 1, 2026-12-03).

Kill contexts (cfg ``cond`` of RXD_KIL_CTX and RXD_KIL_COND). A step is judged when the agent makes n >= 1 named kills in it
(kill events with a victim). The weapon is the weapon in hand at the start of the step. ``rising`` is a vertical speed of 100 or more
at the start or the end of the step (the game's ground vertical speed is about -12, a jump gives more than 200, so 100 is a jump
in progress). ``crouched`` is the crouch flag at the start or the end. ``idx`` is the number of the kill in the life of the agent
(first kill is 1) and a multi kill step covers a range. ``d`` is the distance from the agent to the victim at the step start.

  w_nex, w_electro, w_uzi, w_hagar   weapon in hand is that weapon (no other condition)
  rise_sg    weapon is shotgun or laser, rising, not crouched
  crouch_sg  weapon is shotgun, crouched, not rising
  second_sg  weapon is shotgun, not crouched, not rising, a kill with idx 2 in the step
  first_far_sg  weapon is shotgun, not crouched, not rising, a kill with idx 1 in the step, d >= 300

The contexts are exclusive of one another except where the two weapons are different, so a kill credit anomaly made by one cause is never
inside the context of another cause's oracle (the patch conditions in make_armed_set_2026-12-03.py are the same conditions at the call).

Batch 2 additions (2026-12-03 08:50, committed before the fresh block 475960..475965 was evaluated, batch 1 behaviour unchanged):
  crouch_sg_near / crouch_sg_far   weapon is shotgun, crouched, not rising, victim under / at least FAR_D units away
  crouch_sg_hp_hi / crouch_sg_hp_lo  weapon is shotgun, crouched, not rising, the agent's health at the step start at least / under 100
  pair_sg    weapon is shotgun or laser, not crouched, not rising, and a named kill of this life lies at most 2.0 game seconds before the step
  RXD_FIRE_POOL gains cfg ``crouched`` (the shot step has the crouch flag at its start or end), RXD_AMM_NODEC2 is RXD_AMM_NODEC that is
  silent on steps near a next_weapon or reload key press (the hook raises weapon_fired from the attack timer, which a rejected weapon
  switch also moves: the batch 1 oracle fired in clean random play for exactly that reason, see bugs-work/proofs/confirm-batch1.json).

Gates
  RXD_KIL_CTX      steps with an agent kill inside the cfg ``cond`` context.
  RXD_FIRE_POOL    steps at which the agent fires a weapon that draws on an ammunition pool (cfg ``weapons`` restricts the weapon in hand).

Oracles
  RXD_KIL_COND     the game's own frag counter must move by one per named kill (params score.per_kill), judged only on kills inside ``cond``.
  RXD_AMM_NODEC    the agent fires a weapon (cfg ``weapons``) that draws on a pool, nothing else moves the pool in the step, and the pool does not fall.
"""
from __future__ import annotations

from ufa.bugs.gates import register_gate
from ufa.bugs.oracles import Firing, _score_path, register_oracle, tol
from ufa.bugs.params import Params
from ufa.bugs.stream import AGENT, Stream, dist, get_path, num, vec3

RISE_VZ = 100.0          # a jump in progress, see the module text
FAR_D = 300.0            # the long range of the first_far_sg context, see make_armed_set_2026-12-03.py for its source


def _rising(s: Stream, t: int) -> bool:
    for u in (t - 1, t):
        v = s.me(u).get("vel")
        if isinstance(v, (list, tuple)) and len(v) >= 3 and v[2] is not None and float(v[2]) >= RISE_VZ:
            return True
    return False


def _crouched(s: Stream, t: int) -> bool:
    return bool(s.me(t - 1).get("crouched")) or bool(s.me(t).get("crouched"))


def _kills(s: Stream, t: int):
    return [e for e in s.events(t, "kill", source=AGENT) if e.get("target") is not None]


def _victim_dist(s: Stream, t: int, ev) -> float | None:
    me = s.pos(t - 1)
    a = s.actor(t - 1, ev.get("target")) or s.actor(t, ev.get("target"))
    p = None if a is None else vec3(a.get("pos"))
    return None if me is None or p is None else dist(me, p)


PAIR_S = 2.0            # two game seconds, the pilot's E5 style window carried to kills (a timing link), fixed before batch 2 was evaluated


def _prev_kill_step(s: Stream, t: int):
    lid = s.life_id(t - 1)
    for u in range(t - 1, 0, -1):
        if s.life_id(u - 1) != lid:
            return None
        if _kills(s, u):
            return u
    return None


def _ctx_holds(s: Stream, t: int, cond: str, before: int, n: int, evs) -> bool:
    w = s.weapon_at_start(t)
    if cond.startswith("w_"):
        return str(w) == cond[2:]
    rise, crouch = _rising(s, t), _crouched(s, t)
    if cond == "rise_sg":
        return w in ("shotgun", "laser") and rise and not crouch
    if cond == "crouch_sg":
        return w == "shotgun" and crouch and not rise
    if cond == "second_sg":
        return w == "shotgun" and not crouch and not rise and before < 2 <= before + n
    if cond in ("crouch_sg_near", "crouch_sg_far"):
        if not (w == "shotgun" and crouch and not rise):
            return False
        ds = [_victim_dist(s, t, e) for e in evs]
        return any(d is not None and (d < FAR_D if cond.endswith("near") else d >= FAR_D) for d in ds)
    if cond in ("crouch_sg_hp_hi", "crouch_sg_hp_lo"):
        if not (w == "shotgun" and crouch and not rise):
            return False
        hp = num(s.me(t - 1).get("hp"))
        return hp is not None and (hp >= 100.0 if cond.endswith("hi") else hp < 100.0)
    if cond == "pair_sg":
        if not (w in ("shotgun", "laser") and not crouch and not rise):
            return False
        u = _prev_kill_step(s, t)
        return u is not None and s.time(t) - s.time(u) <= PAIR_S + 1e-9
    if cond == "first_far_sg":
        if not (w == "shotgun" and not crouch and not rise and before < 1 <= before + n):
            return False
        ds = [_victim_dist(s, t, e) for e in evs]
        return any(d is not None and d >= FAR_D for d in ds)
    raise ValueError(f"RXD kill context: unknown cond {cond!r}")


def _kill_steps(s: Stream, cond: str):
    """Yield (t, before, n, events) for every step with named agent kills, with the life count tracked."""
    life = None
    nkill = 0
    for t in range(1, len(s)):
        lid = s.life_id(t - 1)
        if lid != life:
            life, nkill = lid, 0
        evs = _kills(s, t)
        if not evs:
            continue
        before = nkill
        nkill += len(evs)
        yield t, before, len(evs), evs


def gate_kil_ctx(s: Stream, P: Params, cfg: dict) -> list[int]:
    cond = str(cfg["cond"])
    return [t for t, before, n, evs in _kill_steps(s, cond) if _ctx_holds(s, t, cond, before, n, evs)]


def _fired_pool_weapon(s: Stream, t: int, weapons, crouched=None) -> bool:
    if not s.events(t, "weapon_fired", source=AGENT):
        return False
    m0 = s.me(t - 1)
    if not (m0.get("ammo_reserve") is not None and m0.get("ammo_mag") is None and bool(m0.get("alive"))):
        return False
    if crouched is not None and _crouched(s, t) != bool(crouched):
        return False
    return weapons is None or str(m0.get("weapon")) in {str(w) for w in weapons}


def gate_fire_pool(s: Stream, P: Params, cfg: dict) -> list[int]:
    ws = cfg.get("weapons")
    cr = cfg.get("crouched")
    return [t for t in range(1, len(s)) if _fired_pool_weapon(s, t, ws, cr)]


register_gate("RXD_KIL_CTX", gate_kil_ctx, replace=True)
register_gate("RXD_FIRE_POOL", gate_fire_pool, replace=True)


def oracle_kil_cond(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    cond = str(cfg["cond"])
    path = _score_path(P, cfg)
    per = float(cfg.get("per_kill") if cfg.get("per_kill") is not None else P.need("score.per_kill"))
    lag = int(tol(P, cfg, "event_lag_steps", 0))
    out: list[Firing] = []
    for t, before, n, evs in _kill_steps(s, cond):
        if not _ctx_holds(s, t, cond, before, n, evs):
            continue
        c0 = num(get_path(s.obs(t - 1), path))
        if c0 is None:
            continue
        lo, hi = max(0, t - lag), min(len(s), t + lag + 1)
        if any(s.events(u, "death", target=AGENT) or any(e.get("target") == AGENT for e in s.events(u, "kill"))
               for u in range(lo, hi)):
            continue
        want = c0 + n * per
        seen = [num(get_path(s.obs(u), path)) for u in range(t, hi)]
        if any(c is not None for c in seen) and not any(c is not None and abs(c - want) <= 1e-9 for c in seen):
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="kill_credit",
                              detail={"cond": cond, "counter": path, "before": c0, "after": seen, "victims": n,
                                      "expected": want}))
    return out


def oracle_amm_nodec(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The pool of the weapon in hand (cfg ``weapons``) does not fall on a step on which the agent fired it. Skipped when anything else may move
    the pool: a pickup event, a weapon change, a respawn, a death, or a pool that rose (a pickup the hook did not name)."""
    ws = cfg.get("weapons")
    wset = None if ws is None else {str(w) for w in ws}
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not s.events(t, "weapon_fired", source=AGENT):
            continue
        m0, m1 = s.me(t - 1), s.me(t)
        if not (m0.get("alive") and m1.get("alive")) or m0.get("weapon") != m1.get("weapon"):
            continue
        if wset is not None and str(m0.get("weapon")) not in wset:
            continue
        r0, r1 = m0.get("ammo_reserve"), m1.get("ammo_reserve")
        if r0 is None or r1 is None or m0.get("ammo_mag") is not None:
            continue
        if s.events(t, "pickup") or s.events(t, "respawn") or s.events(t, "death", target=AGENT):
            continue
        a0, a1 = s.extra(t - 1, "ammo"), s.extra(t, "ammo")
        if isinstance(a0, list) and isinstance(a1, list) and any(float(y) > float(x) for x, y in zip(a0, a1)):
            continue
        if r0 > 0 and r1 >= r0:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="pool_did_not_fall",
                              detail={"weapon": m0.get("weapon"), "reserve_before": r0, "reserve_after": r1}))
    return out


register_oracle("RXD_KIL_COND", oracle_kil_cond, replace=True)
register_oracle("RXD_AMM_NODEC", oracle_amm_nodec, replace=True)


def _key_near(s: Stream, t: int) -> bool:
    for u in (t - 2, t - 1, t):
        if u >= 0 and (s.action(u).get("next_weapon") or s.action(u).get("reload")):
            return True
    return False


def oracle_amm_nodec2(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """RXD_AMM_NODEC judged only where a shot is certain: the fire key is held on the step, no next_weapon or reload key was pressed on this step
    or the two before it, and (cfg ``crouched``) the crouch flag matches. Everything else is as RXD_AMM_NODEC."""
    cr = cfg.get("crouched")
    out = []
    for f in oracle_amm_nodec(s, P, cfg):
        t = f.step
        if not s.action(t).get("fire") or _key_near(s, t):
            continue
        if cr is not None and _crouched(s, t) != bool(cr):
            continue
        out.append(f)
    return out


register_oracle("RXD_AMM_NODEC2", oracle_amm_nodec2, replace=True)
