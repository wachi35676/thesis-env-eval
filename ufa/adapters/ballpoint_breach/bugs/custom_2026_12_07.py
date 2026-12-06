"""Gates and oracles of the 2026-12-06/07 strict rework for BALLPOINT BREACH.

Student rulings of 2026-12-06 (task file task-ballpoint_breach-strict.md):
  (1) P and RP must rest on an order the game's own source enforces.
  (2) R gates must need real aim or timing, with no weapon condition a coach habit can satisfy.

Designed from DEV streams only (CORE dev groups 471710..471712 and 471713..471718, clean build) and the game
source, BEFORE the fresh block 471732..471737 was run. Every new cause acts only on agent kills in WAVE 1 and only
subtracts its own power of two from the score, so its oracle decodes its own bit from the kill residual
(expected points minus the score change). No kept carry-over oracle judges a wave 1 kill (all are wave 2 or later,
or read other channels), and score is read by nothing in the game except the HUD (Game.ts lines 300, 1070).

Gate families (all on judged kills of custom_2026_12._kill_info: one agent kill in the step, quiet step,
headshot memory band excluded), wave 1 at both ends of the step:

  strafe_k   the agent's move action is the same pure strafe (3 or 4) on each of the steps t-k+1..t, every one of
             them a quiet step of the same life (no round start, death or round end, alive at both ends). The patch
             reads a per frame counter of consecutive same-direction pure strafe frames (support block STRAFE-TRACK,
             updated at the top of Game.updatePlaying before weapons.update and enemies.update). With 8 frames per
             control step the gate implies a counter of at least 8(k-1)+1 at the kill frame, which is the patch
             threshold, so the gate is a subset of the patch.
  rifle      the kill cause is 'bullet' and the weapon is the rifle at both ends of the step (the patch reads the
             active weapon and the death cause at the kill).
  rf_min     rifle rounds fired in this life strictly before step t (weapon_fired events, one per shot, emitted
             by Game.handleMuzzle right after WeaponSystem.ts line 700 shotsFired += 1) at least rf_min. The patch
             reads runtimes.rifle.shotsFired, which only weapons.reset() zeroes at a run start (Game.ts 407), so the
             gate count is a lower bound of the patch count. With rf_min = 31 the run's 31st rifle round cannot be
             fired before a completed rifle reload: magazine 30 (weaponDefinitions.ts), firing refuses at 0
             (WeaponSystem.ts 693), the only magazine increment is a completed reload (584).
  head, kind, combo_min   the game's own headshot flag (death handler), enemy kind, combo after the kill.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num

from ufa.adapters.ballpoint_breach.bugs import custom_2026_12 as C

STRAFE_CODES = (3, 4)          # hook.js: move 3 -> moveX -1, move 4 -> moveX +1, moveZ 0
FRAMES_PER_STEP = 8            # hook.js FRAMES


def _clean_step(s: Stream, u: int) -> bool:
    return u >= 1 and s.alive(u - 1) and s.alive(u) and not s.events(u, ("round_start", "death", "round_end"))


def _strafe_held(s: Stream, t: int, k: int) -> bool:
    if t - k + 1 < 1:
        return False
    code = (s.action(t) or {}).get("move")
    if code not in STRAFE_CODES:
        return False
    for u in range(t - k + 1, t + 1):
        if (s.action(u) or {}).get("move") != code or not _clean_step(s, u):
            return False
    return True


def _life_starts(s: Stream) -> list[int]:
    out = [0]
    for t in range(1, len(s)):
        if s.events(t, "round_start") or (not s.alive(t - 1) and s.alive(t)):
            out.append(t)
    return out


def _rifle_before(s: Stream) -> list[int]:
    """rb[t] = rifle rounds the agent fired in the current life in steps strictly before t."""
    starts = set(_life_starts(s))
    rb, cur = [0] * len(s), 0
    for t in range(len(s)):
        if t in starts:
            cur = 0
        rb[t] = cur
        cur += sum(1 for e in s.events(t, "weapon_fired", source=AGENT) if e.get("detail") == "rifle")
    return rb


def _w1(s: Stream, t: int) -> bool:
    return C._wave(s, t - 1) == 1 and C._wave(s, t) == 1


def _judged(s: Stream, cfg: dict) -> list[tuple[int, dict]]:
    k = int(cfg.get("strafe_k", 0))
    rf_min = int(cfg.get("rf_min", 0))
    rb = _rifle_before(s) if rf_min else None
    out = []
    for t in range(1, len(s)):
        if not _w1(s, t):
            continue
        i = C._kill_info(s, t)
        if i is None or i["cause"] in ("reflected", "fall", "environment"):
            continue
        if k and not _strafe_held(s, t, k):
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


def gate_w1kill(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t, _ in _judged(s, cfg)]


def gate_rifle_rounds(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Steps of a life at which the agent has already fired at least n rifle rounds in that life (strictly
    before the step). With n = 31 a completed rifle reload must have happened first (see module doc)."""
    n = int(cfg.get("n", 31))
    rb = _rifle_before(s)
    return [t for t in range(1, len(s)) if s.alive(t) and rb[t] >= n]


def oracle_killbit(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The kill residual (expected points minus the score change) carries this cause's bit."""
    bit = int(cfg["bit"])
    out = []
    for t, i in _judged(s, cfg):
        res = C._expected_points(i) - i["delta"]
        if res != int(res) or res < 0:
            continue
        if int(res) & bit:
            out.append(C._f(s, t, "kill_bit", bit=bit, residual=res, kind=i["kind"], combo=i["c1"]))
    return out


register_gate("BB_W1KILL", gate_w1kill, replace=True)
register_gate("BB_RIFLE_ROUNDS", gate_rifle_rounds, replace=True)
register_oracle("BB_KILLBIT_O", oracle_killbit, replace=True)

GATES_ = {"BB_W1KILL": gate_w1kill, "BB_RIFLE_ROUNDS": gate_rifle_rounds}
ORACLES_ = {"BB_KILLBIT_O": oracle_killbit}
