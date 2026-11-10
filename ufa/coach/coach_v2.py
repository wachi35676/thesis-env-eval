"""The generic coach, version 2: one BDI rule-ladder controller written once against the UFA contract.

V2 (student ruling G1, 2026-11-08). A NEW file and class next to ``coach.py``, which stays as
shipped. Every change from ``coach.py`` (generic-coach-2) is named in
``ufa/coach/COACH-V2-DIAGNOSIS.md`` and recorded per pass in ``ufa/coach/COACH-V2-RECORD.md``:
  * contract correction: the attacker named by ``damage_taken`` is NOT looked up in the
    authoritative ``actors`` list; a hit with no perceived enemy starts a sweep (diagnosis 2);
  * V2-1: never walk toward a perceived enemy; hold, and crouch while holding at range;
  * V2-2: back straight away from a perceived enemy nearer than ``backoff_m`` (8 m);
  * V2-4: after an item detour, no new collect detour for ``item_gap_steps``.
Pass B (generic-coach-v2.2), causes in COACH-V2-RECORD.md pass B:
  * V2-3: a weapon review (rule R6W) keeps the weapon with the best own damage per engage
    step and tries a weapon that appeared after a pickup; a weapon that did no damage over
    its evaluation is swapped while aiming;
  * V2-5: the view watches the cell where the coach itself most often perceived enemies
    (a decaying memory), and sweeps every 32 steps instead of 16.
Pass C (generic-coach-v2.3), causes in COACH-V2-RECORD.md pass C:
  * V2-6: a go-to that closes less than ``progress_m`` in ``progress_steps`` is dropped
    (no_progress) and its explore cell penalised, instead of running to the 60 step timeout;
  * V2-7: while tracking a lost enemy's last perceived position, keep travelling.

TRAINING-PLAN.md section 2 and INJECTION-PLAN.md section 4.2 item 4. It replaces the
per game Stage 3 coaches (``bridges/openfire/arcade/``, ``bridges/cs16/cs16_bdi.py``) for
the FPS expansion. It knows nothing about any game beyond what the contract reports.

WHAT IT READS (beliefs).  Only the canonical observation of ``ufa/contract.py``:
  * ``self``: position, view, health, armour, weapon, magazine, reserve, alive;
  * enemies it may perceive: ``obs["perceived"]`` when the human-like layer is active,
    otherwise ``actors`` filtered by the authoritative predicate (alive, ``los`` True,
    ``hostile`` not False), the same predicate the aim macro uses (Stage 3H R12);
  * events: ``damage_taken`` (the bearing of the attacker when its id is a listed actor),
    ``objective`` (its position when ``detail`` carries one), ``kill``, ``death``;
  * the optional ``extra`` keys approved in PROTOCOL A9: ``items``, ``score``,
    ``reload_active`` and ``phase``; plus the documented smoke signals ``armed`` and
    ``can_act``. Nothing else in ``extra`` is read, so no per game key enters a decision;
  * ``capabilities()``: ``units_per_m`` (distances in metres) and which actions exist.
It builds one thing of its own: a coarse map of explored cells from its own positions.

DESIRES.  survive, engage a visible enemy, keep the weapon loaded, collect known items,
explore unseen cells, follow the game's own objective events.

INTENTIONS.  A fixed rule ladder (``RULES``, highest priority first) picks the intention
each step. Navigation intentions (go to an item, an objective, a frontier cell) are
COMMITTED: they survive the step and are dropped only for a named reason (reached,
timed out, blocked, the item became unavailable, or a higher rung preempted them).

AIMING.  ``ENGAGE`` sets ``Action.aim = 1`` and leaves turn, pitch and the trigger to the
core aim macro (``ufa/aim.py``) under the human-like limits. The coach never fires blind:
it never sets ``fire`` itself. While engaging it never walks in (v2), backs straight away
while the enemy is nearer than ``backoff_m`` and otherwise holds still, crouched at range
where the game has crouch (pass 2: strafing moved the bearing to a close target by more
than the macro's trigger tolerance between steps).

LOOKING AROUND (pass 2, docs/fps-expansion/pilot/COACH-DIAGNOSIS-PASS2.md).  Travel and
view are decoupled: navigation picks the move key (forward, back, left, right) closest to
the travel bearing, so the view is free. Every ``scan_every`` steps with no enemy
perceived, and at once when hit with no enemy perceived, the coach sweeps a full turn
at the fast discrete turn. After losing a perceived enemy it turns toward the enemy's
last PERCEIVED position for ``track_steps`` steps. It never reads the position of an
actor it does not perceive (a sourced hit still names a listed attacker, as in pass 1).
It stays inside the discrete action space: it sets no continuous ``look``.

TRACE.  Every ``act`` leaves ``self.last_trace``, a JSON-serialisable record of the beliefs,
the active desires, the intention, the rule that fired and the action, as Stage 3 kept for
its bug reports. ``beliefs()`` and ``explain()`` are pure queries; ``__call__`` (``act``)
is the only method that changes the belief base.

Deterministic given the seed and the observations: its only random choices come from
``random.Random(seed)`` and are drawn in a fixed order.
"""
from __future__ import annotations

import hashlib
import math
import random
from pathlib import Path
from typing import Any, Mapping

from ..contract import (MOVE_BACK, MOVE_FORWARD, MOVE_LEFT, MOVE_NONE, MOVE_RIGHT, PITCH_DOWN,
                        PITCH_NONE, PITCH_UP, STEP_S, TURN_FAST_DEG, TURN_LEFT_FAST, TURN_LEFT_SLOW,
                        TURN_NONE, TURN_RIGHT_FAST, TURN_RIGHT_SLOW, TURN_SLOW_DEG, Action, wrap_deg)

#: The human-like layer's turn cap (400 deg/s, ufa/humanlike.py DEFAULT_MAX_TURN_DEG_S). A
#: discrete turn larger than this per step is downgraded by the layer, so a sweep is timed
#: with the largest turn the layer lets through.
_TURN_CAP_DEG_STEP = 400.0 * STEP_S

COACH_VERSION = "generic-coach-v2.3"

#: The rule ladder, highest priority first. Rule ids are stable; tests check them.
RULES: tuple[str, ...] = (
    "R0_DEAD_RESPAWN",        # not alive: press jump on alternate steps (respawn press)
    "R1_EMPTY_IN_FIGHT",      # enemy visible, magazine empty: reload, or switch when dry
    "R2_EVADE_LOW_HEALTH",    # low health, enemy visible, no ammunition at all: back off
    "R3_ENGAGE",              # enemy visible: aim macro; walk in when far, hold, back off when close
    "R3T_TRACK_LAST_SEEN",    # an enemy perceived moments ago is gone: turn toward where it was
    "R4_SEEK_HEALTH",         # low health, no enemy, a health item known: go to it
    "R5_TURN_TO_THREAT",      # hit, no enemy visible: turn to a listed attacker, else sweep to find it
    "R6_KEEP_LOADED",         # no enemy, magazine low or empty: reload or switch weapon
    "R6W_REVIEW_WEAPON",      # v2 (V2-3): no enemy: cycle the weapons held, keep the best by own record
    "R7_FOLLOW_OBJECTIVE",    # an objective event gave a position: go there
    "R8_COLLECT_ITEM",        # an available item known within range: go to it, press use
    "R9_EXPLORE",             # otherwise: go to the least visited nearby cell
)

DESIRES: tuple[str, ...] = ("survive", "engage", "keep_loaded", "collect", "explore",
                            "follow_objective")

#: Fixed parameters, in metres or control steps. Chosen once, before any measurement,
#: and identical for every game (no per game tuning).
PARAMS: dict[str, Any] = {
    "cell_m": 4.0,                 # explored-map cell (Stage 3 arcade used 4 m cells)
    "low_health_frac": 0.30,       # survive desire becomes urgent below this share of hp_max
    "approach_m": None,            # v2 (V2-1): never walk toward a perceived enemy (coach.py used 25 m)
    "backoff_m": 8.0,              # engage: back away while the enemy is nearer than this (v2, V2-2; was 3)
    "crouch_m": 10.0,              # engage: crouch while holding at this range or more (v2, V2-1)
    "item_gap_steps": 60,          # no new collect detour for 8 s after one ends (v2, V2-4)
    "strafe_seg": (4, 9),          # strafe segment length range, steps (reload and switch only)
    "threat_memory_steps": 15,     # a damage bearing is believed for 2 s
    "item_range_m": 8.0,           # collect only items within this distance (pass 2, was 20)
    "item_reach_m": 1.5,           # an item counts as reached inside this distance
    "use_m": 2.0,                  # press use within this distance (when use exists)
    "item_retry_steps": 900,       # an item abandoned or taken is not retried for 2 min (pass 2, was 150)
    "nav_timeout_steps": 60,       # a committed go-to intention times out after 8 s
    "stuck_window": 6,             # steps over which progress is measured
    "stuck_m": 0.25,               # moved less than this over the window: blocked
    "escape_steps": (2, 5),        # fast-turn steps of an escape manoeuvre
    "explore_ring": 3,             # frontier search radius, in cells (pass 2, was 2)
    "level_pitch_deg": 10.0,       # level the view when pitch is beyond this
    "keep_loaded_frac": 0.34,      # reload when the magazine is below this share of its max
    "dry_switch_every": 8,         # with no ammunition at all, switch weapon every 8th step
    "turn_fast_deg": 20.0,         # bearing error above which turns are fast
    "turn_slow_deg": 6.0,          # bearing error above which turns are slow
    "walk_max_err_deg": 60.0,      # pass 1 only: superseded by move-key selection (kept for the record)
    "scan_every": 32,              # v2 pass B (V2-5): 4 s between sweeps (coach.py 16)
    "sight_half_life": 300,        # V2-5: a sighting's weight halves every 40 s
    "watch_min_weight": 2.0,       # V2-5: a cell needs this weight to be watched
    "watch_range_m": 50.0,         # V2-5: only cells within this distance are watched
    "watch_min_m": 4.0,            # V2-5: and not cells this close
    "progress_m": 1.0,             # V2-6: a go-to must close this much distance ...
    "progress_steps": 12,          # V2-6: ... within this many steps (1.6 s), else it is dropped
    "weapon_eval_steps": 15,       # V2-3: engage steps before a weapon's damage per step is believed
    "weapon_better": 1.25,         # V2-3: switch only to a weapon this many times better
    "review_wait": 4,              # V2-3: steps to wait for a weapon change after one press
    "review_max_presses": 8,       # V2-3: a review never presses more than this
    "review_every": 600,           # V2-3: a quiet review at most this often without a pickup
    "track_steps": 15,             # pass 2: a perceived enemy's last position is followed for 2 s
}

ITEM_KEYS: tuple[str, ...] = ("items",)        # PROTOCOL A9 approved key only
HEALTH_WORDS: tuple[str, ...] = ("health", "medkit", "medi", "heal", "hp")


def _num(x: Any) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    v = float(x)
    return v if math.isfinite(v) else None


def _xyz(v: Any) -> tuple[float, float, float] | None:
    if isinstance(v, (list, tuple)) and len(v) == 3:
        vals = [_num(c) for c in v]
        if all(c is not None for c in vals):
            return (vals[0], vals[1], vals[2])            # type: ignore[return-value]
    return None


def item_available(row: Mapping[str, Any]) -> bool:
    """An ``extra.items`` row counts unless it is marked unavailable."""
    for k in ("available", "avail", "active", "up"):
        if row.get(k) is False:
            return False
    return True


def item_is_health(row: Mapping[str, Any]) -> bool:
    """True when the row's own kind, type, class or name says health. Generic words only."""
    for k in ("kind", "type", "class", "classname", "name", "item"):
        v = row.get(k)
        if isinstance(v, str) and any(w in v.lower() for w in HEALTH_WORDS):
            return True
    return False


def visible_enemies(obs: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Enemies the agent may perceive: ``perceived`` when present, else ``actors``, each
    filtered by alive, ``los`` True and ``hostile`` not False (the aim macro's predicate)."""
    if not obs:
        return []
    pool = obs.get("perceived")
    if pool is None:
        pool = obs.get("actors") or []
    out = []
    for a in pool:
        if not isinstance(a, dict) or _xyz(a.get("pos")) is None:
            continue
        if a.get("alive") is not True or a.get("los") is not True or a.get("hostile") is False:
            continue
        out.append(a)
    return out


def bearing(src: tuple[float, float, float], dst: tuple[float, float, float]) -> float:
    return math.degrees(math.atan2(dst[1] - src[1], dst[0] - src[0]))


def coach_fingerprint() -> str:
    """sha256 of this file: the coach evaluated is the coach shipped."""
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


class GenericCoachV2:
    """The generic BDI rule-ladder coach. A policy: ``reset(seed)`` and ``obs -> Action``."""

    name = "coach"

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0,
                 keep_trace: bool = False) -> None:
        self.params = dict(PARAMS)
        self.keep_trace = keep_trace
        self.configure(caps)
        self.reset(seed)

    # ------------------------------------------------------------------ setup
    def configure(self, caps: Mapping[str, Any] | None) -> "GenericCoachV2":
        caps = caps or {}
        upm = _num(caps.get("units_per_m"))
        self.upm = upm if upm and upm > 0 else 1.0
        acts = caps.get("actions") or {}
        self.can = {k: acts.get(k, True) is not False for k in
                    ("move", "turn", "pitch", "jump", "crouch", "reload", "use", "next_weapon", "aim")}
        # A full sweep takes 360 deg over the realised size of the largest turn the
        # layer lets through (capabilities()["humanlike"]["turn_deg"], else the contract's).
        td = (caps.get("humanlike") or {}).get("turn_deg") or {}
        fast = _num(td.get("fast")) or TURN_FAST_DEG
        slow = _num(td.get("slow")) or TURN_SLOW_DEG
        if fast <= _TURN_CAP_DEG_STEP + 1e-9:
            self.sweep_turn, size = "fast", fast
        else:
            self.sweep_turn, size = "slow", slow
        self.sweep_steps = max(1, math.ceil(360.0 / max(size, 1e-6)))
        return self

    def reset(self, seed: int | None = None) -> None:
        if seed is not None:
            self.seed = int(seed)
        self.rng = random.Random(self.seed * 7919 + 13)
        self.t = 0
        self.visits: dict[tuple[int, int], int] = {}
        self.blocked: dict[tuple[int, int], int] = {}        # cell -> penalty
        self.item_cooldown: dict[str, int] = {}              # item key -> step it may be retried
        self.pos_hist: list[tuple[float, float, float]] = []
        self.threat: dict[str, Any] | None = None            # {"bearing", "t"}
        self.objective: dict[str, Any] | None = None         # {"pos", "t"}
        self.mag_max: dict[str, int] = {}                    # weapon -> largest magazine seen
        self.intention: dict[str, Any] | None = None         # committed navigation intention
        self.escape_left = 0
        self.escape_dir = TURN_LEFT_FAST
        self.strafe_left = 0
        self.strafe_dir = MOVE_LEFT
        self.last_phase: Any = None
        self.last_score: Any = None
        self.b: dict[str, Any] = {}
        self.last_trace: dict[str, Any] = {}
        self.trace: list[dict[str, Any]] = []
        self.drops: dict[str, int] = {}
        self.item_mem: list[dict[str, Any]] = []
        self.sweep_left = 0                                  # steps left in the current sweep
        self.sweep_sign = 1                                  # +1 left, -1 right, alternates
        self.next_sweep_t = self.params["scan_every"]
        self.hit_unseen = False                              # hit this step with no enemy perceived
        self.last_seen: dict[str, Any] | None = None         # {"id", "pos", "t"} of a PERCEIVED enemy
        self.heading: float | None = None                    # last travel bearing
        self.next_item_t = 0                                 # v2 (V2-4): earliest next collect detour
        self.back_start: tuple[int, tuple[float, ...]] | None = None   # v2 (V2-2): (t, pos) backing began
        self.back_blocked_until = 0                          # v2 (V2-2): hold instead of backing until
        self.sightings: dict[tuple[int, int], tuple[float, int]] = {}   # V2-5: cell -> (weight, t)
        self.wstat: dict[str, dict[str, float]] = {}         # V2-3: weapon -> engage steps, damage
        self.prev_weapon: str | None = None
        self.review: dict[str, Any] | None = None            # V2-3: weapon review in progress
        self.review_pending = True                           # V2-3: review at the first quiet moment
        self.kit: set[str] | None = None                     # V2-3: weapons seen in this life's first review
        self.next_review_t = 0

    # ------------------------------------------------------------------ helpers
    def m(self, metres: float) -> float:
        """Metres to game units."""
        return metres * self.upm

    def cell(self, p: tuple[float, float, float]) -> tuple[int, int]:
        c = self.m(self.params["cell_m"])
        return (math.floor(p[0] / c), math.floor(p[1] / c))

    def cell_centre(self, c: tuple[int, int], z: float) -> tuple[float, float, float]:
        s = self.m(self.params["cell_m"])
        return ((c[0] + 0.5) * s, (c[1] + 0.5) * s, z)

    @staticmethod
    def item_key(row: Mapping[str, Any], p: tuple[float, float, float]) -> str:
        rid = row.get("id")
        if rid is not None:
            return f"id:{rid}"
        return f"pos:{round(p[0], 1)},{round(p[1], 1)},{round(p[2], 1)}"

    # ------------------------------------------------------------------ perceive (mutates)
    def perceive(self, obs: Mapping[str, Any] | None) -> dict[str, Any]:
        obs = obs or {}
        s = obs.get("self") or {}
        extra = obs.get("extra") if isinstance(obs.get("extra"), dict) else {}
        pos = _xyz(s.get("pos")) or (0.0, 0.0, 0.0)
        hp, hp_max = _num(s.get("hp")), _num(s.get("hp_max"))
        hp_frac = (hp / hp_max) if (hp is not None and hp_max) else (hp / 100.0 if hp is not None else None)
        weapon = s.get("weapon") if isinstance(s.get("weapon"), str) else None
        mag = s.get("ammo_mag") if isinstance(s.get("ammo_mag"), int) else None
        res = s.get("ammo_reserve") if isinstance(s.get("ammo_reserve"), int) else None
        wkey = weapon or "?"
        if mag is not None and mag > self.mag_max.get(wkey, 0):
            self.mag_max[wkey] = mag
        alive = s.get("alive") is not False

        if alive:
            c = self.cell(pos)
            self.visits[c] = self.visits.get(c, 0) + 1
            self.pos_hist.append(pos)
            if len(self.pos_hist) > self.params["stuck_window"] + 1:
                self.pos_hist.pop(0)
        else:
            self.pos_hist.clear()

        enemies = visible_enemies(obs)
        nearest = None
        for a in enemies:
            ap = _xyz(a["pos"])
            d = math.dist(pos, ap)                            # type: ignore[arg-type]
            key = (d, str(a.get("id")))
            if nearest is None or key < nearest[0]:
                nearest = (key, a, d)

        # v2 contract correction (COACH-V2-DIAGNOSIS.md section 2): the attacker named by a
        # damage_taken event is NOT looked up in the authoritative actors list. A hit with no
        # perceived enemy starts a sweep instead. ``self.threat`` therefore stays None.
        hit = False
        for e in obs.get("events") or []:
            if not isinstance(e, dict):
                continue
            et = e.get("type")
            if et == "damage_taken":
                if e.get("source") != "self":                # own splash is not a threat
                    hit = True
            elif et == "damage_dealt" and e.get("source") == "self":
                # V2-3: own damage is credited to the weapon held when the step was chosen
                w = self.prev_weapon or "?"
                st = self.wstat.setdefault(w, {"eng": 0, "dmg": 0.0})
                st["dmg"] += float(_num(e.get("amount")) or 0.0)
            elif et == "pickup" and e.get("source") == "self":
                self.review_pending = True                     # V2-3: something new may be held
            elif et == "kill" and e.get("source") == "self":
                if self.last_seen is not None and str(e.get("target")) == str(self.last_seen["id"]):
                    self.last_seen = None
            elif et == "objective":
                det = e.get("detail")
                op = _xyz(det.get("pos")) if isinstance(det, dict) else None
                if op is not None:
                    self.objective = {"pos": op, "t": self.t}
            elif et in ("death", "respawn", "round_start", "level_change"):
                self.review = None
                self.review_pending = True                     # V2-3: a new life, a new kit
                self.kit = None
                self.intention = None
                self.threat = None
                self.last_seen = None
                self.sweep_left = 0
        phase = extra.get("phase")
        phase_changed = self.last_phase is not None and phase != self.last_phase
        self.last_phase = phase
        score = extra.get("score")
        self.last_score = score

        # The item list is a persistent belief: an adapter that lists items only on some
        # observations (for example the reset observation) is remembered until the next list.
        listed = None
        for key in ITEM_KEYS:
            rows = extra.get(key)
            if not isinstance(rows, list):
                continue
            listed = [] if listed is None else listed
            for r in rows:
                if not isinstance(r, dict) or not item_available(r):
                    continue
                p = _xyz(r.get("pos"))
                if p is None:
                    continue
                listed.append({"key": self.item_key(r, p), "pos": p, "health": item_is_health(r)})
        if listed is not None:
            self.item_mem = listed
        items = [{**i, "dist": math.dist(pos, i["pos"])} for i in self.item_mem]
        items.sort(key=lambda i: (i["dist"], i["key"]))

        if nearest is not None and alive:
            self.last_seen = {"id": nearest[1].get("id"), "pos": _xyz(nearest[1]["pos"]), "t": self.t}
            # V2-5: remember where PERCEIVED enemies appear (a lane a player learns to watch)
            sc = self.cell(_xyz(nearest[1]["pos"]))           # type: ignore[arg-type]
            w0, t0 = self.sightings.get(sc, (0.0, self.t))
            self.sightings[sc] = (self._decay(w0, t0) + 1.0, self.t)
        self.prev_weapon = weapon
        watch = self._watch_bearing(pos) if alive else None
        self.hit_unseen = bool(hit and alive and nearest is None)
        track_live = (self.last_seen is not None and nearest is None
                      and self.t - self.last_seen["t"] <= self.params["track_steps"])
        threat_live = (self.threat is not None
                       and self.t - self.threat["t"] <= self.params["threat_memory_steps"])
        mmax = self.mag_max.get(wkey, 0)
        self.b = {
            "t": self.t, "pos": [round(v, 3) for v in pos], "yaw": _num(s.get("yaw_deg")) or 0.0,
            "pitch": _num(s.get("pitch_deg")) or 0.0, "alive": alive,
            "hp": hp, "hp_frac": None if hp_frac is None else round(hp_frac, 3),
            "low_health": hp_frac is not None and hp_frac < self.params["low_health_frac"],
            "armor": _num(s.get("armor")), "weapon": weapon, "mag": mag, "reserve": res,
            "mag_max": mmax, "armed": extra.get("armed") if isinstance(extra.get("armed"), bool) else None,
            "reload_active": extra.get("reload_active") is True,
            "enemies_visible": len(enemies),
            "enemy": None if nearest is None else {"id": nearest[1].get("id"),
                                                   "dist_m": round(nearest[2] / self.upm, 2),
                                                   "pos": list(_xyz(nearest[1]["pos"]))},  # type: ignore[arg-type]
            "threat_bearing": round(self.threat["bearing"], 1) if threat_live else None,
            "hit_unseen": self.hit_unseen,
            "last_seen": ([round(v, 2) for v in self.last_seen["pos"]] if track_live else None),
            "sweeping": self.sweep_left > 0,
            "objective": None if self.objective is None else [round(v, 2) for v in self.objective["pos"]],
            "phase": phase if isinstance(phase, (int, float, str)) or phase is None else str(phase),
            "phase_changed": phase_changed, "score": score if isinstance(score, (int, float)) else None,
            "items_known": len(items),
            "cells_visited": len(self.visits),
            "stuck": self._stuck(),
            "watch_bearing": None if watch is None else round(watch, 1),
            "weapon_values": {k: (None if v["eng"] < self.params["weapon_eval_steps"] else
                                  round(v["dmg"] / v["eng"], 3)) for k, v in sorted(self.wstat.items())},
            "reviewing_weapon": self.review is not None,
        }
        self._items = items
        return self.b

    def _stuck(self) -> bool:
        w = self.params["stuck_window"]
        if len(self.pos_hist) <= w:
            return False
        a, b = self.pos_hist[0], self.pos_hist[-1]
        return math.hypot(b[0] - a[0], b[1] - a[1]) < self.m(self.params["stuck_m"])

    # ------------------------------------------------------------------ queries (pure)
    def beliefs(self) -> dict[str, Any]:
        return dict(self.b)

    def desires(self) -> list[str]:
        """Desires active under the current beliefs (a pure query, for the trace)."""
        b, d = self.b, []
        if b.get("low_health") or not b.get("alive", True):
            d.append("survive")
        if b.get("enemies_visible"):
            d.append("engage")
        if b.get("mag") is not None and (b["mag"] == 0 or
                                         (b.get("mag_max") and b["mag"] < b["mag_max"] * self.params["keep_loaded_frac"])):
            d.append("keep_loaded")
        if b.get("items_known"):
            d.append("collect")
        if b.get("objective") is not None:
            d.append("follow_objective")
        d.append("explore")
        return d

    def explain(self) -> str:
        """The rule id that fired on the last step."""
        return self.last_trace.get("rule", "")

    # ------------------------------------------------------------------ steering
    def _turn_toward(self, target_bearing: float) -> tuple[int, float]:
        err = wrap_deg(target_bearing - self.b["yaw"])
        if abs(err) > self.params["turn_fast_deg"]:
            return (TURN_LEFT_FAST if err > 0 else TURN_RIGHT_FAST), err
        if abs(err) > self.params["turn_slow_deg"]:
            return (TURN_LEFT_SLOW if err > 0 else TURN_RIGHT_SLOW), err
        return TURN_NONE, err

    def _level_pitch(self) -> int:
        p = self.b["pitch"]
        if p > self.params["level_pitch_deg"]:
            return PITCH_DOWN
        if p < -self.params["level_pitch_deg"]:
            return PITCH_UP
        return PITCH_NONE

    def _move_key(self, travel_bearing: float) -> int:
        """The move key whose direction lies closest to ``travel_bearing`` (left = yaw + 90)."""
        rel = wrap_deg(travel_bearing - self.b["yaw"])
        if abs(rel) <= 45.0:
            return MOVE_FORWARD
        if 45.0 < rel <= 135.0:
            return MOVE_LEFT
        if -135.0 <= rel < -45.0:
            return MOVE_RIGHT
        return MOVE_BACK

    def _sweep_turn(self) -> int:
        if self.sweep_turn == "fast":
            return TURN_LEFT_FAST if self.sweep_sign > 0 else TURN_RIGHT_FAST
        return TURN_LEFT_SLOW if self.sweep_sign > 0 else TURN_RIGHT_SLOW

    def _start_sweep(self) -> None:
        self.sweep_left = self.sweep_steps
        self.sweep_sign = -self.sweep_sign
        self.next_sweep_t = self.t + self.sweep_steps + self.params["scan_every"]

    def _decay(self, w: float, t0: int) -> float:
        return w * 0.5 ** ((self.t - t0) / self.params["sight_half_life"])

    def _watch_bearing(self, pos: tuple[float, float, float]) -> float | None:
        """V2-5: bearing of the heaviest remembered sighting cell in watch range, else None.
        Built only from enemies the coach itself perceived."""
        p, best = self.params, None
        for c, (w0, t0) in self.sightings.items():
            w = self._decay(w0, t0)
            if w < p["watch_min_weight"]:
                continue
            centre = self.cell_centre(c, pos[2])
            d = math.hypot(centre[0] - pos[0], centre[1] - pos[1])
            if d < self.m(p["watch_min_m"]) or d > self.m(p["watch_range_m"]):
                continue
            key = (-round(w, 6), round(d, 6), c)
            if best is None or key < best[0]:
                best = (key, bearing(pos, centre))
        return None if best is None else best[1]

    def _wvalue(self, w: str | None) -> float | None:
        st = self.wstat.get(w or "?")
        if not st or st["eng"] < self.params["weapon_eval_steps"]:
            return None
        return st["dmg"] / st["eng"]

    def _view(self, face_bearing: float | None) -> int:
        """The view's turn this step: continue or start a periodic sweep, else face the
        watched lane (V2-5) when there is one, else the bearing."""
        if self.sweep_left <= 0 and self.b.get("watch_bearing") is not None and self.t < self.next_sweep_t:
            face_bearing = self.b["watch_bearing"]
        if self.sweep_left <= 0 and self.t >= self.next_sweep_t and self.can["turn"]:
            self._start_sweep()
        if self.sweep_left > 0:
            self.sweep_left -= 1
            return self._sweep_turn()
        if face_bearing is None:
            return TURN_NONE
        return self._turn_toward(face_bearing)[0]

    def _go_to(self, p: tuple[float, float, float]) -> dict[str, int]:
        me = tuple(self.b["pos"])
        tb = bearing(me, p)                                     # type: ignore[arg-type]
        self.heading = tb
        turn = self._view(tb)
        return {"move": self._move_key(tb), "turn": turn, "pitch": self._level_pitch()}

    def _back_blocked(self) -> bool:
        """V2-2: True while backing away is blocked. Backing that moved less than ``stuck_m``
        over ``stuck_window`` steps is blocked for ``track_steps`` steps; the coach holds."""
        p, me = self.params, tuple(self.b["pos"])
        if self.t < self.back_blocked_until:
            return True
        if self.back_start is None or self.t - self.back_start[0] > p["stuck_window"] + 1:
            self.back_start = (self.t, me)
            return False
        t0, p0 = self.back_start
        if self.t - t0 >= p["stuck_window"]:
            if math.hypot(me[0] - p0[0], me[1] - p0[1]) < self.m(p["stuck_m"]):
                self.back_blocked_until = self.t + p["track_steps"]
                self.back_start = None
                return True
            self.back_start = (self.t, me)
        return False

    def _escape(self) -> dict[str, int] | None:
        """A committed escape manoeuvre when blocked: fast turns, one jump on its first step."""
        if self.escape_left > 0:
            self.escape_left -= 1
            return {"move": MOVE_FORWARD, "turn": self.escape_dir, "pitch": self._level_pitch()}
        if self.b.get("stuck"):
            lo, hi = self.params["escape_steps"]
            self.escape_left = self.rng.randint(lo, hi) - 1
            self.escape_dir = TURN_LEFT_FAST if self.rng.random() < 0.5 else TURN_RIGHT_FAST
            self.pos_hist.clear()
            return {"move": MOVE_FORWARD, "turn": self.escape_dir, "pitch": self._level_pitch(),
                    "jump": 1 if self.can["jump"] else 0}
        return None

    # ------------------------------------------------------------------ intentions
    def _drop(self, reason: str) -> None:
        if self.intention is not None:
            self.drops[reason] = self.drops.get(reason, 0) + 1
            if self.intention.get("kind") == "item":
                self.item_cooldown[self.intention["key"]] = self.t + self.params["item_retry_steps"]
                self.next_item_t = self.t + self.params["item_gap_steps"]
            if self.intention.get("kind") == "explore" and reason in ("timeout", "blocked", "no_progress"):
                c = tuple(self.intention["cell"])
                self.blocked[c] = self.blocked.get(c, 0) + 3     # type: ignore[index]
        self.intention = None

    def _commit(self, kind: str, pos: tuple[float, float, float], **kw: Any) -> None:
        self.intention = {"kind": kind, "pos": pos, "since": self.t, **kw}

    def _intention_status(self) -> str | None:
        """None while the committed intention should continue, else a drop reason."""
        it = self.intention
        if it is None:
            return "none"
        me = tuple(self.b["pos"])
        if self.t - it["since"] > self.params["nav_timeout_steps"]:
            return "timeout"
        # V2-6: a go-to that has not closed its distance by progress_m over progress_steps
        # is abandoned as no_progress (an explore cell is then penalised like a blocked one)
        d = math.hypot(it["pos"][0] - me[0], it["pos"][1] - me[1])
        if "best_d" not in it or d < it["best_d"] - self.m(self.params["progress_m"]):
            it["best_d"], it["best_t"] = d, self.t
        elif self.t - it["best_t"] > self.params["progress_steps"]:
            return "no_progress"
        if it["kind"] == "item":
            if not any(i["key"] == it["key"] for i in self._items):
                return "item_gone"
            if math.hypot(it["pos"][0] - me[0], it["pos"][1] - me[1]) <= self.m(self.params["item_reach_m"]):
                return "reached"
        else:
            reach = self.m(self.params["cell_m"]) * 0.5 if it["kind"] == "explore" else self.m(self.params["item_reach_m"])
            if math.hypot(it["pos"][0] - me[0], it["pos"][1] - me[1]) <= reach:
                return "reached"
        return None

    def _pick_frontier(self) -> tuple[tuple[int, int], tuple[float, float, float]]:
        me = tuple(self.b["pos"])
        here = self.cell(me)                                    # type: ignore[arg-type]
        r = self.params["explore_ring"]
        best = None
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if dx == 0 and dy == 0:
                    continue
                c = (here[0] + dx, here[1] + dy)
                centre = self.cell_centre(c, me[2])
                ref = self.heading if self.heading is not None else self.b["yaw"]
                err = abs(wrap_deg(bearing(me, centre) - ref))  # type: ignore[arg-type]
                # pass 2: unvisited first, then roughly ahead, then FARTHER (longer legs)
                score = (self.visits.get(c, 0) + self.blocked.get(c, 0), round(err / 90.0),
                         -round(math.hypot(dx, dy)), self.rng.random())
                if best is None or score < best[0]:
                    best = (score, c, centre)
        return best[1], best[2]                                 # type: ignore[index]

    # ------------------------------------------------------------------ the rule ladder
    def __call__(self, obs: Mapping[str, Any] | None) -> Action:
        return self.act(obs)

    def act(self, obs: Mapping[str, Any] | None) -> Action:
        self.perceive(obs)
        b, p = self.b, self.params
        rule, intention, kw = self._decide()
        if rule == "R3_ENGAGE":                                # V2-3: own engagement time per weapon
            st = self.wstat.setdefault(b["weapon"] or "?", {"eng": 0, "dmg": 0.0})
            st["eng"] += 1
        if rule in ("R3_ENGAGE", "R1_EMPTY_IN_FIGHT", "R2_EVADE_LOW_HEALTH") and self.review is not None:
            self.review = None                                 # V2-3: an enemy ends a review
            self.review_pending = True
        a = Action(**{k: v for k, v in kw.items() if k in ("move", "turn", "pitch", "fire", "jump",
                                                            "crouch", "reload", "use", "next_weapon", "aim")})
        self.last_trace = {"t": self.t, "rule": rule, "intention": intention,
                           "desires": self.desires(), "beliefs": dict(b),
                           "committed": None if self.intention is None else
                           {"kind": self.intention["kind"], "since": self.intention["since"],
                            "pos": [round(v, 2) for v in self.intention["pos"]]},
                           "action": a.to_dict()}
        if self.keep_trace:
            self.trace.append(self.last_trace)
        self.t += 1
        return a

    def _decide(self) -> tuple[str, str, dict[str, int]]:
        b, p = self.b, self.params
        mag, res = b["mag"], b["reserve"]
        dry = mag == 0 and res in (0, None)

        # R0 dead: the respawn press, as a player presses
        if not b["alive"]:
            self.intention = None
            return "R0_DEAD_RESPAWN", "respawn", {"jump": int(self.t % 2 == 0 and self.can["jump"])}

        enemy = b["enemy"]
        if enemy is not None:
            self._drop("preempted_by_enemy") if self.intention is not None else None
            # R1 empty magazine in a fight
            if mag == 0:
                if res not in (0, None) and self.can["reload"] and not b["reload_active"]:
                    return "R1_EMPTY_IN_FIGHT", "reload", {"aim": 1, "reload": 1, **self._strafe()}
                if dry and self.can["next_weapon"]:
                    nw = int(self.t % p["dry_switch_every"] == 0)
                    if b["low_health"]:
                        return "R2_EVADE_LOW_HEALTH", "evade", {"move": MOVE_BACK, "next_weapon": nw,
                                                                 "turn": TURN_NONE}
                    return "R1_EMPTY_IN_FIGHT", "switch_weapon", {"aim": 1, "next_weapon": nw, **self._strafe()}
            # R3 engage: the macro turns and decides the trigger. v2: never walk in (V2-1);
            # back straight away while the enemy is nearer than backoff_m unless blocked
            # (V2-2); otherwise hold still, crouched at crouch_m or more (V2-1).
            self.sweep_left = 0
            crouch = 0
            if enemy["dist_m"] < p["backoff_m"] and not self._back_blocked():
                mv = MOVE_BACK
            else:
                self.back_start = None
                mv = MOVE_NONE
                if enemy["dist_m"] >= p["crouch_m"] and self.can["crouch"]:
                    crouch = 1
            # V2-3: a weapon that has done no damage over its evaluation is swapped while
            # aiming, when the coach has seen another weapon do damage
            nw = 0
            cur = self._wvalue(b["weapon"])
            if (cur == 0.0 and self.can["next_weapon"] and self.t % p["review_wait"] == 0
                    and any((self._wvalue(w) or 0.0) > 0.0 for w in self.wstat)):
                nw = 1
            return "R3_ENGAGE", "engage", {"aim": 1, "move": mv, "crouch": crouch, "next_weapon": nw}

        self.strafe_left = 0
        esc = self._escape()

        # R3T an enemy perceived moments ago is gone: turn toward its last perceived position
        if b["last_seen"] is not None:
            self.sweep_left = 0
            ls = self.last_seen["pos"]                          # type: ignore[index]
            turn, _ = self._turn_toward(bearing(tuple(b["pos"]), ls))   # type: ignore[arg-type]
            # V2-7: keep travelling on the committed go-to while looking (view and travel
            # are decoupled), instead of standing still
            kind = None if self.intention is None else self.intention.get("kind")
            if kind is None or kind == "explore":
                mv = (esc or self._explore_action())["move"]
            elif self._intention_status() is None:
                mv = self._move_key(bearing(tuple(b["pos"]), self.intention["pos"]))   # type: ignore[index, arg-type]
            else:
                mv = MOVE_NONE
            self.sweep_left = 0
            return "R3T_TRACK_LAST_SEEN", "track", {"turn": turn, "move": mv,
                                                    "pitch": self._level_pitch()}

        # R4 low health: go to a known health item
        if b["low_health"]:
            h = [i for i in self._items if i["health"] and self.item_cooldown.get(i["key"], -1) <= self.t]
            if h:
                if self.intention is None or self.intention.get("key") != h[0]["key"]:
                    self._drop("preempted_by_health")
                    self._commit("item", h[0]["pos"], key=h[0]["key"])
                status = self._intention_status()
                if status is None:
                    act = esc or self._go_to(self.intention["pos"])
                    return "R4_SEEK_HEALTH", "seek_health", {**act, **self._use_near(h[0])}
                self._drop(status)

        # R5 turn toward a recent attacker that is not visible; with no listed attacker, a
        # hit starts a sweep to find it (pass 2, diagnosis finding 2)
        if b["threat_bearing"] is not None:
            turn, err = self._turn_toward(b["threat_bearing"])
            if turn != TURN_NONE:
                self.sweep_left = 0
                return "R5_TURN_TO_THREAT", "face_threat", {"turn": turn, "move": MOVE_NONE,
                                                            "pitch": self._level_pitch()}
        if b["hit_unseen"] and self.sweep_left <= 0 and self.can["turn"]:
            self._start_sweep()
            self.sweep_left -= 1
            mv = (self._move_key(bearing(tuple(b["pos"]), self.intention["pos"]))   # type: ignore[arg-type]
                  if self.intention is not None else MOVE_NONE)
            return "R5_TURN_TO_THREAT", "search", {"turn": self._sweep_turn(), "move": mv,
                                                   "pitch": self._level_pitch()}

        # R6 keep the weapon loaded
        if mag is not None:
            if mag == 0 and res not in (0, None) and self.can["reload"] and not b["reload_active"]:
                return "R6_KEEP_LOADED", "reload", {**(esc or {}), "reload": 1}
            if dry and self.can["next_weapon"] and self.t % p["dry_switch_every"] == 0:
                return "R6_KEEP_LOADED", "switch_weapon", {**(esc or self._explore_action()), "next_weapon": 1}
            mm = b["mag_max"]
            if (mm and 0 < mag < mm * p["keep_loaded_frac"] and res not in (0, None)
                    and self.can["reload"] and not b["reload_active"] and self.t % 4 == 0):
                return "R6_KEEP_LOADED", "reload", {**(esc or {}), "reload": 1}

        # R6W review the weapons held (V2-3): after an own pickup, at a new life's first quiet
        # moment, and at most every review_every steps; never with an enemy perceived
        if self.can["next_weapon"] and b["weapon"] is not None and not b["low_health"]:
            r = self._review_step()
            if r is not None:
                return "R6W_REVIEW_WEAPON", "review_weapon", {**(esc or self._explore_action()), **r}

        # R7 follow the game's own objective event
        if b["objective"] is not None:
            op = self.objective["pos"]                          # type: ignore[index]
            if self.intention is None or self.intention.get("kind") != "objective" or self.intention["pos"] != op:
                self._drop("preempted_by_objective") if self.intention is not None else None
                self._commit("objective", op)
            status = self._intention_status()
            if status is None:
                return "R7_FOLLOW_OBJECTIVE", "go_objective", esc or self._go_to(op)
            self._drop(status)
            self.objective = None

        # R8 collect a known item within range
        cands = [i for i in self._items if i["dist"] <= self.m(p["item_range_m"])
                 and self.item_cooldown.get(i["key"], -1) <= self.t]
        if self.intention is not None and self.intention.get("kind") == "item":
            status = self._intention_status()
            if status is None:
                tgt = next((i for i in self._items if i["key"] == self.intention["key"]), None)
                return "R8_COLLECT_ITEM", "collect", {**(esc or self._go_to(self.intention["pos"])),
                                                      **self._use_near(tgt)}
            self._drop(status)
        if (cands and (self.intention is None or self.intention.get("kind") == "explore")
                and self.t >= self.next_item_t):              # v2 (V2-4): one detour, then a gap
            self._drop("preempted_by_item") if self.intention is not None else None
            self._commit("item", cands[0]["pos"], key=cands[0]["key"])
            return "R8_COLLECT_ITEM", "collect", {**(esc or self._go_to(cands[0]["pos"])),
                                                  **self._use_near(cands[0])}

        # R9 explore
        return "R9_EXPLORE", "explore", esc or self._explore_action()

    def _review_step(self) -> dict[str, int] | None:
        """One step of the weapon review state machine, or None when no review runs."""
        p, w = self.params, self.b["weapon"]
        rv = self.review
        if rv is None:
            if not (self.review_pending or self.t >= self.next_review_t):
                return None
            self.review_pending = False
            self.next_review_t = self.t + p["review_every"]
            self.review = rv = {"phase": "cycle", "start": w, "seen": [w], "last": w, "waited": 0,
                                "presses": 0, "target": None}
            rv["presses"] += 1
            return {"next_weapon": 1}
        if w != rv["last"]:                                    # the press took effect
            rv["last"], rv["waited"] = w, 0
            if rv["phase"] == "cycle" and w not in rv["seen"]:
                rv["seen"].append(w)
        else:
            rv["waited"] += 1
            if rv["waited"] < p["review_wait"]:
                return {}
            rv["waited"] = 0
        if rv["phase"] == "cycle":
            back = w == rv["start"] and rv["presses"] > 0 and rv["waited"] == 0
            if back or rv["presses"] >= p["review_max_presses"]:
                rv["target"] = self._choose_weapon(rv["seen"], rv["start"])
                rv["phase"] = "select"
            else:
                rv["presses"] += 1
                return {"next_weapon": 1}
        if rv["phase"] == "select":
            if w == rv["target"] or rv["presses"] >= 2 * p["review_max_presses"]:
                self.review = None
                return None
            rv["presses"] += 1
            return {"next_weapon": 1}
        self.review = None
        return None

    def _choose_weapon(self, seen: list[str], start: str) -> str:
        """V2-3: keep the start weapon unless (a) a weapon absent from this life's first
        review appeared (a pickup) and has no bad record, or (b) a weapon's own damage per
        engage step beats the start weapon's by ``weapon_better``. Only own experience counts."""
        first = self.kit is None
        if first:
            self.kit = set(seen)
        new = [] if first else [x for x in seen if x not in self.kit]
        self.kit |= set(seen)
        for x in new:
            v = self._wvalue(x)
            if v is None or v > 0.0:
                return x
        best, bv = start, self._wvalue(start)
        for x in seen:
            v = self._wvalue(x)
            if v is None or x == start:
                continue
            if bv is None or v > bv * self.params["weapon_better"]:
                if bv is None and v <= 0.0:
                    continue
                best, bv = x, v
        return best

    def _explore_action(self) -> dict[str, int]:
        if self.intention is not None and self.intention.get("kind") == "explore":
            status = self._intention_status()
            if status is not None:
                self._drop(status)
            elif self.b.get("stuck"):
                self._drop("blocked")
        if self.intention is None:
            c, centre = self._pick_frontier()
            self._commit("explore", centre, cell=list(c))
        return self._go_to(self.intention["pos"])               # type: ignore[index]

    def _strafe(self) -> dict[str, int]:
        if self.strafe_left <= 0:
            lo, hi = self.params["strafe_seg"]
            self.strafe_left = self.rng.randint(lo, hi)
            self.strafe_dir = MOVE_LEFT if self.rng.random() < 0.5 else MOVE_RIGHT
        self.strafe_left -= 1
        return {"move": self.strafe_dir}

    def _use_near(self, item: Mapping[str, Any] | None) -> dict[str, int]:
        if not item or not self.can["use"]:
            return {}
        me = tuple(self.b["pos"])
        p = item["pos"]
        if math.hypot(p[0] - me[0], p[1] - me[1]) <= self.m(self.params["use_m"]) and self.t % 2 == 0:
            return {"use": 1}
        return {}
