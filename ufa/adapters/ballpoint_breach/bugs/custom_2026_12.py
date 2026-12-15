"""Gates and oracles of the 2026-12 bug phase for BALLPOINT BREACH (worker brief 2026-12-03).

Written from the game's own source and the DEV streams (groups 471710 to 471712) BEFORE the
step 3 confirmation streams were evaluated. Every gate and oracle reads only keys that the CORE
streams carry (events, self.*, actors, extra.score, extra.combo, extra.wave, extra.wave_state,
extra.grounded, the recorded action). Nothing here reads the armed list. All tolerances are
named constants below, fixed before any evaluation:

  FLOAT_TOL         1e-9    float subtraction of health (damage_taken reports before minus after)
  HEAD_BAND         2.0..2.4 s   the game's headshot memory is 2.2 s of virtual time and one
                    control step is 0.1333 s, so a kill whose last hit is 2.0 to 2.4 s old is
                    not judged
  INTERMISSION_MARGIN 0.6 s  over the shipped 4.25 s (WaveDirector.ts line 224), for the step
                    granularity and the hit stop
  FIRE_MAX_PER_STEP 2       rifle interval 0.095 s, a control step is 0.1333 s
  JUMP_RISE         1.0     vertical velocity may not rise while airborne (gravity only lowers it)

A judged step is a step at which the predicate of the cause holds. The gate of a cause passes at
its judged steps and its oracle fires at the judged steps whose rule check fails, so the symptom
is impossible outside the gate. Predicates are named in the cause's gate and oracle cfg
(``pred``), and the wave window in ``wmin`` and ``wmax`` (the game's ``extra.wave`` at the step).
"""
from __future__ import annotations

from typing import Any, Callable

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, get_path, num

FLOAT_TOL = 1e-9
HEAD_BAND = (2.0, 2.4)
HEAD_MEMORY = 2.2
INTERMISSION_S = 4.25
INTERMISSION_MARGIN = 0.6
FIRE_MAX_PER_STEP = 2
JUMP_RISE = 1.0
BASE = {"grunt": 100, "rusher": 125, "heavy": 250, "marksman": 175}     # Game.ts scoreForEnemy
MAG = {"rifle": 30, "shotgun": 6, "revolver": 6, "sniper": 5}            # weaponDefinitions.ts
DAMAGE_TAKEN_FACTOR = 0.72                                                # Game.ts handlePlayerDamage


def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def _wave(s: Stream, t: int) -> int | None:
    w = num(s.extra(t, "wave"))
    return None if w is None else int(w)


def _in_waves(s: Stream, t: int, cfg: dict) -> bool:
    w = _wave(s, t)
    if w is None:
        return False
    return int(cfg.get("wmin", 1)) <= w <= int(cfg.get("wmax", 99))


def _air(s: Stream, t: int) -> bool:
    """Airborne at both ends of step t (extra.grounded false at t-1 and at t)."""
    return t >= 1 and s.extra(t - 1, "grounded") is False and s.extra(t, "grounded") is False


def _quiet(s: Stream, t: int) -> bool:
    """No round start, death or round end at step t (the score and the health restart there)."""
    return t >= 1 and s.alive(t - 1) and s.alive(t) and not s.events(t, ("round_start", "death", "round_end"))


# ====================================================================== kill score family

def _kill_info(s: Stream, t: int) -> dict | None:
    """The one kill of step t, when it is the only kill, the agent's, and judgeable."""
    if not _quiet(s, t):
        return None
    kills = s.events(t, "kill")
    if len(kills) != 1 or kills[0].get("source") != AGENT:
        return None
    k = kills[0]
    det = k.get("detail") or {}
    kind, cause = det.get("enemy_kind"), det.get("cause")
    if kind not in BASE or cause in ("fall", "environment"):
        return None
    a, b = num(s.extra(t - 1, "score")), num(s.extra(t, "score"))
    c1 = num(s.extra(t, "combo"))
    if a is None or b is None or c1 is None:
        return None
    # the headshot memory: the latest hit on this target, in the step or before it
    tid = k.get("target")
    head, dt = None, None
    kill_idx = s.events(t).index(k)
    for u in range(t, max(0, t - 40), -1):
        evs = s.events(u) if u != t else s.events(t)[:kill_idx]
        hits = [e for e in evs if e.get("type") == "hit" and e.get("target") == tid]
        if hits:
            head = bool((hits[-1].get("detail") or {}).get("headshot"))
            dt = s.time(t) - s.time(u)
            break
    if head is None:
        head, dt = False, 0.0
    if HEAD_BAND[0] < dt < HEAD_BAND[1]:
        return None
    head = bool(head) and dt <= HEAD_MEMORY
    return {"kind": kind, "cause": cause, "head": head, "c1": int(c1), "delta": b - a,
            "air": _air(s, t),
            "ground": _ground(s, t),
            "w": s.me(t).get("weapon") if s.me(t - 1).get("weapon") == s.me(t).get("weapon") else None}


def _expected_points(i: dict) -> float:
    pts = BASE[i["kind"]] + (i["c1"] - 1) * 10
    if i["head"]:
        pts += 75
    if i["cause"] == "reflected":
        pts += 125
    return pts


KILL_PREDS: dict[str, Callable[[dict], bool]] = {
    "k02": lambda i: (not i["head"]) and i["cause"] != "reflected" and i["kind"] in ("grunt", "rusher") and i["c1"] >= 4,
    "k03": lambda i: (not i["head"]) and i["cause"] != "reflected" and i["kind"] == "heavy",
    "k04": lambda i: (not i["head"]) and i["cause"] != "reflected" and i["kind"] == "marksman",
    "k05": lambda i: i["head"] and i["cause"] == "shotgun",
    "k06": lambda i: i["head"] and i["cause"] == "sniper",
    "air_plain": lambda i: i["air"] and (not i["head"]) and i["cause"] != "reflected",
    "air_head": lambda i: i["air"] and i["head"] and i["cause"] != "reflected",
    "air_nonrifle": lambda i: i["air"] and (not i["head"]) and i["cause"] != "reflected" and i["w"] not in (None, "rifle"),
    # batch 2 (added after the step 3 numbers of block 1, confirmed on fresh groups 471760 to 471765)
    "c6_plain": lambda i: (not i["head"]) and i["cause"] != "reflected" and i["c1"] >= 6,
    "c5_head": lambda i: i["head"] and i["cause"] != "reflected" and i["c1"] >= 5,
    "heavy_shotgun": lambda i: i["kind"] == "heavy" and i["cause"] == "shotgun",
    "heavy_head": lambda i: i["kind"] == "heavy" and i["head"] and i["cause"] != "reflected",
    "marksman_head": lambda i: i["kind"] == "marksman" and i["head"] and i["cause"] != "reflected",
    "sniper_plain": lambda i: i["cause"] == "sniper" and not i["head"],
    "revolver_plain": lambda i: i["w"] == "revolver" and i["cause"] == "bullet" and not i["head"],
    "shotgun_plain": lambda i: i["cause"] == "shotgun" and not i["head"],
    "air_any": lambda i: i["air"] and i["cause"] != "reflected",
    # batch 4 (added 2026-12-03 evening after the confirm3 numbers; designed from DEV streams only, confirmed on block 4)
    "rf_head_grunt": lambda i: i["head"] and i["kind"] == "grunt" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"] and i["c1"] <= 4,
    "rf_head_rusher": lambda i: i["head"] and i["kind"] == "rusher" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"] and i["c1"] <= 4,
    "rf_plain_grunt": lambda i: (not i["head"]) and i["kind"] == "grunt" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"] and i["c1"] <= 3,
    "rf_plain_rusher": lambda i: (not i["head"]) and i["kind"] == "rusher" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"] and i["c1"] <= 3,
    # batch 6 (added 2026-12-04 from DEV streams and game source only, confirmed on block 6 501730..501735)
    "sg_plain_grunt_c3": lambda i: i["ground"] and (not i["head"]) and i["kind"] == "grunt" and i["cause"] == "shotgun" and i["c1"] <= 3,
    "sg_plain_rusher_c3": lambda i: i["ground"] and (not i["head"]) and i["kind"] == "rusher" and i["cause"] == "shotgun" and i["c1"] <= 3,
    "sg_head_gr_c4": lambda i: i["ground"] and i["head"] and i["kind"] in ("grunt", "rusher") and i["cause"] == "shotgun" and i["c1"] <= 4,
    "rf_head_grunt_c12": lambda i: i["head"] and i["kind"] == "grunt" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"] and i["c1"] <= 2,
    "rf_head_grunt_c34": lambda i: i["head"] and i["kind"] == "grunt" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"] and 3 <= i["c1"] <= 4,
    "rf_plain_grunt_c1": lambda i: (not i["head"]) and i["kind"] == "grunt" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"] and i["c1"] == 1,
    "rf_plain_grunt_c23": lambda i: (not i["head"]) and i["kind"] == "grunt" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"] and 2 <= i["c1"] <= 3,
    "air_plain_gr_c3": lambda i: i["air"] and (not i["head"]) and i["cause"] != "reflected" and i["kind"] in ("grunt", "rusher") and i["c1"] <= 3,
    "rf_plain_heavy": lambda i: (not i["head"]) and i["kind"] == "heavy" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"],
    "rf_head_marksman_c4": lambda i: i["head"] and i["kind"] == "marksman" and i["cause"] == "bullet" and i["w"] == "rifle" and i["ground"] and i["c1"] <= 4,
}


def _judged_kills(s: Stream, cfg: dict) -> list[tuple[int, dict]]:
    pred = KILL_PREDS[cfg["pred"]]
    out = []
    for t in range(1, len(s)):
        if not _in_waves(s, t, cfg):
            continue
        i = _kill_info(s, t)
        if i is not None and pred(i):
            out.append((t, i))
    return out


def gate_killpred(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t, _ in _judged_kills(s, cfg)]


def oracle_killpred(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    out = []
    for t, i in _judged_kills(s, cfg):
        exp = _expected_points(i)
        if i["delta"] != exp:
            out.append(_f(s, t, "kill_points", expected=exp, got=i["delta"], kind=i["kind"], combo=i["c1"]))
    return out


# ====================================================================== damage to enemies

def _hit_groups(s: Stream, t: int) -> dict:
    per: dict[Any, list] = {}
    for e in s.events(t, "hit"):
        per.setdefault(e.get("target"), []).append(e)
    return per


def _ground(s: Stream, t: int) -> bool:
    """Grounded at both ends of step t (a subset of the patch test, grounded at the hit)."""
    return t >= 1 and s.extra(t - 1, "grounded") is True and s.extra(t, "grounded") is True


def _hz(s: Stream, t: int, es: list, kind: str, zone: str) -> bool:
    """Every hit of the group is a bullet hit in ``zone`` on an enemy of ``kind`` (the actor type)."""
    for e in es:
        d = e.get("detail") or {}
        a = s.actor(t - 1, e.get("target"))
        if d.get("zone") != zone or d.get("type") != "bullet" or a is None or a.get("type") != kind:
            return False
    return True


HIT_PREDS: dict[str, Callable[[Stream, int, list], bool]] = {
    "limb_bullet": lambda s, t, es: all((e.get("detail") or {}).get("zone") == "limb"
                                        and (e.get("detail") or {}).get("type") == "bullet" for e in es),
    "air_bullet": lambda s, t, es: _air(s, t) and all((e.get("detail") or {}).get("type") == "bullet" for e in es),
    # batch 3 (added 2026-12-03 evening, AFTER the block 1 and block 2 numbers, designed from DEV streams only,
    # evaluated once on the fresh block confirm3). Disjoint from limb_bullet (zone) and from air_bullet (type or ground).
    "air_shotgun": lambda s, t, es: _air(s, t) and all((e.get("detail") or {}).get("type") == "shotgun" for e in es),
    "heavy_head_bullet": lambda s, t, es: _ground(s, t) and _hz(s, t, es, "heavy", "head"),
    "heavy_torso_bullet": lambda s, t, es: _ground(s, t) and _hz(s, t, es, "heavy", "torso"),
    "marksman_head_bullet": lambda s, t, es: _ground(s, t) and _hz(s, t, es, "marksman", "head"),
    "marksman_torso_bullet": lambda s, t, es: _ground(s, t) and _hz(s, t, es, "marksman", "torso"),
    # batch 5 (added 2026-12-03 evening after the confirm4 numbers, designed from DEV only, confirmed on block 5)
    "rusher_torso_bullet": lambda s, t, es: _ground(s, t) and _hz(s, t, es, "rusher", "torso"),
    "rusher_head_bullet": lambda s, t, es: _ground(s, t) and _hz(s, t, es, "rusher", "head"),
    "grunt_torso_bullet": lambda s, t, es: _ground(s, t) and _hz(s, t, es, "grunt", "torso"),
    "grunt_head_bullet": lambda s, t, es: _ground(s, t) and _hz(s, t, es, "grunt", "head"),
}


def _judged_hits(s: Stream, cfg: dict) -> list[tuple[int, Any, list]]:
    pred = HIT_PREDS[cfg["pred"]]
    out = []
    for t in range(1, len(s)):
        if not _in_waves(s, t, cfg) or not _quiet(s, t):
            continue
        for tid, es in _hit_groups(s, t).items():
            if any(e.get("source") != AGENT or num(e.get("amount")) is None for e in es):
                continue
            a0, a1 = s.actor(t - 1, tid), s.actor(t, tid)
            if a0 is None or a1 is None or not a0.get("alive") or not a1.get("alive"):
                continue                       # a kill ends the enemy's health history: not judged
            if num(a0.get("hp")) is None or num(a1.get("hp")) is None:
                continue
            if pred(s, t, es):
                out.append((t, tid, es))
    return out


def gate_hitpred(s: Stream, P: Params, cfg: dict) -> list[int]:
    return sorted({t for t, _, _ in _judged_hits(s, cfg)})


def oracle_hitpred(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The enemy's health after the step must be its health before minus the applied amounts
    the hit events report (DoodleEnemy.applyDamage: health = max(0, health - x))."""
    out = []
    for t, tid, es in _judged_hits(s, cfg):
        h = float(num(s.actor(t - 1, tid)["hp"]))
        for e in es:
            h = max(0.0, h - float(e["amount"]))
        h1 = float(num(s.actor(t, tid)["hp"]))
        if h1 != h:
            out.append(_f(s, t, "hp_vs_rule", target=tid, hp_after=h1, expected=h, hits=len(es)))
    return out


# ====================================================================== ammunition and fire

def _shots(s: Stream, t: int, weapon: str | None = None) -> int:
    return sum(1 for e in s.events(t, "weapon_fired", source=AGENT) if weapon is None or e.get("detail") == weapon)


def _same_weapon(s: Stream, t: int) -> str | None:
    a, b = s.me(t - 1).get("weapon"), s.me(t).get("weapon")
    return a if a == b else None


def _mag(s: Stream, t: int) -> int | None:
    v = s.me(t).get("ammo_mag")
    return v if isinstance(v, int) else None


def _res(s: Stream, t: int) -> int | None:
    v = s.me(t).get("ammo_reserve")
    return v if isinstance(v, int) else None


def _ammo_steps(s: Stream, cfg: dict) -> list[int]:
    """Judged steps of an ammunition predicate."""
    pred, out = cfg["pred"], []
    for t in range(1, len(s)):
        if not _in_waves(s, t, cfg) or not _quiet(s, t):
            continue
        w = _same_weapon(s, t)
        m0, m1, r0, r1 = _mag(s, t - 1), _mag(s, t), _res(s, t - 1), _res(s, t)
        if w is None or None in (m0, m1, r0, r1) or s.events(t, "pickup"):
            continue
        n = _shots(s, t)
        if pred == "sniper_full":
            ok = w == "sniper" and n == 1 and m0 == MAG["sniper"]
        elif pred == "revolver_reload":
            ok = w == "revolver" and n == 0 and m0 <= MAG["revolver"] - 2 and r0 > 0 and (m1 > m0 or r1 < r0)
        elif pred == "rifle_partial":
            ok = w == "rifle" and n == 0 and 0 < m0 < MAG["rifle"] and r0 > 0 and (m1 > m0 or r1 < r0)
        elif pred == "shotgun_partial":
            ok = w == "shotgun" and n == 0 and 0 < m0 < MAG["shotgun"] and r0 > 0 and (m1 > m0 or r1 < r0)
        elif pred == "shotgun_empty":
            ok = w == "shotgun" and n == 0 and m0 == 0 and r0 > MAG["shotgun"] and (m1 > m0 or r1 < r0)
        elif pred == "air_fire":
            ok = n >= 1 and _air(s, t) and r1 == r0 and m0 - n >= 0
        else:
            raise KeyError(pred)
        if ok:
            out.append(t)
    return out


def gate_ammpred(s: Stream, P: Params, cfg: dict) -> list[int]:
    return _ammo_steps(s, cfg)


def oracle_ammpred(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    out = []
    for t in _ammo_steps(s, cfg):
        m0, m1, r0, r1 = _mag(s, t - 1), _mag(s, t), _res(s, t - 1), _res(s, t)
        pred = cfg["pred"]
        if pred == "sniper_full":
            bad = m1 >= m0
        elif pred in ("revolver_reload", "rifle_partial", "shotgun_partial", "shotgun_empty"):
            bad = (r0 - r1) != (m1 - m0)               # the reserve must fall by what the magazine gains
        else:                                          # air_fire: the shots must take their rounds
            bad = m1 > m0 - _shots(s, t)
        if bad:
            out.append(_f(s, t, "ammo_rule", pred=pred, mag=(m0, m1), reserve=(r0, r1), shots=_shots(s, t)))
    return out


def _fire_steps(s: Stream, cfg: dict) -> list[int]:
    return [t for t in range(1, len(s))
            if _in_waves(s, t, cfg) and _quiet(s, t) and _same_weapon(s, t) == "rifle"
            and _shots(s, t, "rifle") >= 1 and _mag(s, t - 1) is not None and 1 <= _mag(s, t - 1) <= 5]


def gate_fire_low(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent fires the rifle with five rounds or fewer in the magazine."""
    return _fire_steps(s, cfg)


def oracle_fire_rate(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """More rifle shots in one control step than the 0.095 s refire interval allows."""
    return [_f(s, t, "rifle_rate", shots=_shots(s, t, "rifle"))
            for t in _fire_steps(s, cfg) if _shots(s, t, "rifle") > FIRE_MAX_PER_STEP]


# ====================================================================== jump

def _jump_steps(s: Stream, cfg: dict) -> list[int]:
    out = []
    for t in range(1, len(s)):
        if not _in_waves(s, t, cfg) or not _quiet(s, t):
            continue
        if not (s.action(t) or {}).get("jump"):
            continue
        v0 = s.me(t - 1).get("vel")
        if _air(s, t) and isinstance(v0, list) and len(v0) == 3 and float(v0[2]) < 2.0:
            out.append(t)
    return out


def gate_jump_air(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent presses jump while already airborne and not rising fast."""
    return _jump_steps(s, cfg)


def oracle_jump_rise(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The vertical velocity rises across a step during which the agent was airborne, with no
    grapple press in the six steps before (the grapple pulls the body up) and above the fall
    teleport depth. Gravity only lowers it."""
    out = []
    for t in _jump_steps(s, cfg):
        if any((s.action(u) or {}).get("use") for u in range(max(1, t - 6), t + 1)):
            continue
        p = s.me(t - 1).get("pos")
        if not isinstance(p, list) or float(p[2]) < -11.0:
            continue
        v0, v1 = float(s.me(t - 1)["vel"][2]), float(s.me(t)["vel"][2])
        if v1 - v0 > JUMP_RISE:
            out.append(_f(s, t, "air_rise", vz_before=v0, vz_after=v1))
    return out


# ====================================================================== damage to the agent

def _dam_events(s: Stream, cfg: dict) -> list[tuple[int, dict]]:
    """damage_taken events of the judged kinds. The katana blocks and the death step are not judged."""
    kinds, out = set(cfg["kinds"]), []
    for t in range(1, len(s)):
        if not _in_waves(s, t, cfg) or not _quiet(s, t):
            continue
        if s.me(t - 1).get("weapon") == "katana" or s.me(t).get("weapon") == "katana":
            continue
        if cfg.get("air") and not _air(s, t):
            continue
        hp1 = num(s.me(t).get("hp"))
        if hp1 is None or hp1 <= 0:
            continue
        for e in s.events(t, "damage_taken"):
            d = e.get("detail") or {}
            if d.get("kind") in kinds and num(d.get("raw")) is not None and num(e.get("amount")) is not None:
                out.append((t, e))
    return out


def gate_dampred(s: Stream, P: Params, cfg: dict) -> list[int]:
    return sorted({t for t, _ in _dam_events(s, cfg)})


def oracle_dampred(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The health lost to an enemy attack is 0.72 of its raw amount (Game.ts handlePlayerDamage)."""
    out = []
    for t, e in _dam_events(s, cfg):
        exp = float(e["detail"]["raw"]) * DAMAGE_TAKEN_FACTOR
        if abs(float(e["amount"]) - exp) > FLOAT_TOL:
            out.append(_f(s, t, "damage_taken_rule", kind=e["detail"].get("kind"), lost=e["amount"], expected=exp))
    return out


# ====================================================================== waves

def gate_wave_atleast(s: Stream, P: Params, cfg: dict) -> list[int]:
    """A wave of number n or higher starts (the game's wave start event)."""
    n = int(cfg.get("n", 2))
    return [t for t in range(len(s))
            if any((num(get_path(e, "detail.wave")) or 0) >= n for e in s.events(t, "level_change"))]


def _clears(s: Stream, cfg: dict) -> list[tuple[int, int]]:
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "objective"):
            w = num(get_path(e, "detail.wave_clear"))
            if w is not None and int(cfg.get("wmin", 1)) <= int(w) <= int(cfg.get("wmax", 99)):
                out.append((t, int(w)))
    return out


def gate_clear_healthy(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent clears a wave with 85 or more health the step before (so the clear heal of 16
    would pass the maximum of 100 if it were not capped)."""
    return [t for t, _ in _clears(s, cfg) if (num(s.me(t - 1).get("hp")) or 0) >= 85]


def oracle_clear_overheal(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    out = []
    for t in gate_clear_healthy(s, P, cfg):
        h, m = num(s.me(t).get("hp")), num(s.me(t).get("hp_max"))
        if h is not None and m is not None and h > m:
            out.append(_f(s, t, "clear_overheal", hp=h, hp_max=m))
    return out


def gate_clear_wave(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t, _ in _clears(s, cfg)]


def oracle_intermission(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The intermission after a wave clear lasts longer than the shipped 4.25 s plus the margin."""
    out, start, fired = [], None, False
    for t in range(len(s)):
        if s.extra(t, "wave_state") == "intermission":
            if start is None:
                start, fired = t, False
            if not fired and s.time(t) - s.time(start) > INTERMISSION_S + INTERMISSION_MARGIN:
                out.append(_f(s, t, "intermission_long", since=s.time(start)))
                fired = True                         # once per intermission
        else:
            start = None
    return out


def _wave_window_ids(s: Stream, w: int, kind: str) -> tuple[int | None, set]:
    """Ids of enemies of ``kind`` seen from the start of wave ``w`` to its clear. Returns the clear step."""
    start = None
    ids: set = set()
    for t in range(len(s)):
        if any((num(get_path(e, "detail.wave")) or 0) == w for e in s.events(t, "level_change")):
            start, ids = t, set()
        if start is not None:
            for a in s.obs(t).get("actors") or []:
                if isinstance(a, dict) and a.get("kind") == "enemy_ai" and a.get("type") == kind:
                    ids.add(a.get("id"))
            if any(num(get_path(e, "detail.wave_clear")) == w for e in s.events(t, "objective")):
                return t, ids
    return None, ids


def gate_wave2_clear(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent clears wave 2 in a life that started its spawns."""
    t, _ = _wave_window_ids(s, 2, "marksman")
    return [] if t is None else [t]


def oracle_wave2_marksman(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Wave 2 holds one marksman (waves/WaveDirector.ts DEFAULT_WAVES). None seen by its clear is the symptom."""
    t, ids = _wave_window_ids(s, 2, "marksman")
    return [] if t is None or len(ids) >= 1 else [_f(s, t, "wave2_no_marksman", seen=len(ids))]


def _wave_start_score_steps(s: Stream, cfg: dict) -> list[int]:
    w = int(cfg["wave"])
    out = []
    for t in range(1, len(s)):
        if not _quiet(s, t) or s.events(t, "kill"):
            continue
        if not any((num(get_path(e, "detail.wave")) or 0) == w for e in s.events(t, "level_change")):
            continue
        a, b = num(s.extra(t - 1, "score")), num(s.extra(t, "score"))
        if a is not None and b is not None and a > 0:
            out.append(t)
    return out


def gate_wave_start_score(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Wave n starts (level_change announcement) on a quiet non-kill step with positive score."""
    return _wave_start_score_steps(s, cfg)


def oracle_wave_start_score(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Starting a wave must not reduce the agent's score."""
    out = []
    for t in _wave_start_score_steps(s, cfg):
        a, b = float(num(s.extra(t - 1, "score"))), float(num(s.extra(t, "score")))
        if b < a:
            out.append(_f(s, t, "wave_start_score_drop", wave=int(cfg["wave"]), before=a, after=b))
    return out


def _after_sg_empty_steps(s: Stream) -> set[int]:
    """Steps t at which an empty shotgun reload (shotgun_empty) completed earlier in the same life."""
    sg_steps = set(_ammo_steps(s, {"pred": "shotgun_empty"}))
    out: set[int] = set()
    armed_life = False
    for t in range(len(s)):
        if not s.alive(t) or s.events(t, ("round_start", "death", "round_end")):
            armed_life = False
        if armed_life:
            out.add(t)
        if t in sg_steps and s.alive(t):
            armed_life = True
    return out


def oracle_killpred_after_sg(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Kill score oracle scoped to steps after an empty shotgun reload in the same life."""
    after = _after_sg_empty_steps(s)
    if not after:
        return []
    out = []
    for t, i in _judged_kills(s, cfg):
        if t not in after:
            continue
        exp = _expected_points(i)
        if i["delta"] != exp:
            out.append(_f(s, t, "kill_points", expected=exp, got=i["delta"], kind=i["kind"], combo=i["c1"]))
    return out


for _n, _fn in (("BB_KILLPRED", gate_killpred), ("BB_HITPRED", gate_hitpred), ("BB_AMMPRED", gate_ammpred),
                ("BB_FIRE_LOW", gate_fire_low), ("BB_JUMP_AIR", gate_jump_air), ("BB_DAMPRED", gate_dampred),
                ("BB_WAVE_ATLEAST", gate_wave_atleast), ("BB_CLEAR_HEALTHY", gate_clear_healthy),
                ("BB_CLEAR_WAVE", gate_clear_wave), ("BB_WAVE2_CLEAR", gate_wave2_clear),
                ("BB_WAVE_START_SCORE", gate_wave_start_score)):
    register_gate(_n, _fn, replace=True)
for _n, _fn in (("BB_KILLPRED_O", oracle_killpred), ("BB_HITPRED_O", oracle_hitpred), ("BB_AMMPRED_O", oracle_ammpred),
                ("BB_FIRE_RATE", oracle_fire_rate), ("BB_JUMP_RISE", oracle_jump_rise), ("BB_DAMPRED_O", oracle_dampred),
                ("BB_CLEAR_OVERHEAL", oracle_clear_overheal), ("BB_INTERMISSION", oracle_intermission),
                ("BB_WAVE2_MARKSMAN", oracle_wave2_marksman), ("BB_WAVE_START_SCORE_O", oracle_wave_start_score),
                ("BB_KILLPRED_AFTER_SG_O", oracle_killpred_after_sg)):
    register_oracle(_n, _fn, replace=True)

GATES_ = {"BB_KILLPRED": gate_killpred, "BB_HITPRED": gate_hitpred, "BB_AMMPRED": gate_ammpred, "BB_FIRE_LOW": gate_fire_low,
          "BB_JUMP_AIR": gate_jump_air, "BB_DAMPRED": gate_dampred, "BB_WAVE_ATLEAST": gate_wave_atleast,
          "BB_CLEAR_HEALTHY": gate_clear_healthy, "BB_CLEAR_WAVE": gate_clear_wave, "BB_WAVE2_CLEAR": gate_wave2_clear,
          "BB_WAVE_START_SCORE": gate_wave_start_score}
ORACLES_ = {"BB_KILLPRED_O": oracle_killpred, "BB_HITPRED_O": oracle_hitpred, "BB_AMMPRED_O": oracle_ammpred,
            "BB_FIRE_RATE": oracle_fire_rate, "BB_JUMP_RISE": oracle_jump_rise, "BB_DAMPRED_O": oracle_dampred,
            "BB_CLEAR_OVERHEAL": oracle_clear_overheal, "BB_INTERMISSION": oracle_intermission,
            "BB_WAVE2_MARKSMAN": oracle_wave2_marksman, "BB_WAVE_START_SCORE_O": oracle_wave_start_score,
            "BB_KILLPRED_AFTER_SG_O": oracle_killpred_after_sg}
