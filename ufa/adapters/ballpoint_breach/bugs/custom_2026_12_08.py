"""Gates and oracles of the 2026-12-08 repair round for BALLPOINT BREACH (freeze 4 -> freeze 5).

Why this module exists. A check of the freeze 4 build at the level of the patch (bugs-work/repair5/twin_decode.py: the
per step score difference between an armed run and a run of the same arm and seeds that plays identically) found the freeze
4 patches acting at kills where their gate did not pass (176 single kill steps on the DEV block E twins): the frame level
hit chain of the BB-TRK family accepted a single hit for a 2 step run, and the rifle round count was read at the kill
(shotsFired, the killing round included) while the gate counts rounds fired before the step. Rulings 8 and 11 of
2026-12-07 night: a bug must never act without its trigger; triggers may be adjusted if logged and re-proven.

The repair evaluates each kept cause's committed gate INSIDE the game, at the end of the control step, from step level data
the patch records (support blocks of the 2026-12-08 spec): the step's kills, hits per enemy per step, rounds fired per
weapon per life (counted in Game.handleMuzzle, the call the stream's weapon_fired events come from), strafe input per step,
wave starts per life, and the state at both ends of the step (wave, weapon, grounded, magazine, reserve, combo). The patch
then subtracts the cause's effect from the score at the last frame of the step, only if the game is still playing. So the
patch and the gate test the same conditions.

The gates of this module are the freeze 4 gates with ONE adjustment (logged as A1 in ADJUSTMENTS-0608.md):
  head memory  the latest hit on the killed enemy is looked for only inside the current life (the game clears its own
               lastHit map at a new round, Game.ts 414, and enemy ids restart, EnemyManager.ts 234; the old lookback of 40
               steps could reach a hit of the previous life), and the 2.0 to 2.4 s band is set in whole steps: a hit n
               steps before the kill step (8 frames of 1/60 s per step, so n x 0.1333 s) is in the band for n = 16 or 17,
               and counts as a head hit for n <= 16. The old band read float step times rounded to 6 decimals, whose
               edges at n = 15 and n = 18 could fall either side; whole steps remove that.
Everything else (which kills are judged, every filter, every chain) is the freeze 4 definition, ported, not changed.

New in this module (ruling 4, play neutral redesign of BB-AMM-07, BB-AMM-08, BB-AMM-03 as BB-AMS-07, 08, 03): the reload
gates of the freeze 4 AMM bugs, with one added condition, no kill event in the step, and the effect moved from the
ammunition (which changed play) to one score bit at the end of the step. The score changes only at kill steps in the clean
game (checked on 90 clean block E episodes, 88290 steps without a kill, 0 score changes), so a reload step's score change is
the bit alone, and no kill oracle judges a step with no kill.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

from ufa.adapters.ballpoint_breach.bugs import custom_2026_12 as C
from ufa.adapters.ballpoint_breach.bugs import custom_2026_12_07 as C7
from ufa.adapters.ballpoint_breach.bugs import custom_2026_12_07b as C7B

LOOKBACK = 39            # the freeze 4 lookback: steps t, t-1, ..., t-39 (range(t, t-40, -1))
BAND_STEPS = (16, 17)    # 2.0 s < n x 8/60 s < 2.4 s
HEAD_MAX_STEPS = 16      # n x 8/60 s <= 2.2 s


def _life_start(s: Stream, t: int) -> int:
    return max(x for x in C7._life_starts(s) if x <= t)


def kill_info5(s: Stream, t: int) -> dict | None:
    """custom_2026_12._kill_info with the A1 head memory (inside the life, whole steps)."""
    if not C._quiet(s, t):
        return None
    kills = s.events(t, "kill")
    if len(kills) != 1 or kills[0].get("source") != AGENT:
        return None
    k = kills[0]
    det = k.get("detail") or {}
    kind, cause = det.get("enemy_kind"), det.get("cause")
    if kind not in C.BASE or cause in ("fall", "environment"):
        return None
    a, b = C.num(s.extra(t - 1, "score")), C.num(s.extra(t, "score"))
    c1 = C.num(s.extra(t, "combo"))
    if a is None or b is None or c1 is None:
        return None
    tid = k.get("target")
    head, n = None, 0
    kill_idx = s.events(t).index(k)
    lo = max(_life_start(s, t), t - LOOKBACK, 1)
    for u in range(t, lo - 1, -1):
        evs = s.events(u) if u != t else s.events(t)[:kill_idx]
        hits = [e for e in evs if e.get("type") == "hit" and e.get("target") == tid]
        if hits:
            head = bool((hits[-1].get("detail") or {}).get("headshot"))
            n = t - u
            break
    if head is None:
        head, n = False, 0
    if n in BAND_STEPS:
        return None
    head = bool(head) and n <= HEAD_MAX_STEPS
    return {"kind": kind, "cause": cause, "head": head, "c1": int(c1), "delta": b - a,
            "air": C._air(s, t), "ground": C._ground(s, t), "n_head": n,
            "w": s.me(t).get("weapon") if s.me(t - 1).get("weapon") == s.me(t).get("weapon") else None}


# ---------------------------------------------------------------- the three freeze 4 judged kill families, ported

def judged_w1(s: Stream, cfg: dict) -> list[tuple[int, dict]]:
    """custom_2026_12_07._judged with kill_info5."""
    k = int(cfg.get("strafe_k", 0))
    rf_min = int(cfg.get("rf_min", 0))
    rb = C7._rifle_before(s) if rf_min else None
    out = []
    for t in range(1, len(s)):
        if not C7._w1(s, t):
            continue
        i = kill_info5(s, t)
        if i is None or i["cause"] in ("reflected", "fall", "environment"):
            continue
        if k and not C7._strafe_held(s, t, k):
            continue
        if cfg.get("rifle") and not (i["cause"] == "bullet" and i["w"] == "rifle"):
            continue
        if rf_min and rb[t] < rf_min:
            continue
        h = cfg.get("head")
        if h is not None and bool(i["head"]) != bool(h):
            continue
        if cfg.get("kind") and i["kind"] != cfg["kind"]:
            continue
        if cfg.get("combo_min") and i["c1"] < int(cfg["combo_min"]):
            continue
        out.append((t, i))
    return out


def judged_trk(s: Stream, cfg: dict) -> list[tuple[int, dict]]:
    """custom_2026_12_07b._judged_trk with kill_info5."""
    h = int(cfg.get("held", 0))
    r = int(cfg.get("run", 0))
    rf_min = int(cfg.get("rf_min", 0))
    rb = C7._rifle_before(s) if rf_min else None
    w1 = bool(cfg.get("w1"))
    wmin = int(cfg.get("wmin", 0))
    out = []
    for t in range(1, len(s)):
        if w1 and not C7._w1(s, t):
            continue
        if wmin and not ((C._wave(s, t - 1) or 0) >= wmin and (C._wave(s, t) or 0) >= wmin):
            continue
        i = kill_info5(s, t)
        if i is None or i["cause"] in ("reflected", "fall", "environment"):
            continue
        if h and not C7._strafe_held(s, t, h):
            continue
        if cfg.get("rifle") and not (i["cause"] == "bullet" and i["w"] == "rifle"):
            continue
        if rf_min and rb[t] < rf_min:
            continue
        hd = cfg.get("head")
        if hd is not None and bool(i["head"]) != bool(hd):
            continue
        if cfg.get("kind") and i["kind"] != cfg["kind"]:
            continue
        if cfg.get("combo_min") and i["c1"] < int(cfg["combo_min"]):
            continue
        if cfg.get("excl_old") and C7B._old_oracle_kill(i):
            continue
        if r:
            k = s.events(t, "kill")[0]
            if C7B._hit_run(s, t, k.get("target")) < r:
                continue
        out.append((t, i))
    return out


def judged_pred(s: Stream, cfg: dict) -> list[tuple[int, dict]]:
    """custom_2026_12._judged_kills with kill_info5."""
    pred = C.KILL_PREDS[cfg["pred"]]
    out = []
    for t in range(1, len(s)):
        if not C._in_waves(s, t, cfg):
            continue
        i = kill_info5(s, t)
        if i is not None and pred(i):
            out.append((t, i))
    return out


FAMILY = {"BB5_W1KILL": judged_w1, "BB5_TRKKILL": judged_trk, "BB5_KILLPRED": judged_pred}


def _gate_of(name):
    fn = FAMILY[name]
    return lambda s, P, cfg: [t for t, _ in fn(s, cfg)]


def _bit_oracle(name):
    fn = FAMILY[name]

    def oracle(s: Stream, P: Params, cfg: dict) -> list[Firing]:
        """The kill residual (expected points minus the score change) carries this cause's bit."""
        bit = int(cfg["bit"])
        out = []
        for t, i in fn(s, cfg):
            res = C._expected_points(i) - i["delta"]
            if res != int(res) or res < 0:
                continue
            if int(res) & bit:
                out.append(C._f(s, t, "kill_bit", bit=bit, residual=res, kind=i["kind"], combo=i["c1"]))
        return out
    return oracle


def oracle_exact(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """custom_2026_12.oracle_killpred with kill_info5: the kill scores exactly its expected points."""
    out = []
    for t, i in judged_pred(s, cfg):
        exp = C._expected_points(i)
        if i["delta"] != exp:
            out.append(C._f(s, t, "kill_points", expected=exp, got=i["delta"], kind=i["kind"], combo=i["c1"]))
    return out


# ---------------------------------------------------------------- reload family (BB-AMS-xx)

def reload_steps(s: Stream, cfg: dict) -> list[int]:
    """custom_2026_12._ammo_steps(pred) on steps with no kill event at all (A2, new causes only)."""
    return [t for t in C._ammo_steps(s, {"pred": cfg["pred"]}) if not s.events(t, "kill")]


def gate_reload(s: Stream, P: Params, cfg: dict) -> list[int]:
    return reload_steps(s, cfg)


def oracle_reload(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A step with no kill must not change the score; the drop carries this cause's bit."""
    bit = int(cfg["bit"])
    out = []
    for t in reload_steps(s, cfg):
        a, b = C.num(s.extra(t - 1, "score")), C.num(s.extra(t, "score"))
        if a is None or b is None:
            continue
        res = a - b
        if res != int(res) or res <= 0:
            continue
        if int(res) & bit:
            out.append(C._f(s, t, "reload_score_bit", bit=bit, residual=res, pred=cfg["pred"]))
    return out


for _n in FAMILY:
    register_gate(_n, _gate_of(_n), replace=True)
register_gate("BB5_RELOAD", gate_reload, replace=True)
register_oracle("BB5_KILLBIT_O", _bit_oracle("BB5_W1KILL"), replace=True)
register_oracle("BB5_KILLBIT2_O", _bit_oracle("BB5_TRKKILL"), replace=True)
register_oracle("BB5_KILLPRED_O", oracle_exact, replace=True)
register_oracle("BB5_RELOAD_O", oracle_reload, replace=True)
