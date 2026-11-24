"""Arena adapter, revision of 2026-11-24 for the bug observation key (erratum, ruling H425).

The frozen ``adapter.py`` (blob 44d3508d, contract 1.4 freeze ab72da51 and its extension 621c5a55) is
NOT edited. This module subclasses it and changes only what happens when the bug observation key is on.

The fault. In the frozen adapter, config ``bugs_obs`` true changes fields the agent sees.
``extra.score`` becomes a dict instead of the bare number, ``extra.score_points``, ``extra.reload_active``,
``extra.items`` and ``extra.ufa_x`` appear, hit events keep ``detail.hp_before`` and ``detail.hp_after``,
pickup events keep ``detail.item_id`` and ``source`` "self", and the adapter fix groups are skipped
(an ``elif``). Ruling H425 keeps the proof configuration check as it is, so the fault is fixed here.

The fix. With the key on, the hook still starts with ``--bugs-obs 1`` (the base ``launch``, unchanged),
and every observation is split in two.
* The agent observation is built exactly as the key OFF path builds it. When the fix group ``items`` is
  on, the off path also starts the hook with ``--bugs-obs 1`` and strips it with ``_apply_fixes``, so
  the same call is made here. Otherwise the off path starts the hook without the flag, and the four
  things the flag adds (``arena_hook.mjs`` lines 92, 132 and 336 to 345, nothing else) are removed
  first, then ``_apply_fixes`` runs when any group is on. The contract 1.4 block and the step cap then
  run as on the off path.
* Everything the bug oracles read is put under ONE top level key, ``BUG_KEY`` ("ufa_bug_obs"), as
  ``{"extra": {...}, "events": [...]}``. ``extra`` holds the keys the frozen ``_bugs_obs`` wrote
  (``score`` as the dict, ``score_points``, ``reload_active``, ``items``) and ``ufa_x``. ``events`` is
  the full event list of the step with every bug detail. The plugin ``bugview_r20261124`` shows the
  gates and oracles a view where these replace the agent's ``extra`` keys and ``events``, which is the
  observation the frozen ``bugs_obs`` path gave them.
* ``capabilities()`` is the key OFF value. No bug field is declared to the agent.

The key may be given as ``bugs_obs`` (the frozen name) or ``bug_obs`` (the name the stage 3 proof
pin uses). Either one true turns it on. With both absent or false this class behaves exactly like the
frozen adapter, every method delegating to it.
"""
from __future__ import annotations

import copy
from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.adapters.arena import c14 as _c14
from ufa.adapters.arena.adapter import ArenaAdapter
from ufa.contract import Action

BUG_KEY = "ufa_bug_obs"
BUG_EXTRA_KEYS = ("score", "score_points", "reload_active", "items", "ufa_x")


def strip_bug_flag(obs: dict[str, Any]) -> dict[str, Any]:
    """Remove from a ``--bugs-obs 1`` observation exactly what the flag adds, giving the observation the
    hook sends without it (arena_hook.mjs line 92 hit detail, line 132 pickup source and item_id,
    lines 336 to 345 extra.ufa_x). Key order is kept, a popped key was the last one added."""
    obs["extra"].pop("ufa_x", None)
    for e in obs.get("events") or []:
        d = e.get("detail")
        if e.get("type") == "hit" and isinstance(d, dict):
            d.pop("hp_before", None)
            d.pop("hp_after", None)
        elif e.get("type") == "pickup":
            e["source"] = None
            if isinstance(d, dict):
                d.pop("item_id", None)
    return obs


class ArenaAdapterBugObsR20261124(ArenaAdapter):
    name = "arena"

    def _bug_on(self) -> bool:
        return bool(self.config.get("bugs_obs") or self.config.get("bug_obs"))

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        cfg = dict(config or {})
        if cfg.get("bug_obs") and not cfg.get("bugs_obs"):
            cfg["bugs_obs"] = True        # the base launch reads this name to start the hook with the flag
        super().launch(seed, cfg)

    def _split(self, raw: dict[str, Any]) -> dict[str, Any]:
        view = self._bugs_obs(copy.deepcopy(raw))                 # the frozen bug path, for the oracles only
        bug = {"extra": {k: view["extra"][k] for k in BUG_EXTRA_KEYS if k in view["extra"]},
               "events": view["events"]}
        agent = copy.deepcopy(raw)
        if fix_on(self._fix, "items"):
            agent = self._apply_fixes(agent)                     # as the off path, hook also started with the flag
        else:
            agent = strip_bug_flag(agent)                        # as the off path, hook started without the flag
            if self._fix:
                agent = self._apply_fixes(agent)
        agent[BUG_KEY] = bug
        return agent

    def reset(self, seed: int) -> dict[str, Any]:
        if not self._bug_on():
            return super().reset(seed)
        game_cfg = {k: self.config[k] for k in ("mode", "bots", "difficulty", "map", "primary")
                    if self.config.get(k) is not None}
        self._steps = 0
        self._last = self._split(self._call({"cmd": "reset", "seed": int(seed), "config": game_cfg}))
        if _c14.on(self):
            _c14.reset(self)
            _c14.post_obs(self, self._last)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not self._bug_on():
            return super().step(action)
        obs = self._split(self._call({"cmd": "step", "action": action.to_dict()}))
        self._steps += 1
        cap = int(self.config.get("max_steps") or 0)
        if cap and self._steps >= cap and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        if _c14.on(self):
            _c14.post_obs(self, obs)
        self._last = obs
        return obs, obs["events"]

    def capabilities(self) -> dict[str, Any]:
        if not self._bug_on():
            return super().capabilities()
        saved = self.config
        self.config = {k: v for k, v in saved.items() if k not in ("bugs_obs", "bug_obs")}
        try:
            return super().capabilities()
        finally:
            self.config = saved


ADAPTER_CLASS = ArenaAdapterBugObsR20261124
