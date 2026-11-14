"""The generic coach, version 3: ``GenericCoachV2`` with the weapon pack and the explorer repair.

A NEW file next to ``coach_v2.py``, which stays as shipped. ``GenericCoachV3`` subclasses
``GenericCoachV2`` and reuses its perception, steering, view, item and trace code. Every
change answers a cause id of ``docs/fps-expansion/coach-review-2026-11-14/SYNTHESIS.md``
and is recorded in ``docs/fps-expansion/coach-v3/COACH-V3-RECORD.md``.

Still ONE generic coach. No game name and no per game branch appears below. Every fact
about a game arrives through the contract (the observation, the events and
``capabilities()``). The coach stays blind to planted bugs: it reads no gate or oracle field.

WEAPONS AND AMMUNITION (synthesis fix 2, causes C1 to C4 and C10)
  * W1 (C2)  a null reserve means UNKNOWN, not empty. An empty magazine is reloaded unless
             the reserve is reported as exactly 0.
  * W2 (C3)  with no magazine count the reserve is the rounds in hand. A weapon with rounds
             0 and nothing to reload from is dry. A weapon with no count at all is never
             called empty.
  * W3 (C4)  a reload press is sent alone on its step, at most every ``reload_wait`` steps,
             and gives up after ``reload_give_up`` presses that did not raise the magazine.
             The weapon is then dry for this life. Nothing switches weapon while a reload
             runs or is still worth trying.
  * W4 (C1)  the weapon in hand at the start of a life is the PREFERRED weapon. No review
             runs at life start. One baseline review per episode runs only after
             ``review_quiet`` steps with no enemy and no hit. A review after a pickup runs
             only when the pickup may be a weapon. A review waits ``switch_wait`` steps for
             a switch to land. An enemy that interrupts a review aborts it and rule
             R6S_RESTORE_WEAPON presses back to the preferred weapon.
  * W5 (C4)  no dead end rules. A dry weapon starts one search of the weapons held. With
             nothing loaded the coach does not aim an empty gun. It walks to a known
             ammunition or weapon item, otherwise it breaks contact and keeps travelling
             (rule R2A_NO_AMMO). An unarmed body never aims, presses next weapon to equip
             and walks to a known item (rule R2U_UNARMED).
  * W6 (C4)  reload, next weapon and use are each sent on a CLEAN step (no move, no aim),
             because some adapters take one command per step and drop the verb.
  * W7 (C10) while dead the respawn press rotates jump, fire and use.

EXPLORER (synthesis fix 3, causes C5 and C6)
  * E1  a visit is counted once per ENTRY into a cell, not once per step stood in it.
  * E2  the map is a graph: cells stood in, the cell to cell moves that worked (links) and
        the moves that failed (``edge_fail``). A frontier is an unvisited cell next to a
        cell stood in. The coach picks the nearest frontier over the WHOLE remembered map
        (breadth first over links) and walks there through cells it has already walked.
        A cell that failed ``cell_fail_max`` times is unreachable for the episode.
  * E3  stuck is judged by progress ALONG THE COMMANDED BEARING, so sliding along a wall
        counts as stuck. The explore target is dropped on the stuck step itself (v2's
        blocked drop could never fire) and the coach slides sideways instead of turning,
        jumping only on a repeated block.
  * E4  hazard memory. Damage and deaths that the game labels as environment, and deaths
        with no attacker after a fall, are NOT a threat to look for. They mark lethal cells.
        A death at full health with no attacker and no enemy in view is only suspected. A
        second one within a cell of the first marks the place. Lethal cells are never a frontier,
        never routed through and never stepped into. After such evidence the coach backs
        away from an enemy only onto ground it has stood on.
  * E5  per life handling. A death, respawn or teleport breaks the link chain, clears the
        stuck history and the slide, and resets the per life weapon memory. The map memory
        (visits, links, failures, hazards) stays for the episode.
  * E6  an optional NAVIGATION HINT (``nav_hint``, see ``NavHint``). When present the
        explorer skips cells the hint calls not walkable and follows the hint's route.
        When absent (the default) nothing changes. No reader is implemented here.

NOT CHANGED (later rounds): the engage rule's hold (C7), awareness and sweeps (C8), the
item rules beyond the empty and unarmed cases (C9), scale estimation (I4), the aim macro.

TRACE.  ``last_trace`` keeps every v2 field and adds ``"v3"``: the weapon beliefs, the
explorer beliefs, the reason the rule fired (``why``) and what was dropped this step.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import deque
from pathlib import Path
from typing import Any, Mapping, Protocol

from ..contract import (MOVE_BACK, MOVE_FORWARD, MOVE_LEFT, MOVE_NONE, MOVE_RIGHT, TURN_NONE,
                        Action, wrap_deg)
from . import coach_v2 as V2
from .coach_v2 import GenericCoachV2, _xyz, bearing

COACH_VERSION = "generic-coach-v3.0"

#: v2's ladder plus the four v3 rules. Rule ids of v2 keep their meaning.
RULES: tuple[str, ...] = (
    "R0_DEAD_RESPAWN",        # not alive: rotate jump, fire and use (W7)
    "R2H_LEAVE_HAZARD",       # v3 (E4): repeated environment damage: walk back to safe ground
    "R1_EMPTY_IN_FIGHT",      # enemy visible, magazine empty: reload, or search the weapons held
    "R2_EVADE_LOW_HEALTH",    # low health, enemy visible, weapon dry: back off while searching
    "R2U_UNARMED",            # v3 (W5): no weapon in hand: equip, go to an item, never aim
    "R2A_NO_AMMO",            # v3 (W5): nothing loaded: fetch ammunition or break contact
    "R3_ENGAGE",              # enemy visible: aim macro, hold, back off when close (as v2)
    "R3T_TRACK_LAST_SEEN",
    "R4_SEEK_HEALTH",
    "R5_TURN_TO_THREAT",
    "R6_KEEP_LOADED",         # no enemy: reload (clean step), or search the weapons when dry
    "R6S_RESTORE_WEAPON",     # v3 (W4): the preferred weapon is not in hand: press back to it
    "R6W_REVIEW_WEAPON",      # baseline once per episode when quiet, or after a weapon pickup
    "R7_FOLLOW_OBJECTIVE",
    "R8_COLLECT_ITEM",
    "R9_EXPLORE",             # nearest frontier over the remembered map (E2)
)

#: v3 parameters, added to v2's ``PARAMS``. Fixed, identical for every game.
PARAMS_V3: dict[str, Any] = {
    "reload_wait": 5,              # W3: steps between reload presses on one weapon
    "reload_give_up": 6,           # W3: presses with no magazine rise before the weapon is dry
    "switch_wait": 12,             # W4: steps to wait for a weapon switch to land (1.6 s)
    "review_max_presses": 12,      # W4: a review cycle never presses more than this (v2: 8)
    "review_quiet": 40,            # W4: steps with no enemy and no hit before the baseline review
    "pickup_review_quiet": 8,      # W4: the same, before a review after a pickup
    "pickup_review_gap": 150,      # W4: an unlabelled pickup starts a review at most this often
    "equip_every": 8,              # W5: unarmed: one next weapon press every 8th step
    "equip_max_presses": 12,       # W5: unarmed: presses before waiting for a pickup
    "dry_search_gap": 60,          # W5: a failed search of the weapons is not repeated sooner
    "explore_progress_steps": 8,   # E3: an explore leg must close progress_m within this
    "cell_fail_max": 2,            # E2: failures before a cell is unreachable for the episode
    "slide_steps": 3,              # E3: sideways steps after a blocked leg
    "hard_stuck_steps": 30,        # E3: commanded moves with no displacement at all
    "fall_step_m": 0.5,            # E4: a drop of more than this per step is falling
    "fall_m": 3.0,                 # E4: a fall of at least this before a death is a pit
    "hazard_trail_steps": 8,       # E4: steps before an environment death that are marked
    "hazard_hits": 2,              # E4: environment hits ...
    "hazard_window": 8,            # E4: ... within this many steps mean lethal ground here
    "hazard_ttl": 300,             # E4: a cell marked by damage (not death) is forgiven after
    "trodden": 3,                  # E4: a cell entered this often is not marked by a trail
    "safe_look_m": 1.5,            # E4: how far ahead a move is checked against lethal cells
    "retreat_steps": 30,           # E4: a retreat from lethal ground lasts at most this
}

AMMO_WORDS: tuple[str, ...] = ("ammo", "bullet", "shell", "cell", "clip", "magazine", "round",
                               "nail", "spike", "cartridge", "energy")
ARMOR_WORDS: tuple[str, ...] = ("armor", "armour", "shard", "shield", "vest")
WEAPON_WORDS: tuple[str, ...] = ("weapon", "gun", "rifle", "pistol", "launcher", "cannon")
ENV_SOURCES: tuple[str, ...] = ("world", "environment", "hazard", "env", "void")
ENV_WORDS: frozenset[str] = frozenset(("hazard", "fall", "falling", "lava", "slime", "drown",
                                       "drowned", "void", "pit", "crush", "crushed", "environment",
                                       "oob", "bounds", "killzone"))
ENV_FLAGS: tuple[str, ...] = ("hazard", "fall", "zone", "material", "environment", "lava", "drown",
                              "void", "out_of_bounds")
_MOVE_OFFSET = {MOVE_FORWARD: 0.0, MOVE_LEFT: 90.0, MOVE_RIGHT: -90.0, MOVE_BACK: 180.0}
_NEIGH = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
_VERBS = ("reload", "next_weapon", "use")

Cell = tuple[int, int]
Pos = tuple[float, float, float]


class NavHint(Protocol):
    """The optional navigation input of the explorer (E6). A later reader of shipped map
    files supplies an object with these two methods. Positions are in the contract frame
    and units. Both methods must be pure and fast, and both may answer None (unknown)."""

    def walkable(self, pos: Pos) -> bool | None:
        """True when a body can stand at ``pos``, False when it cannot, None when unknown."""

    def route(self, src: Pos, dst: Pos) -> list[Pos] | None:
        """Waypoints from ``src`` to ``dst`` ending at ``dst``, or None when unknown."""


def _text(v: Any) -> str:
    if isinstance(v, str):
        return v.lower()
    if isinstance(v, dict):
        return " ".join(str(v.get(k)).lower() for k in ("kind", "type", "class", "classname", "name",
                                                         "item", "weapon") if isinstance(v.get(k), str))
    return ""


def item_class(row_or_detail: Any) -> str:
    """"weapon", "ammo", "health", "armor" or "other" from the row's own words. Generic
    words only. A weapon word wins over an ammunition word."""
    s = _text(row_or_detail)
    if not s or s == "none":
        return "other"
    if any(w in s for w in WEAPON_WORDS):
        return "weapon"
    if any(w in s for w in AMMO_WORDS):
        return "ammo"
    if any(w in s for w in V2.HEALTH_WORDS):
        return "health"
    if any(w in s for w in ARMOR_WORDS):
        return "armor"
    return "other"


def is_env_label(source: Any, detail: Any) -> bool:
    """True when the game itself labels a damage or death event as environment: a world
    source, a hazard flag set to True, or a hazard word in the detail."""
    if isinstance(source, str) and source.lower() in ENV_SOURCES:
        return True
    if isinstance(detail, dict):
        if any(detail.get(k) is True for k in ENV_FLAGS):
            return True
        k = detail.get("kind")
        return isinstance(k, str) and bool(set(re.split(r"[^a-z]+", k.lower())) & ENV_WORDS)
    if isinstance(detail, str):
        return bool(set(re.split(r"[^a-z]+", detail.lower())) & ENV_WORDS)
    return False


def coach_fingerprint() -> str:
    """sha256 of this file and of ``coach_v2.py`` (v3 runs v2's code by inheritance)."""
    h = hashlib.sha256(Path(__file__).read_bytes())
    h.update(Path(V2.__file__).read_bytes())
    return h.hexdigest()


class GenericCoachV3(GenericCoachV2):
    """Generic coach v3. Same interface as v2: ``reset(seed)`` and ``obs -> Action``."""

    name = "coach"

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0,
                 keep_trace: bool = False, nav_hint: NavHint | None = None) -> None:
        self.nav: NavHint | None = nav_hint
        super().__init__(caps, seed=seed, keep_trace=keep_trace)

    # ------------------------------------------------------------------ setup
    def configure(self, caps: Mapping[str, Any] | None) -> "GenericCoachV3":
        super().configure(caps)
        self.params.update(PARAMS_V3)
        caps = caps or {}
        acts = caps.get("actions") or {}
        self.can["fire"] = acts.get("fire", True) is not False
        src = (caps.get("obs") or {}).get("self.weapon") if isinstance(caps.get("obs"), Mapping) else None
        self.weapon_declared = src is not None and src != "absent"
        return self

    def set_nav_hint(self, hint: NavHint | None) -> None:
        """Plug in (or remove) the optional navigation hint (E6)."""
        self.nav = hint

    def reset(self, seed: int | None = None) -> None:
        super().reset(seed)
        self.params.update(PARAMS_V3)
        self.review_pending = False                  # v2's own review is never used by v3
        # explorer memory, kept for the episode
        self.prev_cell: Cell | None = None
        self.prev_pos: Pos | None = None
        self.anchor: dict[Cell, Pos] = {}            # last own position stood at in a cell
        self.links: dict[Cell, set[Cell]] = {}       # cell to cell moves that worked
        self.edge_fail: dict[tuple[Cell, Cell], int] = {}
        self.unreach: dict[Cell, int] = {}
        self.hazard: dict[Cell, int | None] = {}     # cell -> step it is forgiven (None: episode)
        self.forgiven = 0
        self.lethal_evidence = False
        self.env_deaths = 0
        self.suspect: dict[Cell, int] = {}           # unlabelled deaths with no attacker, by cell
        self.trail: deque[dict[str, Any]] = deque(maxlen=40)
        self.env_hit_t: deque[int] = deque(maxlen=8)
        self.safe_pos: Pos | None = None
        self.mv_hist: list[tuple[Pos, float | None]] = []
        self.last_cmd: tuple[Pos, float | None] | None = None
        self.still_n = 0
        self.slide_left = 0
        self.slide_bearing = 0.0
        self.slide_side = 1
        self.block_t = -10 ** 6
        self.block_n = 0
        self.alive_prev: bool | None = None
        self.step_ema: float | None = None
        self.dropped_now: list[str] = []
        self.why = ""
        # weapon memory
        self.known_weapons: set[str] = set()         # weapons ever seen in hand this episode
        self.counted_seen = False                    # some weapon reported an ammunition count
        self.baseline_done = False
        self.quiet = 0                               # steps since an enemy was perceived or a hit
        self.pickup_review: str | None = None        # "weapon" or "other": a review is wanted
        self.next_pickup_review_t = 0
        self.rv: dict[str, Any] | None = None        # weapon review or search in progress
        self.item_cls: dict[str, str] = {}
        self._new_life()

    def _new_life(self) -> None:
        """E5 and W4: what a death, a respawn or a new round resets."""
        self.wmem: dict[str, dict[str, Any]] = {}    # per life: weapon -> rank, rounds, no_reload
        self.preferred: str | None = None
        self.life_start = True
        self.rl = {"w": None, "presses": 0, "top": 0, "t": -10 ** 6, "mag": None}
        self.sw_t = -10 ** 6                         # last next weapon press of the coach
        self.restore_presses = 0
        self.restore_same = 0                        # restore presses that changed nothing
        self.restore_w: str | None = None
        self.equip_presses = 0
        self.dry_searched_t: int | None = None
        self.rv = None
        self.prev_cell = None
        self.prev_pos = None
        self.mv_hist = []
        self.last_cmd = None
        self.still_n = 0
        self.slide_left = 0
        self.held_prev: str | None = None
        self.quiet = 0                               # a new life starts its quiet count again
        self.pickup_review = None

    # ------------------------------------------------------------------ helpers
    def _walk_ok(self, pos: Pos) -> bool:
        """False when ``pos`` lies in a lethal cell or the navigation hint says not walkable."""
        c = self.cell(pos)
        if c in self.hazard:
            return False
        if self.nav is not None:
            try:
                if self.nav.walkable(pos) is False:
                    return False
            except Exception:                        # a faulty hint must never stop the coach
                return True
        return True

    def _mark_hazard(self, c: Cell, ttl: int | None) -> None:
        if ttl is None or self.hazard.get(c, 0) is not None:
            self.hazard[c] = None if ttl is None else self.t + ttl

    def _rank(self, w: str | None) -> int:
        """2 counted and loaded (or reloadable), 1 no count (unknown), 0 known dry."""
        m = self.wmem.get(w or "?")
        return 1 if m is None else m["rank"]

    # ------------------------------------------------------------------ perceive (mutates)
    def perceive(self, obs: Mapping[str, Any] | None) -> dict[str, Any]:
        obs = obs or {}
        s = obs.get("self") or {}
        pos = _xyz(s.get("pos")) or (0.0, 0.0, 0.0)
        alive = s.get("alive") is not False
        c = self.cell(pos)
        self.dropped_now = []
        self.why = ""

        # --- events, read before v2 so a death can be judged on the trail that led to it
        own_death = None
        new_life = False
        env_hit = enemy_hit = named_hit = False
        for e in obs.get("events") or []:
            if not isinstance(e, dict):
                continue
            et = e.get("type")
            if et == "death" and e.get("target") == "self":
                own_death = e
            elif et in ("respawn", "round_start", "level_change"):
                new_life = True
            elif et == "damage_taken" and e.get("source") != "self":
                if is_env_label(e.get("source"), e.get("detail")):
                    env_hit = True
                else:
                    enemy_hit = True
                    named_hit = named_hit or e.get("source") is not None
            elif et == "pickup" and (e.get("source") == "self" or e.get("target") == "self"):
                k = item_class(e.get("detail"))
                if k == "weapon":
                    self.pickup_review = "weapon"
                elif k == "other" and self.pickup_review is None:
                    self.pickup_review = "other"
                if k in ("weapon", "ammo", "other"):
                    self.dry_searched_t = None          # ammunition may have arrived
                    self.equip_presses = 0
        died = own_death is not None or (self.alive_prev is True and not alive)
        if died and self.trail:
            # the hit that kills is not held against the ground unless it names an attacker
            self._on_death(own_death, named_hit or bool(V2.visible_enemies(obs)))
            new_life = True
        if self.alive_prev is False and alive:
            new_life = True
        if new_life:
            self._new_life()
        self.alive_prev = alive

        # --- E1: a visit per entry. v2 counts one per step, so its increment is undone
        #     unless this step entered the cell.
        was = self.visits.get(c)
        super().perceive(obs)
        b = self.b
        if alive:
            step = None if self.prev_pos is None else math.hypot(pos[0] - self.prev_pos[0],
                                                                  pos[1] - self.prev_pos[1])
            typical = self.step_ema if self.step_ema else 0.0
            teleport = step is not None and step > max(3.0 * self.m(self.params["cell_m"]), 8.0 * typical)
            if teleport:
                self.prev_cell = None
                self.mv_hist = []
            elif step is not None and step > 1e-6:
                self.step_ema = step if self.step_ema is None else 0.9 * self.step_ema + 0.1 * step
            entered = self.prev_cell != c
            if not entered and was is not None:
                self.visits[c] = was
            if entered and self.prev_cell is not None:
                self.links.setdefault(self.prev_cell, set()).add(c)
                self.links.setdefault(c, set()).add(self.prev_cell)
                self.unreach.pop(c, None)               # it was reached after all
            self.anchor[c] = pos
            self.prev_cell, self.prev_pos = c, pos

        # --- E4: environment damage is not a threat to look for
        if env_hit and alive:
            self.env_hit_t.append(self.t)
        if env_hit and not enemy_hit:
            self.hit_unseen = False
            b["hit_unseen"] = False
        for hc in [k for k, until in self.hazard.items() if until is not None and until <= self.t]:
            del self.hazard[hc]
        recent = [t for t in self.env_hit_t if self.t - t < self.params["hazard_window"]]
        on_lethal = alive and len(recent) >= self.params["hazard_hits"]
        if on_lethal:
            self._mark_hazard(c, self.params["hazard_ttl"])
            self.lethal_evidence = True
        elif alive and not recent and not env_hit:
            self.safe_pos = pos
        if alive:
            self.trail.append({"t": self.t, "pos": pos, "cell": c, "hp_frac": b["hp_frac"],
                               "enemy": b["enemies_visible"] > 0, "enemy_hit": enemy_hit,
                               "env_hit": env_hit})
        self.quiet = 0 if (b["enemies_visible"] or enemy_hit or not alive) else self.quiet + 1

        # --- E3: hard stuck
        if alive and self.last_cmd is not None:
            p0 = self.last_cmd[0]
            if math.hypot(pos[0] - p0[0], pos[1] - p0[1]) >= self.m(0.02):
                self.still_n = 0
            elif self.last_cmd[1] is not None:
                self.still_n += 1                               # a move was commanded, nothing moved
        else:
            self.still_n = 0

        extra = obs.get("extra") if isinstance(obs.get("extra"), dict) else {}
        rows = extra.get("items")
        if isinstance(rows, list):
            for r in rows:
                q = _xyz(r.get("pos")) if isinstance(r, dict) else None
                if q is not None:
                    self.item_cls[self.item_key(r, q)] = item_class(r)
        for i in self._items:
            i["cls"] = self.item_cls.get(i["key"], "health" if i["health"] else "other")

        self._weapon_beliefs(alive)
        b.update({
            "cells_visited": len(self.visits), "on_lethal_ground": on_lethal,
            "env_hit": env_hit, "hard_stuck": self.still_n >= self.params["hard_stuck_steps"],
            "lethal_cells": len(self.hazard), "unreachable_cells":
                sum(1 for n in self.unreach.values() if n >= self.params["cell_fail_max"]),
            "nav_hint": self.nav is not None,
        })
        return b

    # ------------------------------------------------------------------ hazards (E4)
    def _on_death(self, ev: Mapping[str, Any] | None, enemy_now: bool) -> None:
        """Decide whether the death that just happened was the ground's doing, and if so
        mark the cells that led to it. Uses the trail of the life that ended."""
        p = self.params
        tr = list(self.trail)
        self.trail.clear()
        src = None if ev is None else ev.get("source")
        det = None if ev is None else ev.get("detail")
        explicit = ev is not None and is_env_label(src, det)
        # a fall: consecutive drops of more than fall_step_m per step, ending at the death
        k = len(tr) - 1
        while k > 0 and tr[k - 1]["pos"][2] - tr[k]["pos"][2] > self.m(p["fall_step_m"]):
            k -= 1
        fell = tr[k]["pos"][2] - tr[-1]["pos"][2] >= self.m(p["fall_m"])
        env = explicit
        if not env and src in (None, "self") and not enemy_now:
            last = tr[-int(p["threat_memory_steps"]):]
            unseen = not any(r["enemy"] or r["enemy_hit"] for r in last)
            hp0 = tr[-2]["hp_frac"] if len(tr) >= 2 else tr[-1]["hp_frac"]
            env = unseen and (fell or (hp0 is not None and hp0 >= 0.9))
        if not env:
            return
        if not explicit and not fell:
            # No label and no fall: one such death may be a sniper or the game's own fault.
            # It is only SUSPECTED. A second one within a cell of the first is the ground.
            d = tr[-1]["cell"]
            near = [c for c in self.suspect if max(abs(c[0] - d[0]), abs(c[1] - d[1])) <= 1]
            self.suspect[d] = self.suspect.get(d, 0) + 1
            if not near:
                return
        self.env_deaths += 1
        self.lethal_evidence = True
        if fell and k < len(tr) - 1:
            first = tr[k]["cell"]                               # where the drop began
            for hc in {r["cell"] for r in tr[k:]}:
                if hc != first or self.visits.get(hc, 0) < p["trodden"]:
                    self._mark_hazard(hc, None)
            before = [r["cell"] for r in tr[:k] if r["cell"] != first]
            air0 = first if first in self.hazard else next((r["cell"] for r in tr[k:] if r["cell"] != first), None)
            edge = before[-1] if (before and first in self.hazard) else first
            if air0 is not None and air0 != edge:
                self.edge_fail[(edge, air0)] = self.edge_fail.get((edge, air0), 0) + 1
        else:
            cells = [r["cell"] for r in tr[-int(p["hazard_trail_steps"]):]]
            self._mark_hazard(cells[-1], None)
            for hc in cells[:-1]:
                if self.visits.get(hc, 0) < p["trodden"]:
                    self._mark_hazard(hc, None)
        it = self.intention
        if it is not None and it.get("kind") == "explore":
            tc = tuple(it["cell"])
            self.unreach[tc] = p["cell_fail_max"]       # type: ignore[index]

    # ------------------------------------------------------------------ weapons (W1 to W5)
    def _weapon_beliefs(self, alive: bool) -> None:
        b, p = self.b, self.params
        w, mag, res = b["weapon"], b["mag"], b["reserve"]
        wkey = w or "?"
        counted = mag is not None or res is not None
        rounds = mag if mag is not None else res                     # W2
        rl = self.rl
        if rl["w"] != wkey:
            rl.update(w=wkey, presses=0, top=0, mag=mag)
        m = self.wmem.setdefault(wkey, {"rank": 1, "rounds": None, "no_reload": False, "no_topup": False})
        if mag is not None and rl["mag"] is not None and mag > rl["mag"]:
            rl["presses"] = rl["top"] = 0                            # a reload landed
            m["no_reload"] = m["no_topup"] = False
        if mag:
            m["no_reload"] = False                                   # it holds rounds again
        rl["mag"] = mag
        if (rl["presses"] >= p["reload_give_up"] and self.t - rl["t"] >= p["reload_wait"]
                and not b["reload_active"]):
            m["no_reload"] = True                                    # W3: give up
        if rl["top"] >= p["reload_give_up"]:
            m["no_topup"] = True                                     # topping up does nothing here
        refill = (mag is not None and self.can["reload"] and res != 0 and not m["no_reload"])  # W1
        empty = counted and rounds == 0
        unarmed = alive and (b["armed"] is False or (w is None and self.weapon_declared))
        if counted:
            self.counted_seen = True
        dry = bool(empty and not refill)
        m["rank"] = 0 if dry else (2 if counted else 1)
        m["rounds"] = rounds
        if w is not None:
            self.known_weapons.add(w)
        if alive and self.life_start:
            self.preferred, self.life_start = w, False
        # a switch the coach did not ask for (auto switch on pickup or on empty) is adopted
        # when the new weapon is at least as well supplied as the preferred one
        if (alive and w != self.held_prev and self.rv is None and w is not None
                and self.t - self.sw_t > p["switch_wait"] + 2 and self._rank(w) >= self._rank(self.preferred)):
            self.preferred = w
            self.restore_presses = 0
        self.held_prev = w
        # V2-3 kept: a weapon with a zero damage record after its evaluation gives way to
        # one with a good record. Done through the preferred weapon, so it never cancels a reload.
        if alive and w is not None and w == self.preferred and self._wvalue(w) == 0.0:
            better = [x for x in self.wmem if x != wkey and (self._wvalue(x) or 0.0) > 0.0 and self._rank(x) > 0]
            if better:
                self.preferred = sorted(better, key=lambda x: (-self._wvalue(x), x))[0]   # type: ignore[operator]
                self.restore_presses = 0
        searched = (self.dry_searched_t is not None
                    and self.t - self.dry_searched_t < p["dry_search_gap"])
        if unarmed:
            state = "unarmed"
        elif dry:
            state = "no_ammo" if (searched or not self.can["next_weapon"]) else "dry"
        elif empty:
            state = "reload"
        elif (not counted and self.counted_seen
              and any(mm["rank"] == 0 for mm in self.wmem.values())
              and not any(mm["rank"] == 2 for mm in self.wmem.values())):
            state = "fallback"                                       # an uncounted last resort
        else:
            state = "ok"
        b.update({"rounds": rounds, "weapon_state": state, "weapon_counted": counted,
                  "preferred_weapon": self.preferred, "reload_presses": rl["presses"],
                  "reviewing_weapon": self.rv is not None,
                  "review": None if self.rv is None else {"why": self.rv["why"], "phase": self.rv["phase"],
                                                         "presses": self.rv["presses"]}})

    def desires(self) -> list[str]:
        d = super().desires()
        if self.b.get("weapon_state") in ("reload", "dry", "no_ammo", "unarmed") and "keep_loaded" not in d:
            d.insert(max(0, len(d) - 1), "keep_loaded")
        return d

    def _choose_weapon_v3(self, rv: Mapping[str, Any]) -> str:
        """The weapon a finished review settles on. Supply first (loaded over unknown over
        dry). Among equals the start weapon stays, unless (pickup review) a weapon never
        seen in hand before appeared, or a weapon's own damage record is ``weapon_better``."""
        seen, start = rv["seen"], rv["start"]
        top = max(self._rank(x) for x in seen)
        cands = [x for x in seen if self._rank(x) == top]
        if start in cands:
            if rv["why"] == "pickup":
                for x in cands:
                    if x not in rv["known0"] and self._wvalue(x) != 0.0:
                        return x
            best, bv = start, self._wvalue(start)
            for x in cands:
                v = self._wvalue(x)
                if v is None or x == start or v <= 0.0:
                    continue
                if bv is None or v > bv * self.params["weapon_better"]:
                    best, bv = x, v
            return best
        return sorted(cands, key=lambda x: (-(self._wvalue(x) or 0.0), seen.index(x)))[0]

    def _review_step_v3(self) -> dict[str, int] | None:
        """One step of the review or search. None: finished. {}: waiting. Else the press."""
        p, w, rv = self.params, self.b["weapon"], self.rv
        assert rv is not None
        if self.b["reload_active"] or w is None:
            return {}
        if w != rv["last"]:                                    # a switch landed
            rv["last"], rv["waited"] = w, 0
            if rv["phase"] == "cycle":
                if w == rv["start"] or w in rv["seen"]:
                    rv["phase"] = "choose"
                else:
                    rv["seen"].append(w)
        elif rv["presses"] > 0:
            rv["waited"] += 1
            if rv["waited"] < p["switch_wait"]:
                return {}
            rv["waited"] = 0
            if rv["phase"] == "cycle":
                rv["phase"] = "choose"                         # the press changed nothing
        if rv["phase"] == "cycle":
            if rv["presses"] >= p["review_max_presses"]:
                rv["phase"] = "choose"
            else:
                rv["presses"] += 1
                return {"next_weapon": 1}
        if rv["phase"] == "choose":
            rv["target"] = self._choose_weapon_v3(rv)
            rv["phase"] = "select"
        if w == rv["target"] or rv["presses"] >= 2 * p["review_max_presses"]:
            self.preferred = w
            self.restore_presses = 0
            if rv["why"] == "dry" and self._rank(w) == 0:
                self.dry_searched_t = self.t
            if rv["why"] == "baseline":
                self.baseline_done = True
            self.rv = None
            return None
        rv["presses"] += 1
        return {"next_weapon": 1}

    def _start_review(self, why: str) -> None:
        w = self.b["weapon"]
        self.rv = {"why": why, "phase": "cycle", "start": w, "seen": [w], "last": w, "waited": 0,
                   "presses": 0, "target": None, "known0": set(self.known_weapons)}

    def _weapon_verb(self) -> tuple[str, str, dict[str, int]] | None:
        """The weapon verb due this step (W3, W4, W5, W6), with its rule, or None. A verb is
        sent alone on its step. Nothing here switches weapon while a reload is running or
        still worth trying."""
        b, p = self.b, self.params
        ws, enemy, mag = b["weapon_state"], b["enemy"], b["mag"]
        in_fight = enemy is not None
        rl = self.rl
        # reload: empty, or low with no enemy in view
        if ws == "reload" and not b["reload_active"] and self.t - rl["t"] >= p["reload_wait"]:
            rl["presses"] += 1
            rl["t"] = self.t
            self.why = "magazine empty, reserve not known to be empty"
            return ("R1_EMPTY_IN_FIGHT" if in_fight else "R6_KEEP_LOADED"), "reload", {"reload": 1}
        mm = b["mag_max"]
        if (ws == "ok" and not in_fight and mag is not None and mm and 0 < mag < mm * p["keep_loaded_frac"]
                and self.can["reload"] and b["reserve"] != 0 and not b["reload_active"]
                and not self.wmem[b["weapon"] or "?"]["no_reload"]
                and not self.wmem[b["weapon"] or "?"]["no_topup"] and self.t - rl["t"] >= p["reload_wait"]):
            rl["top"] += 1
            rl["t"] = self.t
            self.why = "magazine low, no enemy in view"
            return "R6_KEEP_LOADED", "reload", {"reload": 1}
        if b["reload_active"] or ws == "reload" or not self.can["next_weapon"]:
            return None
        if ws == "unarmed":
            if (self.t % p["equip_every"] == 0 and self.equip_presses < p["equip_max_presses"]):
                self.equip_presses += 1
                self.sw_t = self.t
                self.why = "no weapon in hand"
                return "R2U_UNARMED", "equip", {"next_weapon": 1}
            return None
        if self.rv is not None and in_fight and self.rv["why"] in ("baseline", "pickup"):
            self.rv = None                                     # W4: an enemy aborts a review
        if self.rv is None and ws == "dry":
            self._start_review("dry")
        if self.rv is not None:
            r = self._review_step_v3()
            if r:
                self.sw_t = self.t
                if self.rv is not None and self.rv["why"] == "dry":
                    self.why = "weapon dry, searching the weapons held"
                    rule = ("R2_EVADE_LOW_HEALTH" if b["low_health"] else "R1_EMPTY_IN_FIGHT") if in_fight \
                        else "R6_KEEP_LOADED"
                    return rule, "switch_weapon", r
                self.why = "weapon review"
                return "R6W_REVIEW_WEAPON", "review_weapon", r
            if r is not None:
                return None                                    # waiting for a switch to land
        w, pref = b["weapon"], self.preferred
        if (ws in ("ok", "fallback") and pref is not None and w is not None and w != pref
                and self._rank(pref) > 0 and self._rank(pref) >= self._rank(w)):
            due = self.t - self.sw_t >= p["switch_wait"]
            if due and self.restore_presses and self.restore_w == w:
                self.restore_same += 1                         # the last press changed nothing
            if self.restore_presses >= 2 * p["review_max_presses"] or self.restore_same >= 2:
                if self.restore_same >= 2:                     # the game refuses that weapon
                    self.wmem.setdefault(pref, {"rank": 0, "rounds": None, "no_reload": False,
                                                "no_topup": False})["rank"] = 0
                self.preferred = w
                self.restore_presses = self.restore_same = 0
            elif due:
                self.restore_w = w
                self.restore_presses += 1
                self.sw_t = self.t
                self.why = f"preferred weapon {pref} not in hand"
                return "R6S_RESTORE_WEAPON", "restore_weapon", {"next_weapon": 1}
            return None
        if in_fight or b["low_health"] or w is None or ws != "ok":
            return None
        # W4: when to start a review
        why = None
        if self.pickup_review == "weapon" and self.quiet >= p["pickup_review_quiet"]:
            why = "pickup"
        elif (self.pickup_review == "other" and self.quiet >= p["review_quiet"]
              and self.t >= self.next_pickup_review_t):
            why = "pickup"
        elif not self.baseline_done and (self.quiet >= p["review_quiet"] or (
                not b["weapon_counted"] and self.quiet >= p["pickup_review_quiet"])):
            why = "baseline"                                   # an uncounted start weapon looks sooner
        if why is None:
            return None
        if why == "pickup":
            self.pickup_review = None
            self.next_pickup_review_t = self.t + p["pickup_review_gap"]
            if not self.baseline_done:
                why = "baseline"                               # the first look only learns the kit
        self._start_review(why)
        r = self._review_step_v3()
        if r:
            self.sw_t = self.t
            self.why = f"weapon review ({why})"
            return "R6W_REVIEW_WEAPON", "review_weapon", r
        return None

    # ------------------------------------------------------------------ stuck and slide (E3)
    def _stuck(self) -> bool:
        """E3: stuck when the last ``stuck_window`` commanded moves made less than
        ``stuck_m`` of progress ALONG their commanded bearings."""
        w = self.params["stuck_window"]
        h = getattr(self, "mv_hist", None)
        if not h or len(h) < w or not self.pos_hist:
            return False
        seg = h[-w:]
        if any(bb is None for _, bb in seg):
            return False
        pts = [q for q, _ in seg] + [self.pos_hist[-1]]
        prog = 0.0
        for i, (_, bb) in enumerate(seg):
            r = math.radians(bb)                                # type: ignore[arg-type]
            prog += (pts[i + 1][0] - pts[i][0]) * math.cos(r) + (pts[i + 1][1] - pts[i][1]) * math.sin(r)
        return prog < self.m(self.params["stuck_m"])

    def _on_blocked(self) -> None:
        """E3: on the stuck step drop an explore target (marking the failed move) and start
        a short sideways slide. A jump only on a repeated block."""
        p = self.params
        it = self.intention
        me = tuple(self.b["pos"])
        fb = bearing(me, it["pos"]) if it is not None else (self.heading if self.heading is not None else self.b["yaw"])  # type: ignore[arg-type]
        if it is not None and it.get("kind") == "explore":
            self._drop("blocked")
        self.block_n = self.block_n + 1 if self.t - self.block_t <= 20 else 1
        self.block_t = self.t
        self.slide_side = -self.slide_side
        self.slide_bearing = wrap_deg(fb + 90.0 * self.slide_side)
        self.slide_left = p["slide_steps"]
        self.mv_hist = []

    def _escape(self) -> dict[str, int] | None:                # replaces v2's turn and jump
        if self.slide_left > 0:
            first = self.slide_left == self.params["slide_steps"]
            self.slide_left -= 1
            act = {"move": self._move_key(self.slide_bearing), "turn": self._view(self.heading),
                   "pitch": self._level_pitch()}
            if first and self.can["jump"] and (self.block_n >= 2 or self.b.get("hard_stuck")):
                act["jump"] = 1
            return act
        return None

    # ------------------------------------------------------------------ intentions (E2)
    def _drop(self, reason: str) -> None:
        it = self.intention
        if it is not None:
            self.dropped_now.append(f"{it.get('kind')}:{reason}")
            if it.get("kind") == "explore" and reason in ("timeout", "blocked", "no_progress", "hazard"):
                me = tuple(self.b["pos"])
                here = self.cell(me)                            # type: ignore[arg-type]
                wp_cell = self.cell(it["pos"])
                if wp_cell != here:
                    self.edge_fail[(here, wp_cell)] = self.edge_fail.get((here, wp_cell), 0) + 1
                if it["wp"] >= len(it["path"]) - 1:             # the last hop, into the frontier
                    tc = tuple(it["cell"])
                    fr = tuple(it["from"])
                    self.edge_fail[(fr, tc)] = self.edge_fail.get((fr, tc), 0) + 1     # type: ignore[index]
                    self.unreach[tc] = self.unreach.get(tc, 0) + 1                     # type: ignore[index]
                self.heading = None                             # "ahead" must not point at the wall
        super()._drop(reason)

    def _intention_status(self) -> str | None:
        it = self.intention
        if it is None or it.get("kind") != "explore":
            return super()._intention_status()
        p, me = self.params, tuple(self.b["pos"])
        s = self.m(p["cell_m"])
        here = self.cell(me)                                    # type: ignore[arg-type]
        path = it["path"]
        if here == tuple(it["cell"]) or math.hypot(path[-1][0] - me[0], path[-1][1] - me[1]) <= 0.5 * s:
            return "reached"
        if self.t - it["since"] > p["nav_timeout_steps"] + 20 * (len(path) - 1):
            return "timeout"
        while it["wp"] < len(path) - 1:
            q = path[it["wp"]]
            if here == self.cell(q) or math.hypot(q[0] - me[0], q[1] - me[1]) <= 0.35 * s:
                it["wp"] += 1
                it["pos"] = path[it["wp"]]
                it.pop("best_d", None)
            else:
                break
        d = math.hypot(it["pos"][0] - me[0], it["pos"][1] - me[1])
        if "best_d" not in it or d < it["best_d"] - self.m(p["progress_m"]):
            it["best_d"], it["best_t"] = d, self.t
        elif self.t - it["best_t"] > p["explore_progress_steps"]:
            return "no_progress"
        return None

    def _frontiers(self, here: Cell) -> tuple[list[tuple[int, Cell, Cell]], dict[Cell, Cell | None]]:
        """Breadth first over the links from ``here``. Returns (hops, stood cell, frontier
        cell) for every frontier next to a reached cell, and the parent map for routing."""
        p = self.params
        parent: dict[Cell, Cell | None] = {here: None}
        order, hops = [here], {here: 0}
        i = 0
        while i < len(order):
            a = order[i]
            i += 1
            for n in sorted(self.links.get(a, ())):
                if n in parent or n in self.hazard or self.edge_fail.get((a, n), 0) > 0:
                    continue
                parent[n] = a
                hops[n] = hops[a] + 1
                order.append(n)
        out = []
        lethal = {k for k, until in self.hazard.items() if until is None}
        self._bfs = (order, hops)
        for a in order:
            for dx, dy in _NEIGH:
                bcell = (a[0] + dx, a[1] + dy)
                if (self.visits.get(bcell, 0) > 0 or bcell in self.hazard
                        or self.unreach.get(bcell, 0) >= p["cell_fail_max"]
                        or self.edge_fail.get((a, bcell), 0) > 0):
                    continue
                if self.nav is not None and not self._walk_ok(self.cell_centre(bcell, self.b["pos"][2])):
                    continue
                if lethal and sum(1 for ex, ey in _NEIGH if (bcell[0] + ex, bcell[1] + ey) in lethal) >= 2:
                    continue                                    # a rim between two lethal cells
                out.append((hops[a], a, bcell))
        return out, parent

    def _pick_frontier(self):                                   # type: ignore[override]
        """E2: the nearest unvisited cell next to a cell stood in, over the whole
        remembered map. Returns (cell, target point, stood cell, waypoints)."""
        me = tuple(self.b["pos"])
        here = self.cell(me)                                    # type: ignore[arg-type]
        cands, parent = self._frontiers(here)
        if not cands and (self.edge_fail or self.unreach):
            # every frontier failed once: forgive the failures (never the lethal cells)
            # and try again, aiming at other points of the same cells
            self.edge_fail.clear()
            self.unreach.clear()
            self.forgiven += 1
            self.drops["map_exhausted"] = self.drops.get("map_exhausted", 0) + 1
            self.dropped_now.append("map:exhausted")
            cands, parent = self._frontiers(here)
        s = self.m(self.params["cell_m"])
        if not cands:
            # nothing new can be reached safely: patrol the least visited known cell
            order, hops = self._bfs
            rest = [x for x in order if x != here]
            if not rest:
                return here, self.cell_centre(here, me[2]), here, [self.cell_centre(here, me[2])]
            tgt = min(rest, key=lambda x: (self.visits.get(x, 0), -hops[x], x))
            chain: list[Cell] = []
            n: Cell | None = tgt
            while n is not None and n != here:
                chain.append(n)
                n = parent[n]
            path = [self.anchor.get(x, self.cell_centre(x, me[2])) for x in reversed(chain)]
            self.dropped_now.append("map:patrol")
            return tgt, path[-1], (chain[1] if len(chain) > 1 else here), path
        ref = self.heading if self.heading is not None else self.b["yaw"]
        best = None
        failed: dict[Cell, list[Cell]] = {}
        for (fa, fb) in self.edge_fail:
            failed.setdefault(fa, []).append(fb)
        for hops, a, bc in cands:
            centre = self.cell_centre(bc, me[2])
            wall = sum(1 for fb in failed.get(a, ()) if max(abs(fb[0] - bc[0]), abs(fb[1] - bc[1])) <= 1)
            err = abs(wrap_deg(bearing(me, centre) - ref))      # type: ignore[arg-type]
            diag = int(a[0] != bc[0] and a[1] != bc[1])
            score = (hops + 2 * wall, round(err / 90.0), diag, self.rng.random())
            if best is None or score < best[0]:
                best = (score, a, bc, centre)
        _, a, bc, centre = best                                 # type: ignore[misc]
        if self.forgiven or self.unreach.get(bc, 0) > 0:        # a second try aims off centre
            centre = (centre[0] + (self.rng.random() - 0.5) * 0.7 * s,
                      centre[1] + (self.rng.random() - 0.5) * 0.7 * s, centre[2])
        chain = []
        n = a
        while n is not None and n != here:
            chain.append(n)
            n = parent[n]
        path = [self.anchor.get(x, self.cell_centre(x, me[2])) for x in reversed(chain)] + [centre]
        if self.nav is not None:
            try:
                hinted = self.nav.route(me, centre)             # type: ignore[arg-type]
            except Exception:
                hinted = None
            if hinted:
                path = [tuple(q) for q in hinted]               # type: ignore[misc]
        return bc, centre, a, path

    def _explore_action(self) -> dict[str, int]:
        if self.intention is not None and self.intention.get("kind") == "explore":
            status = self._intention_status()
            if status is not None:
                self._drop(status)
        if self.intention is None:
            c, centre, a, path = self._pick_frontier()
            self._commit("explore", path[0], cell=list(c), path=path, wp=0, **{"from": list(a)})
        return self._go_to(self.intention["pos"])               # type: ignore[index]

    # ------------------------------------------------------------------ small actions
    def _respawn_press(self) -> dict[str, int]:
        """W7: jump, fire and use in rotation, one press every other step."""
        keys = [k for k in ("jump", "fire", "use") if self.can.get(k)]
        if not keys or self.t % 2:
            return {}
        return {keys[(self.t // 2) % len(keys)]: 1}

    def _back_ok(self, away_bearing: float) -> bool:
        """E4: backing away is allowed onto ground that is not lethal, and, once the
        episode has shown lethal ground, only onto ground already stood on."""
        me = tuple(self.b["pos"])
        r = math.radians(away_bearing)
        d = self.m(self.params["safe_look_m"])
        q = (me[0] + d * math.cos(r), me[1] + d * math.sin(r), me[2])
        if not self._walk_ok(q):
            return False
        c = self.cell(q)
        return (not self.lethal_evidence) or self.visits.get(c, 0) > 0

    def _safe(self, kw: dict[str, int]) -> dict[str, int]:
        """E4: veto a move whose next cell is lethal (or not walkable by the hint)."""
        mv = kw.get("move", MOVE_NONE)
        if mv == MOVE_NONE or not (self.hazard or self.nav is not None):
            return kw
        me = tuple(self.b["pos"])
        r = math.radians(self.b["yaw"] + _MOVE_OFFSET[mv])
        d = self.m(self.params["safe_look_m"])
        q = (me[0] + d * math.cos(r), me[1] + d * math.sin(r), me[2])
        if self.cell(q) == self.cell(me) or self._walk_ok(q):    # type: ignore[arg-type]
            return kw
        if self.intention is not None and self.intention.get("kind") == "explore":
            self._drop("hazard")
        return {**kw, "move": MOVE_NONE, "jump": 0}

    def _with_use(self, act: dict[str, int], item: Mapping[str, Any] | None) -> dict[str, int]:
        """W6: the use press near an item goes out on a clean step."""
        return {"use": 1} if self._use_near(item) else act

    def _supply_item(self, unarmed: bool) -> dict[str, Any] | None:
        """W5: the nearest known item that may hold a weapon or ammunition, at any range."""
        want = ("weapon", "ammo", "other") if not unarmed else ("weapon", "other", "ammo")
        pool = [i for i in self._items if i.get("cls") in want and self.item_cooldown.get(i["key"], -1) <= self.t]
        if not pool:
            return None
        return sorted(pool, key=lambda i: (want.index(i["cls"]) if unarmed else 0, i["dist"], i["key"]))[0]

    def _no_weapon(self, rule: str, enemy: Mapping[str, Any] | None, esc: dict[str, int] | None,
                   aim: int) -> tuple[str, str, dict[str, int]] | None:
        """W5: with nothing to shoot, fetch a supply item, else break contact and travel."""
        b, p = self.b, self.params
        tgt = self._supply_item(rule == "R2U_UNARMED")
        if tgt is not None:
            if self.intention is None or self.intention.get("key") != tgt["key"]:
                self._drop("preempted_by_supply") if self.intention is not None else None
                self._commit("item", tgt["pos"], key=tgt["key"])
            status = self._intention_status()
            if status is None:
                self.why = "nothing loaded, a supply item is known"
                return rule, "seek_supply", self._with_use({**(esc or self._go_to(tgt["pos"])), "aim": aim}, tgt)
            self._drop(status)
        if enemy is None:
            return None                                         # the ladder below explores
        if self.intention is not None and self.intention.get("kind") != "explore":
            self._drop("preempted_by_enemy")
        if enemy["dist_m"] < p["backoff_m"]:
            away = bearing(tuple(enemy["pos"]), tuple(b["pos"]))    # type: ignore[arg-type]
            if self._back_ok(away):
                self.why = "nothing loaded, enemy close, backing onto known ground"
                return rule, "break_contact", {"move": self._move_key(away), "aim": aim,
                                               "turn": TURN_NONE, "pitch": self._level_pitch()}
        self.why = "nothing loaded, breaking contact by travelling"
        return rule, "break_contact", {**(esc or self._explore_action()), "aim": aim}

    # ------------------------------------------------------------------ the rule ladder
    def act(self, obs: Mapping[str, Any] | None) -> Action:
        a = super().act(obs)                                    # perceive, _decide, v2 trace
        b = self.b
        mv = a.move
        self.last_cmd = (tuple(b["pos"]), None if (mv == MOVE_NONE or not b["alive"])
                         else wrap_deg(b["yaw"] + _MOVE_OFFSET[mv]))             # type: ignore[assignment]
        self.mv_hist.append(self.last_cmd)                                       # type: ignore[arg-type]
        if len(self.mv_hist) > self.params["stuck_window"] + 1:
            self.mv_hist.pop(0)
        it = self.intention
        self.last_trace["v3"] = {
            "why": self.why, "dropped": list(self.dropped_now),
            "weapon_state": b.get("weapon_state"), "rounds": b.get("rounds"),
            "preferred_weapon": self.preferred, "reload_presses": self.rl["presses"],
            "review": None if self.rv is None else {"why": self.rv["why"], "phase": self.rv["phase"],
                                                   "seen": list(self.rv["seen"]), "target": self.rv["target"]},
            "weapons": {k: {"rank": v["rank"], "rounds": v["rounds"], "no_reload": v["no_reload"]}
                        for k, v in sorted(self.wmem.items())},
            "explore": None if it is None or it.get("kind") != "explore" else
            {"cell": list(it["cell"]), "from": list(it["from"]), "hops": len(it["path"]), "wp": it["wp"]},
            "map": {"cells": len(self.visits), "links": sum(len(v) for v in self.links.values()) // 2,
                    "failed_moves": len(self.edge_fail), "lethal_cells": len(self.hazard),
                    "forgiven": self.forgiven, "env_deaths": self.env_deaths,
                    "suspect_deaths": sum(self.suspect.values())},
            "sliding": self.slide_left > 0, "hard_stuck": b.get("hard_stuck", False),
        }
        return a

    def _decide(self) -> tuple[str, str, dict[str, int]]:
        rule, intention, kw = self._decide_v3()
        if any(kw.get(v) for v in _VERBS):                      # W6: a verb goes out alone
            kw = {v: 1 for v in _VERBS if kw.get(v)}
        elif self.b["alive"]:
            kw = self._safe(dict(kw))
        return rule, intention, kw

    def _decide_v3(self) -> tuple[str, str, dict[str, int]]:
        b, p = self.b, self.params
        if not b["alive"]:
            self.intention = None
            self.why = "dead, pressing the respawn keys in rotation"
            return "R0_DEAD_RESPAWN", "respawn", self._respawn_press()

        ws, enemy = b["weapon_state"], b["enemy"]
        can_shoot = ws in ("ok", "fallback", "reload")
        aim = 1 if (enemy is not None and can_shoot) else 0

        verb = self._weapon_verb()
        if verb is not None:
            return verb
        ws = b["weapon_state"]

        travelling = enemy is None or ws in ("unarmed", "no_ammo", "fallback")
        if b["stuck"] and travelling and self.slide_left <= 0:
            self._on_blocked()

        # R2H lethal ground under the feet: walk back to where it did not hurt
        if b["on_lethal_ground"] and self.safe_pos is not None:
            me = tuple(b["pos"])
            if math.hypot(self.safe_pos[0] - me[0], self.safe_pos[1] - me[1]) > self.m(p["item_reach_m"]):
                if self.intention is None or self.intention.get("kind") != "retreat":
                    self._drop("preempted_by_hazard") if self.intention is not None else None
                    self._commit("retreat", self.safe_pos)
                if self.t - self.intention["since"] <= p["retreat_steps"]:       # type: ignore[index]
                    self.why = "environment damage here, returning to safe ground"
                    tb = bearing(me, self.safe_pos)             # type: ignore[arg-type]
                    return "R2H_LEAVE_HAZARD", "leave_hazard", {"move": self._move_key(tb), "aim": aim,
                                                                "turn": self._turn_toward(tb)[0],
                                                                "pitch": self._level_pitch()}
        if self.intention is not None and self.intention.get("kind") == "retreat":
            self._drop("retreat_over")

        if enemy is not None:
            supply = (ws in ("unarmed", "no_ammo", "fallback") and self.intention is not None
                      and self.intention.get("kind") == "item")
            if self.intention is not None and not supply and not (
                    ws in ("unarmed", "no_ammo", "fallback", "dry") and self.intention.get("kind") == "explore"):
                self._drop("preempted_by_enemy")
            if ws == "unarmed":
                return self._no_weapon("R2U_UNARMED", enemy, self._escape(), 0)  # type: ignore[return-value]
            if ws in ("no_ammo", "fallback"):
                return self._no_weapon("R2A_NO_AMMO", enemy, self._escape(),     # type: ignore[return-value]
                                       1 if ws == "fallback" else 0)
            if ws == "dry":                                    # a search of the weapons is running
                away = bearing(tuple(enemy["pos"]), tuple(b["pos"]))            # type: ignore[arg-type]
                mvkw = ({"move": self._move_key(away)} if enemy["dist_m"] < p["backoff_m"] and self._back_ok(away)
                        else self._strafe())
                self.why = "weapon dry, waiting for the switch"
                rule = "R2_EVADE_LOW_HEALTH" if b["low_health"] else "R1_EMPTY_IN_FIGHT"
                return rule, ("evade" if b["low_health"] else "switch_weapon"), {**mvkw, "turn": TURN_NONE}
            if ws == "reload":
                self.why = "reloading, keeping the view on the enemy"
                return "R1_EMPTY_IN_FIGHT", "reload", {"aim": 1, **self._strafe()}
            # R3 engage, as v2: hold, crouch at range, back away when close. v3: backing
            # only where _back_ok allows it (E4). The in fight swap moved to the preferred
            # weapon (W4), so no next weapon press is sent here.
            self.sweep_left = 0
            crouch = 0
            away = bearing(tuple(enemy["pos"]), tuple(b["pos"]))                # type: ignore[arg-type]
            if enemy["dist_m"] < p["backoff_m"] and not self._back_blocked() and self._back_ok(away):
                mv = MOVE_BACK
            else:
                self.back_start = None
                mv = MOVE_NONE
                if enemy["dist_m"] >= p["crouch_m"] and self.can["crouch"]:
                    crouch = 1
            self.why = "enemy perceived, weapon usable"
            return "R3_ENGAGE", "engage", {"aim": 1, "move": mv, "crouch": crouch}

        self.strafe_left = 0
        esc = self._escape()

        if ws == "unarmed":
            r = self._no_weapon("R2U_UNARMED", None, esc, 0)
            if r is not None:
                return r
        # R2A with no enemy in view: fetch ammunition when one is known, else go on below
        if ws in ("no_ammo", "fallback"):
            r = self._no_weapon("R2A_NO_AMMO", None, esc, 0)
            if r is not None:
                return r

        # R3T, as v2
        if b["last_seen"] is not None:
            self.sweep_left = 0
            ls = self.last_seen["pos"]                          # type: ignore[index]
            turn, _ = self._turn_toward(bearing(tuple(b["pos"]), ls))           # type: ignore[arg-type]
            kind = None if self.intention is None else self.intention.get("kind")
            if kind is None or kind == "explore":
                mv = (esc or self._explore_action())["move"]
            elif self._intention_status() is None:
                mv = self._move_key(bearing(tuple(b["pos"]), self.intention["pos"]))   # type: ignore[index, arg-type]
            else:
                mv = MOVE_NONE
            self.sweep_left = 0
            self.why = "enemy lost from view moments ago"
            return "R3T_TRACK_LAST_SEEN", "track", {"turn": turn, "move": mv, "pitch": self._level_pitch()}

        # R4, as v2, with the use press on a clean step
        if b["low_health"]:
            h = [i for i in self._items if i["health"] and self.item_cooldown.get(i["key"], -1) <= self.t]
            if h:
                if self.intention is None or self.intention.get("key") != h[0]["key"]:
                    self._drop("preempted_by_health")
                    self._commit("item", h[0]["pos"], key=h[0]["key"])
                status = self._intention_status()
                if status is None:
                    self.why = "low health, a health item is known"
                    return "R4_SEEK_HEALTH", "seek_health", self._with_use(esc or self._go_to(self.intention["pos"]), h[0])  # type: ignore[index]
                self._drop(status)

        # R5, as v2. Environment damage never sets hit_unseen (E4).
        if b["threat_bearing"] is not None:
            turn, err = self._turn_toward(b["threat_bearing"])
            if turn != TURN_NONE:
                self.sweep_left = 0
                return "R5_TURN_TO_THREAT", "face_threat", {"turn": turn, "move": MOVE_NONE,
                                                            "pitch": self._level_pitch()}
        if b["hit_unseen"] and self.sweep_left <= 0 and self.can["turn"]:
            self._start_sweep()
            self.sweep_left -= 1
            mv = (self._move_key(bearing(tuple(b["pos"]), self.intention["pos"]))    # type: ignore[arg-type]
                  if self.intention is not None else MOVE_NONE)
            self.why = "hit by something not perceived"
            return "R5_TURN_TO_THREAT", "search", {"turn": self._sweep_turn(), "move": mv,
                                                   "pitch": self._level_pitch()}

        # R7, as v2
        if b["objective"] is not None:
            op = self.objective["pos"]                          # type: ignore[index]
            if self.intention is None or self.intention.get("kind") != "objective" or self.intention["pos"] != op:
                self._drop("preempted_by_objective") if self.intention is not None else None
                self._commit("objective", op)
            status = self._intention_status()
            if status is None:
                self.why = "the game announced an objective position"
                return "R7_FOLLOW_OBJECTIVE", "go_objective", esc or self._go_to(op)
            self._drop(status)
            self.objective = None

        # R8, as v2, with the use press on a clean step
        cands = [i for i in self._items if i["dist"] <= self.m(p["item_range_m"])
                 and self.item_cooldown.get(i["key"], -1) <= self.t]
        if self.intention is not None and self.intention.get("kind") == "item":
            status = self._intention_status()
            if status is None:
                tgt = next((i for i in self._items if i["key"] == self.intention["key"]), None)
                self.why = "walking to a known item"
                return "R8_COLLECT_ITEM", "collect", self._with_use(esc or self._go_to(self.intention["pos"]), tgt)
            self._drop(status)
        if (cands and (self.intention is None or self.intention.get("kind") == "explore")
                and self.t >= self.next_item_t):
            self._drop("preempted_by_item") if self.intention is not None else None
            self._commit("item", cands[0]["pos"], key=cands[0]["key"])
            self.why = "a known item is in range"
            return "R8_COLLECT_ITEM", "collect", self._with_use(esc or self._go_to(cands[0]["pos"]), cands[0])

        # R9 explore
        self.why = self.why or "nothing else to do, exploring the nearest frontier"
        return "R9_EXPLORE", "explore", esc or self._explore_action()
