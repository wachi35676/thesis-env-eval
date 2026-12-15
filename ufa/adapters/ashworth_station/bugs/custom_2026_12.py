"""Gates and oracles of the Ashworth Station bug set of 2026-12-03 (see bugs-work/DESIGN-2026-12-03.md).

Everything reads the canonical stream only. A page reload (an in-game restart inside one CORE episode) is a segment break: the hook frame counter
``obs.tick`` restarts, so a step where tick did not increase starts a new segment, counters reset and no oracle compares across it.
Numbers come from params_2026-12-03.json (each with its source line). Tolerances are fixed before any armed run.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream, num, vec3

REACH = {"walker": 1.95, "runner": 1.85, "crawler": 1.60, "brute": 2.35, "conductor": 2.7}   # spawnZombie cfg, index.html
PTS = {"walker": 100, "runner": 150, "crawler": 180, "brute": 400, "conductor": 1500}
WEAPON = {"pistol": (15, 1.35), "smg": (32, 1.85), "shotgun": (6, 2.6)}                            # (mag, reload_s), WDEF
STEP_S = 8.0 / 60.0


def js_round(x: float) -> int:
    return int(math.floor(x + 0.5))


def brk(s: Stream, t: int) -> bool:
    """True when step t starts a new page load (frame counter did not increase)."""
    a, b = s.tick(t - 1), s.tick(t)
    return a is None or b is None or b <= a


def _ag(s: Stream, t: int, typ: str) -> list[dict]:
    return [e for e in s.events(t, typ) if e.get("source") == AGENT]


def _det(e: Mapping) -> Mapping:
    d = e.get("detail")
    return d if isinstance(d, Mapping) else {}


def _hdist(s: Stream, t: int, target: Any) -> tuple[float | None, str | None]:
    a = s.actor(t - 1, target)
    me = s.pos(t - 1)
    if a is None or me is None or vec3(a.get("pos")) is None:
        return None, None
    p = vec3(a["pos"])
    return math.hypot(p[0] - me[0], p[1] - me[1]), a.get("type")


# ------------------------------------------------------------------ gates

def _ctx_ok(s: Stream, t: int, e: Mapping, c: Mapping) -> bool:
    w = c.get("weapons")
    if w and not (s.me(t - 1).get("weapon") in w and s.me(t).get("weapon") in w):
        return False
    if c.get("wstate") and not ((s.extra(t - 1, "wave") or {}).get("state") in c["wstate"] and (s.extra(t, "wave") or {}).get("state") in c["wstate"]):
        return False
    if c.get("airborne") and not (s.extra(t - 1, "on_ground") is False and s.extra(t, "on_ground") is False):
        return False
    if c.get("hp_le") is not None:
        h = num(s.me(t - 1).get("hp"))
        if h is None or h > float(c["hp_le"]):
            return False
    d = _det(e)
    if c.get("enemy") and d.get("enemy") not in c["enemy"]:
        return False
    if c.get("kind") and d.get("kind") not in c["kind"]:
        return False
    if c.get("hold") is not None:
        dist, typ = _hdist(s, t, e.get("target"))
        typ = typ or d.get("enemy")
        if dist is None or typ not in REACH or dist > float(c["hold"]) * REACH[typ]:
            return False
    return True


def gate_evt(s: Stream, P, cfg: dict) -> list[int]:
    """Agent events of type ``ev`` that pass the context filters; passes from the min_count th such event of the page load."""
    ev, k = cfg.get("ev", "hit"), int(cfg.get("min_count", 1))
    n, out = 0, []
    for t in range(1, len(s)):
        if brk(s, t):
            n = 0
            continue
        for e in _ag(s, t, ev):
            if _ctx_ok(s, t, e, cfg):
                n += 1
                if n >= k:
                    out.append(t)
    return out


def gate_clears(s: Stream, P, cfg: dict) -> list[int]:
    """Passes at the k th wave clear (agent objective wave_cleared) of the page load, and at later clears."""
    k, n, out = int(cfg.get("min_count", 1)), 0, []
    for t in range(1, len(s)):
        if brk(s, t):
            n = 0
            continue
        for e in _ag(s, t, "objective"):
            if _det(e).get("kind") == "wave_cleared":
                n += 1
                if n >= k:
                    out.append(t)
    return out


def gate_reload_start(s: Stream, P, cfg: dict) -> list[int]:
    out = []
    for t in range(1, len(s)):
        if brk(s, t):
            continue
        if s.extra(t, "reload_active") and not s.extra(t - 1, "reload_active") and s.me(t).get("alive"):
            out.append(t)
    return out


# ------------------------------------------------------------------ oracles

def _f(s: Stream, t: int, check: str, body: Any = AGENT, **d: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=d)


def _live_steps(s: Stream):
    for t in range(1, len(s)):
        if not brk(s, t):
            yield t


def o_nodmg(s, P, cfg):
    """A hit that deals damage leaves a surviving zombie's health exactly unchanged."""
    out = []
    for t in _live_steps(s):
        for e in _ag(s, t, "damage_dealt"):
            raw = num(_det(e).get("raw"))
            a0, a1 = s.actor(t - 1, e.get("target")), s.actor(t, e.get("target"))
            if raw and raw > 0 and a0 and a1 and a0.get("alive") and a1.get("alive") and a0.get("hp") == a1.get("hp"):
                out.append(_f(s, t, "no_damage", target=e.get("target"), raw=raw))
    return out


def _kills_delta(s, t):
    k0 = num((s.extra(t - 1, "score") or {}).get("kills"))
    k1 = num((s.extra(t, "score") or {}).get("kills"))
    return None if k0 is None or k1 is None else k1 - k0


def o_killcount(s, P, cfg):
    """Kill counter moves by other than the number of kills. cfg sign +1 (too many) or -1 (too few); scope enemy list (kills of that type present)."""
    sign, scope = int(cfg.get("sign", 1)), cfg.get("enemy")
    out = []
    for t in _live_steps(s):
        ks = _ag(s, t, "kill")
        d = _kills_delta(s, t)
        if d is None or (not ks and d == 0):
            continue
        m = d - len(ks)
        if scope and not any(_det(e).get("enemy") in scope for e in ks):
            continue
        if (sign > 0 and m > 0) or (sign < 0 and m < 0):
            out.append(_f(s, t, "kill_count", delta=d, kills=len(ks)))
    return out


def o_noshot(s, P, cfg):
    """Pistol hit with no weapon_fired event in the same step (the round was not spent)."""
    out = []
    for t in _live_steps(s):
        if s.me(t - 1).get("weapon") != "pistol" or s.me(t).get("weapon") != "pistol":
            continue
        if len(_ag(s, t, "hit")) > len(_ag(s, t, "weapon_fired")):
            out.append(_f(s, t, "hit_without_shot"))
    return out


def o_score(s, P, cfg):
    """Score change differs from the points of the step's kills. sign +1 or -1; scope enemy list (a kill of that type present)."""
    sign, scope = int(cfg.get("sign", 1)), cfg.get("enemy")
    out = []
    for t in _live_steps(s):
        ks = _ag(s, t, "kill")
        c0, c1 = num((s.extra(t - 1, "score") or {}).get("self")), num((s.extra(t, "score") or {}).get("self"))
        if not ks or c0 is None or c1 is None:
            continue
        want = 0.0
        for e in ks:
            d = _det(e)
            if d.get("enemy") not in PTS:
                want = None
                break
            want += PTS[d["enemy"]] * (1.5 if d.get("head") else 1.0)
        if want is None:
            continue
        m = (c1 - c0) - want
        if scope and not any(_det(e).get("enemy") in scope for e in ks):
            continue
        if (sign > 0 and m > 1e-9) or (sign < 0 and m < -1e-9):
            out.append(_f(s, t, "score_rule", expected=want, got=c1 - c0))
    return out


def o_heal(s, P, cfg):
    """Health rises by more than regeneration (0.533 per step) with no medkit pickup."""
    lim = float(cfg.get("hp_heal_min", 1.0))
    out = []
    for t in _live_steps(s):
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is None or h1 is None or not s.me(t).get("alive"):
            continue
        if h1 - h0 > lim and not _ag(s, t, "pickup"):
            out.append(_f(s, t, "unexplained_heal", gain=h1 - h0))
    return out


def o_hpdrain(s, P, cfg):
    """Health falls with no damage_taken event."""
    out = []
    for t in _live_steps(s):
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is None or h1 is None or not s.me(t).get("alive") or not s.me(t - 1).get("alive"):
            continue
        if h1 < h0 - 1e-9 and not s.events(t, "damage_taken") and not s.events(t, "death"):
            out.append(_f(s, t, "unexplained_drain", loss=h0 - h1))
    return out


def o_hop(s, P, cfg):
    """The body leaves the ground without a jump action."""
    out = []
    for t in _live_steps(s):
        if s.extra(t - 1, "on_ground") is True and s.extra(t, "on_ground") is False and not s.action(t).get("jump"):
            out.append(_f(s, t, "unexpected_hop"))
    return out


def o_rounds(s, P, cfg):
    """Magazine plus reserve of the held weapon drops by more than the shots fired."""
    out = []
    for t in _live_steps(s):
        m0, m1 = s.me(t - 1), s.me(t)
        if m0.get("weapon") != m1.get("weapon") or not m1.get("alive") or not m0.get("alive"):
            continue
        a0, r0, a1, r1 = (num(m0.get("ammo_mag")), num(m0.get("ammo_reserve")), num(m1.get("ammo_mag")), num(m1.get("ammo_reserve")))
        if None in (a0, r0, a1, r1):
            continue
        shots = len(_ag(s, t, "weapon_fired"))
        if (a1 + r1) - (a0 + r0) + shots < 0:
            out.append(_f(s, t, "rounds_lost", lost=(a0 + r0) - (a1 + r1) - shots))
    return out


def _new_ammo(s, t) -> int:
    def ms(tt):
        c: dict = {}
        for p in s.extra(tt, "pickups") or []:
            if isinstance(p, Mapping) and p.get("kind") == "ammo" and isinstance(p.get("pos"), list):
                key = (round(p["pos"][0], 6), round(p["pos"][1], 6))
                c[key] = c.get(key, 0) + 1
        return c
    a, b = ms(t - 1), ms(t)
    return sum(max(0, v - a.get(k, 0)) for k, v in b.items())


def o_drop(s, P, cfg):
    """More ammo boxes appear in a step than kills."""
    out = []
    for t in _live_steps(s):
        ks = len(_ag(s, t, "kill"))
        n = _new_ammo(s, t)
        if n > ks:
            out.append(_f(s, t, "extra_drop", new=n, kills=ks))
    return out


def o_queueup(s, P, cfg):
    """The wave queue grows outside a wave start."""
    out = []
    for t in _live_steps(s):
        q0, q1 = num((s.extra(t - 1, "wave") or {}).get("queue")), num((s.extra(t, "wave") or {}).get("queue"))
        if q0 is None or q1 is None or s.events(t, "round_start"):
            continue
        if q1 > q0:
            out.append(_f(s, t, "queue_grew", before=q0, after=q1))
    return out


def o_waveskip(s, P, cfg):
    """Wave counter rises by 2 or more in one step."""
    out = []
    for t in _live_steps(s):
        n0, n1 = num((s.extra(t - 1, "wave") or {}).get("num")), num((s.extra(t, "wave") or {}).get("num"))
        if n0 is None or n1 is None or n1 - n0 < 2:
            continue
        body = AGENT if any(s.events(u, "round_end") for u in range(max(1, t - 70), t + 1)) else None
        out.append(_f(s, t, "wave_skip", body=body, before=n0, after=n1))
    return out


def _skip_step(s, t) -> bool:
    return (s.me(t - 1).get("weapon") != s.me(t).get("weapon") or bool(s.extra(t - 1, "reload_active")) or bool(s.extra(t, "reload_active"))
            or bool(_ag(s, t, "pickup")))


def o_restock0(s, P, cfg):
    """At a wave clear the held weapon's reserve does not rise by the restock rule (unchanged)."""
    out = []
    for t in _live_steps(s):
        if not any(_det(e).get("kind") == "wave_cleared" for e in _ag(s, t, "objective")):
            continue
        m0, m1 = s.me(t - 1), s.me(t)
        w = m0.get("weapon")
        if w not in WEAPON or m1.get("weapon") != w or s.extra(t - 1, "reload_active") or s.extra(t, "reload_active") or _ag(s, t, "pickup"):
            continue
        mx = {"pistol": 180, "smg": 400, "shotgun": 80}[w]
        r0, r1 = num(m0.get("ammo_reserve")), num(m1.get("ammo_reserve"))
        if r0 is None or r1 is None:
            continue
        want = min(mx, r0 + js_round(WEAPON[w][0] * 0.7))
        if want > r0 and r1 == r0:
            out.append(_f(s, t, "restock_missing", weapon=w, before=r0, after=r1, expected=want))
    return out


def o_pickup2(s, P, cfg):
    """An ammo box raises the held weapon's reserve by more than the rule min(max, reserve + round(mag*0.85))."""
    out = []
    for t in _live_steps(s):
        if not any(_det(e).get("kind") == "ammo" for e in _ag(s, t, "pickup")):
            continue
        if any(_det(e).get("kind") == "wave_cleared" for e in _ag(s, t, "objective")):
            continue
        m0, m1 = s.me(t - 1), s.me(t)
        w = m0.get("weapon")
        if w not in WEAPON or m1.get("weapon") != w or s.extra(t - 1, "reload_active") or s.extra(t, "reload_active"):
            continue
        mx = {"pistol": 180, "smg": 400, "shotgun": 80}[w]
        r0, r1 = num(m0.get("ammo_reserve")), num(m1.get("ammo_reserve"))
        if r0 is None or r1 is None:
            continue
        want = r0
        for _ in range(sum(1 for e in _ag(s, t, "pickup") if _det(e).get("kind") == "ammo")):
            want = min(mx, want + js_round(WEAPON[w][0] * 0.85))
        if r1 > want:
            out.append(_f(s, t, "pickup_overpay", weapon=w, before=r0, after=r1, expected=want))
    return out


def o_reload(s, P, cfg):
    """A reload that runs longer than the weapon's reload time plus two steps."""
    out = []
    t0 = None
    for t in _live_steps(s):
        act = bool(s.extra(t, "reload_active"))
        prev = bool(s.extra(t - 1, "reload_active"))
        w = s.me(t).get("weapon")
        if act and not prev:
            t0, w0 = t, w
        elif act and t0 is not None and w != w0:
            t0 = None
        elif prev and not act and t0 is not None:
            if w == w0 and s.me(t).get("alive") and w in WEAPON:
                allowed = math.ceil(WEAPON[w][1] / STEP_S) + 2
                if t - t0 > allowed:
                    out.append(_f(s, t, "reload_too_long", steps=t - t0, allowed=allowed))
            t0 = None
        if not s.me(t).get("alive"):
            t0 = None
    return out


def _bs(n: int) -> int:
    return min(44, 5 + js_round(n * 3.1))


def o_queue(s, P, cfg):
    """At a train wave start (wave 2 to 14) the queue equals the game's wave size."""
    out = []
    for t in _live_steps(s):
        for e in s.events(t, "round_start"):
            n = _det(e).get("wave")
            if isinstance(n, int) and 2 <= n < 15:
                q = num((s.extra(t, "wave") or {}).get("queue"))
                if q is not None and q > _bs(n):
                    out.append(_f(s, t, "queue_too_big", wave=n, queue=q, expected=_bs(n)))
    return out


def o_fov(s, P, cfg):
    """The view angle differs from 74 degrees (the agent never aims or sprints)."""
    band = float(cfg.get("fov_dead_band", 0.06))
    out = []
    for t in _live_steps(s):
        f = num(s.me(t).get("fov_deg"))
        if f is not None and abs(f - 74.0) > band and s.me(t).get("alive"):
            out.append(_f(s, t, "fov_off", fov=f))
    return out


def o_teleport(s, P, cfg):
    """The body moves further in one step than walking plus crowd push can explain."""
    lim = float(cfg.get("max_step_m", 6.0))
    out = []
    for t in _live_steps(s):
        p0, p1 = s.pos(t - 1), s.pos(t)
        if p0 and p1 and s.me(t).get("alive") and math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > lim:
            out.append(_f(s, t, "teleport", dist=math.hypot(p1[0] - p0[0], p1[1] - p0[1])))
    return out


for _n, _f_ in (("AS_EVT", gate_evt), ("AS_CLEARS", gate_clears), ("AS_RELOADSTART", gate_reload_start)):
    register_gate(_n, _f_)
for _n, _f_ in (("AS_O_NODMG", o_nodmg), ("AS_O_KILCOUNT", o_killcount), ("AS_O_NOSHOT", o_noshot), ("AS_O_SCORE", o_score), ("AS_O_HEAL", o_heal),
                ("AS_O_HPDRAIN", o_hpdrain), ("AS_O_HOP", o_hop), ("AS_O_ROUNDS", o_rounds), ("AS_O_DROP", o_drop), ("AS_O_QUEUEUP", o_queueup),
                ("AS_O_WAVESKIP", o_waveskip), ("AS_O_RESTOCK0", o_restock0), ("AS_O_PICKUP2", o_pickup2), ("AS_O_RELOAD", o_reload),
                ("AS_O_QUEUE", o_queue), ("AS_O_FOV", o_fov), ("AS_O_TELEPORT", o_teleport)):
    register_oracle(_n, _f_)

def o_hpmult(s, P, cfg):
    """A surviving zombie loses more health than the damage the game was asked to deal."""
    out = []
    for t in _live_steps(s):
        per: dict = {}
        for e in _ag(s, t, "damage_dealt"):
            raw = num(_det(e).get("raw"))
            if raw and e.get("target") is not None:
                per.setdefault(e["target"], []).append(raw)
        for tid, raws in per.items():
            a0, a1 = s.actor(t - 1, tid), s.actor(t, tid)
            if a0 and a1 and a0.get("alive") and a1.get("alive") and num(a0.get("hp")) is not None and num(a1.get("hp")) is not None:
                if num(a0["hp"]) - num(a1["hp"]) > sum(raws) + 1e-9:
                    out.append(_f(s, t, "too_much_damage", target=tid, raw=sum(raws)))
    return out


register_oracle("AS_O_HPMULT", o_hpmult)

def o_overkill(s, P, cfg):
    """A zombie dies to a hit whose damage the game was asked to deal is smaller than the health it had at the start of the step."""
    out = []
    for t in _live_steps(s):
        per: dict = {}
        for e in _ag(s, t, "damage_dealt"):
            raw = num(_det(e).get("raw"))
            if raw is not None and e.get("target") is not None:
                per.setdefault(e["target"], []).append(raw)
        for e in _ag(s, t, "kill"):
            raws = per.get(e.get("target"), [])
            a0 = s.actor(t - 1, e.get("target"))
            if len(raws) == 1 and a0 and num(a0.get("hp")) is not None and raws[0] < num(a0["hp"]) - 1e-9:
                out.append(_f(s, t, "kill_with_too_little_damage", raw=raws[0], hp=a0["hp"]))
    return out


register_oracle("AS_O_OVERKILL", o_overkill)


# ------------------------------------------------------------------ batch 4 gates and oracles (2026-12-04)

MAX_RESERVE = {"pistol": 180, "smg": 400, "shotgun": 80}


def gate_reload_finish(s: Stream, P, cfg: dict) -> list[int]:
    """Passes at a step where a reload finishes on the same held weapon while alive."""
    out = []
    for t in range(1, len(s)):
        if brk(s, t):
            continue
        if (s.extra(t - 1, "reload_active") and not s.extra(t, "reload_active")
                and s.me(t).get("alive") and s.me(t - 1).get("alive")
                and s.me(t - 1).get("weapon") == s.me(t).get("weapon")):
            out.append(t)
    return out


register_gate("AS_RELOADFINISH", gate_reload_finish)


def _new_med(s, t) -> int:
    def ms(tt):
        c: dict = {}
        for p in s.extra(tt, "pickups") or []:
            if isinstance(p, Mapping) and p.get("kind") == "med" and isinstance(p.get("pos"), list):
                key = (round(p["pos"][0], 6), round(p["pos"][1], 6))
                c[key] = c.get(key, 0) + 1
        return c
    a, b = ms(t - 1), ms(t)
    return sum(max(0, v - a.get(k, 0)) for k, v in b.items())


def o_meddrop(s, P, cfg):
    """More medkit boxes appear in a step than kills."""
    out = []
    for t in _live_steps(s):
        ks = len(_ag(s, t, "kill"))
        n = _new_med(s, t)
        if n > ks:
            out.append(_f(s, t, "extra_med_drop", new=n, kills=ks))
    return out


def o_hitcount(s, P, cfg):
    """stats.hits delta differs from the number of hit events in the step. sign +1 or -1."""
    sign = int(cfg.get("sign", 1))
    out = []
    for t in _live_steps(s):
        h0, h1 = num(s.extra(t - 1, "hits")), num(s.extra(t, "hits"))
        if h0 is None or h1 is None:
            continue
        m = (h1 - h0) - len(_ag(s, t, "hit"))
        if (sign > 0 and m > 0) or (sign < 0 and m < 0):
            out.append(_f(s, t, "hit_count", delta=h1 - h0, hits=len(_ag(s, t, "hit"))))
    return out


def o_shotcount(s, P, cfg):
    """Pistol stats.shots delta differs from weapon_fired events. sign +1 requires weapon_fired>=1 and excess>=2; sign -1 checks delta < weapon_fired."""
    sign = int(cfg.get("sign", 1))
    out = []
    for t in _live_steps(s):
        if s.me(t - 1).get("weapon") != "pistol" or s.me(t).get("weapon") != "pistol":
            continue
        s0, s1 = num(s.extra(t - 1, "shots")), num(s.extra(t, "shots"))
        if s0 is None or s1 is None:
            continue
        wf = len(_ag(s, t, "weapon_fired"))
        d = s1 - s0
        if sign > 0 and wf >= 1 and d - wf >= 2:
            out.append(_f(s, t, "shot_count_over", delta=d, fired=wf))
        elif sign < 0 and d < wf:
            out.append(_f(s, t, "shot_count_under", delta=d, fired=wf))
    return out


def o_pitchsnap(s, P, cfg):
    """View pitch change differs from the commanded look[1] by more than 30 degrees in one step."""
    lim = float(cfg.get("min_jump_deg", 30.0))
    out = []
    for t in _live_steps(s):
        if not s.me(t - 1).get("alive") or not s.me(t).get("alive"):
            continue
        p0, p1 = num(s.me(t - 1).get("pitch_deg")), num(s.me(t).get("pitch_deg"))
        lk = s.action(t).get("look")
        dp = num(lk[1]) if isinstance(lk, list) and len(lk) >= 2 else 0.0
        if p0 is not None and p1 is not None and dp is not None:
            if abs((p1 - p0) - dp) > lim:
                out.append(_f(s, t, "pitch_snap", before=p0, after=p1, cmd=dp))
    return out


def o_yawsnap(s, P, cfg):
    """View yaw change differs from the commanded look[0] by more than 90 degrees in one step."""
    lim = float(cfg.get("min_jump_deg", 90.0))
    out = []
    for t in _live_steps(s):
        if not s.me(t - 1).get("alive") or not s.me(t).get("alive"):
            continue
        y0, y1 = num(s.me(t - 1).get("yaw_deg")), num(s.me(t).get("yaw_deg"))
        lk = s.action(t).get("look")
        dy = num(lk[0]) if isinstance(lk, list) and len(lk) >= 2 else 0.0
        if y0 is not None and y1 is not None and dy is not None:
            diff = abs(((y1 - y0) - dy + 180.0) % 360.0 - 180.0)
            if diff > lim:
                out.append(_f(s, t, "yaw_snap", before=y0, after=y1, cmd=dy, diff=diff))
    return out


def o_magover(s, P, cfg):
    """Held weapon magazine exceeds its shipped max magazine size."""
    out = []
    for t in _live_steps(s):
        m = s.me(t)
        w = m.get("weapon")
        a = num(m.get("ammo_mag"))
        if m.get("alive") and w in WEAPON and a is not None and a > WEAPON[w][0]:
            out.append(_f(s, t, "mag_over", weapon=w, mag=a, limit=WEAPON[w][0]))
    return out


def o_resover(s, P, cfg):
    """Held weapon reserve exceeds its shipped maxReserve."""
    out = []
    for t in _live_steps(s):
        m = s.me(t)
        w = m.get("weapon")
        r = num(m.get("ammo_reserve"))
        if m.get("alive") and w in MAX_RESERVE and r is not None and r > MAX_RESERVE[w]:
            out.append(_f(s, t, "reserve_over", weapon=w, reserve=r, limit=MAX_RESERVE[w]))
    return out


def o_restock2(s, P, cfg):
    """At a wave clear the held weapon's reserve rises by more than the restock rule min(max, reserve + round(mag*0.7))."""
    out = []
    for t in _live_steps(s):
        if not any(_det(e).get("kind") == "wave_cleared" for e in _ag(s, t, "objective")):
            continue
        m0, m1 = s.me(t - 1), s.me(t)
        w = m0.get("weapon")
        if w not in WEAPON or m1.get("weapon") != w or s.extra(t - 1, "reload_active") or s.extra(t, "reload_active") or _ag(s, t, "pickup"):
            continue
        mx = MAX_RESERVE[w]
        r0, r1 = num(m0.get("ammo_reserve")), num(m1.get("ammo_reserve"))
        if r0 is None or r1 is None:
            continue
        want = min(mx, r0 + js_round(WEAPON[w][0] * 0.7))
        if r1 > want:
            out.append(_f(s, t, "restock_overpay", weapon=w, before=r0, after=r1, expected=want))
    return out


for _n, _f_ in (("AS_O_MEDDROP", o_meddrop), ("AS_O_HITCOUNT", o_hitcount), ("AS_O_SHOTCOUNT", o_shotcount),
                ("AS_O_PITCHSNAP", o_pitchsnap), ("AS_O_YAWSNAP", o_yawsnap), ("AS_O_MAGOVER", o_magover),
                ("AS_O_RESOVER", o_resover), ("AS_O_RESTOCK2", o_restock2)):
    register_oracle(_n, _f_)
