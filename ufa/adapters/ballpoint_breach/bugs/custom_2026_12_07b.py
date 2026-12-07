"""Gates and oracles of the freeze 4 round for BALLPOINT BREACH (2026-12-07, student ruling "keep them but add more as
well which are harder").

Designed from DEV streams only (CORE dev groups 471710..471712, the mix engineer's dev block A 471713..471718 clean run,
and the mix engineer's movement only control arms on block A) and the game source, BEFORE the fresh block 8 is run.
Nothing here reads the armed list. All 27 freeze 3 bugs are kept unchanged; these are new ids only.

New R, BB-TRK-xx: a wave 1 kill made while the agent held one pure strafe for h control steps AND landed a hit on the
killed enemy on each of the last r control steps (the kill step included). The skill is tracking: keeping the aim on one
moving target over several steps while the body itself slides sideways. The gate names no weapon, but the label audit
(LABEL-AUDIT-2026-12-07b.md, reading 6) notes that hits on consecutive control steps are in practice possible only with
the rifle (every other weapon fires slower than once per 0.133 s step), so the gates carry an implicit weapon condition. (Reach numbers of the design
are in DESIGN-2026-12-07b.md, not here, so that the label auditor can read this module without seeing them.)

  held h   the move action is the same pure strafe (3 or 4) on steps t-h+1..t, each a clean step (custom_2026_12_07).
           Patch: the per frame strafe counter (support STRAFE-TRACK) is at least 8(h-1)+1, as for BB-STR.
  run r    on each of the steps t-r+1..t the agent's 'hit' events include the killed enemy, each step clean (alive at both
           ends, no round start, death or round end). Patch: support FRAME-TRACK counts frames (top of updatePlaying) and
           support HIT-TRACK keeps, per enemy, a chain of hit frames with no gap above 16 frames. Hits on r consecutive
           control steps of 8 frames give gaps of at most 15 frames and a chain span of at least 8r-15 frames at the kill
           frame (the killing shot emits its 'hit' before 'death', DoodleEnemy.applyDamage). The patch asks span >= 8r-16.
           So the gate is a subset of the patch.

New P, BB-RRL-xx: rifle reloads that the game only allows after earlier steps.
  empty            the reload starts from an empty magazine: 30 rifle rounds were fired since the last refill
                   (magazine 30, the only decrement is firing, WeaponSystem.ts 699, the only increment a completed reload,
                   584, a run starts full, 386). Step 1 empty the gun, step 2 the reload.
  after_reload     the reserve before the reload is below the initial 150: a previous rifle reload completed in this run
                   (the reserve only falls at WeaponSystem.ts 585, starts at 150, 386, and pickups only add, 474..479).
                   Step 1 fire, step 2 a reload, step 3 fire, step 4 this reload.
  partial_after    as after_reload, from a partly full magazine.
Judged reload steps: same weapon rifle at both ends, no shot and no pickup in the step, same wave and same wave state at
both ends (the wave clear recovery adds reserve, WaveDirector.ts 283), the magazine rises or the reserve falls.

New RP, BB-RP-4x: chains whose last link is a BB-TRK style tracking kill.
  prefix rifle rounds >= 31 (the freeze 3 P chain, BB_RIFLE_ROUNDS), link a wave 1 RIFLE tracking kill. The killing round is
  the 32nd or later, so it was loaded by the prefix's reload (the game's magazine joins the steps).
  prefix wave >= 2 (BB_WAVE_ATLEAST, wave 2 exists only after wave 1 cleared, WaveDirector.ts 143..149), link a plain
  tracking kill. The patch acts only from wave 2, and only on kills no kept freeze 3 oracle judges: it excludes shotgun
  kills of grunts and rushers (BB-KIL-08, 09, 10) and head kills (BB-RP-08 judges head kills at combo 5 or more).
Effect of every new kill cause: subtract its own power of two from the score. Wave 1 causes use bits 2^22 and up (freeze 3
uses 2^0..2^21, all wave 1). Causes acting only from wave 2 use a separate, wave scoped bit range starting at 2^0: a kill
is either a wave 1 kill or a wave 2+ kill (the wave number cannot change in a step with a kill, every enemy of the wave is
dead before the intermission, WaveDirector.ts 144..149), every wave 1 oracle judges wave 1 kills only and every wave 2+
oracle wave 2+ kills only. This keeps the score far below 2^53 (wave 1 has 6 enemies, WaveDirector.ts 16).
Oracle BB_KILLBIT2_O decodes its own bit from the kill residual, as BB_KILLBIT_O does.

Added 2026-12-07 after the label rule change (BUG-LABEL-RULE-2026-12-07.md), still before any fresh block: wave 3 and
wave 4 kill gates (wmin 3, 4; a heavy spawns only from wave 3 and a marksman only from wave 2, WaveDirector.ts 16, 23,
31..34, queued at 240), combo_min on the tracking gate, and the wider exclusion list of _old_oracle_kill for the
returning spares BB-RP-07 and BB-RP-12.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num

from ufa.adapters.ballpoint_breach.bugs import custom_2026_12 as C
from ufa.adapters.ballpoint_breach.bugs import custom_2026_12_07 as C7

RIFLE_MAG = 30
RIFLE_RESERVE0 = 150            # weaponDefinitions.ts rifle initialReserve


def _hit_run(s: Stream, t: int, tid: Any) -> int:
    """Number of consecutive clean steps ending at t whose agent hit events include target tid."""
    n, u = 0, t
    while u >= 1 and C7._clean_step(s, u) and any(
            e.get("target") == tid for e in s.events(u, "hit", source=AGENT)):
        n += 1
        u -= 1
    return n


def _old_oracle_kill(i: dict) -> bool:
    """Kills an exact point kill oracle of wave 2 or later judges (kept freeze 3 bugs and the returning spares), so a
    score bit on them would corrupt that oracle or be corrupted by it: shotgun kills of grunts and rushers (BB-KIL-08,
    09, 10), head kills at combo 5 or more (BB-RP-08), sniper kills (BB-RP-12 judges sniper kills without a head hit;
    all sniper kills are excluded) and kills without a head hit at combo 6 or more (BB-RP-07). Head kills of marksmen
    (BB-RP-11) and airborne head kills (BB-RP-02) are head kills, which no new wave 2+ gate judges."""
    return ((i["cause"] == "shotgun" and i["kind"] in ("grunt", "rusher")) or (i["head"] and i["c1"] >= 5)
            or i["cause"] == "sniper" or ((not i["head"]) and i["c1"] >= 6))


def _judged_trk(s: Stream, cfg: dict) -> list[tuple[int, dict]]:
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
        i = C._kill_info(s, t)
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
        if cfg.get("excl_old") and _old_oracle_kill(i):
            continue
        if r:
            k = s.events(t, "kill")[0]
            if _hit_run(s, t, k.get("target")) < r:
                continue
        out.append((t, i))
    return out


def gate_trkkill(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t, _ in _judged_trk(s, cfg)]


def oracle_killbit2(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The kill residual (expected points minus the score change) carries this cause's bit."""
    bit = int(cfg["bit"])
    out = []
    for t, i in _judged_trk(s, cfg):
        res = C._expected_points(i) - i["delta"]
        if res != int(res) or res < 0:
            continue
        if int(res) & bit:
            out.append(C._f(s, t, "kill_bit", bit=bit, residual=res, kind=i["kind"], combo=i["c1"]))
    return out


# ====================================================================== rifle reloads

def _rrl_steps(s: Stream, cfg: dict) -> list[int]:
    pred, out = cfg["pred"], []
    for t in range(1, len(s)):
        if not C._quiet(s, t) or C._same_weapon(s, t) != "rifle" or s.events(t, "pickup"):
            continue
        if C._wave(s, t - 1) != C._wave(s, t) or s.extra(t - 1, "wave_state") != s.extra(t, "wave_state"):
            continue
        m0, m1, r0, r1 = C._mag(s, t - 1), C._mag(s, t), C._res(s, t - 1), C._res(s, t)
        if None in (m0, m1, r0, r1) or C._shots(s, t) != 0 or not (m1 > m0 or r1 < r0):
            continue
        if pred == "empty":
            ok = m0 == 0 and r0 >= RIFLE_MAG + 1
        elif pred == "after_reload":
            ok = r0 < RIFLE_RESERVE0 and m0 <= RIFLE_MAG - 2 and r0 >= RIFLE_MAG - m0
        elif pred == "partial_after":
            ok = 0 < m0 < RIFLE_MAG and r0 < RIFLE_RESERVE0 and r0 >= RIFLE_MAG - m0 + 1
        else:
            raise KeyError(pred)
        if ok:
            out.append(t)
    return out


def gate_rrl(s: Stream, P: Params, cfg: dict) -> list[int]:
    return _rrl_steps(s, cfg)


def oracle_rrl(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """empty: the reserve falls by exactly 30. after_reload: the magazine is full after the reload.
    partial_after: the reserve falls by exactly what the magazine lacked (30 - m0). Each checks one quantity only, so
    the three effects (extra reserve round, short magazine, extra reserve round) never trip each other's oracle."""
    out = []
    pred = cfg["pred"]
    for t in _rrl_steps(s, cfg):
        m0, m1, r0, r1 = C._mag(s, t - 1), C._mag(s, t), C._res(s, t - 1), C._res(s, t)
        if pred == "empty":
            bad = (r0 - r1) != RIFLE_MAG
        elif pred == "after_reload":
            bad = m1 != RIFLE_MAG
        else:
            bad = (r0 - r1) != (RIFLE_MAG - m0)
        if bad:
            out.append(C._f(s, t, "rifle_reload", pred=pred, mag=(m0, m1), reserve=(r0, r1)))
    return out


register_gate("BB_TRKKILL", gate_trkkill, replace=True)
register_gate("BB_RRL", gate_rrl, replace=True)
register_oracle("BB_KILLBIT2_O", oracle_killbit2, replace=True)
register_oracle("BB_RRL_O", oracle_rrl, replace=True)

GATES_ = {"BB_TRKKILL": gate_trkkill, "BB_RRL": gate_rrl}
ORACLES_ = {"BB_KILLBIT2_O": oracle_killbit2, "BB_RRL_O": oracle_rrl}
