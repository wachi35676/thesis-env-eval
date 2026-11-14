"""Smoke check of the Last Line full loot prelude in the REAL game, 2026-11-15. NOT RUN YET.

Last Line is one of the 12 held out games, so no development run is allowed. This is a smoke in
the Round 2 sense: no coach and no policy act. It launches the adapter with
``prelude_full_loot`` true, resets on the given seeds, sends a few idle actions and prints one
JSON line per seed with the prelude record and the invariants below. Only the orchestrator
schedules it, because it starts the game's simulation in Node.

Invariants checked per seed (exit 1 when any fails):
  phase at tick 0 is "combat";  the reset events are only round_start;  kills at tick 0 are 0;
  the agent holds a weapon;  the prelude record is present with a known stop reason;
  (the trigger mask itself is proven offline only: the harness does not count prelude shots).

    bridges/piqueserver/.venv/Scripts/python.exe -m ufa.adapters.last_line.smoke_fullloot --seeds 990001 990002 990003

Use seeds outside every registered seed group. Port block defaults to the Round 0 block.
"""
from __future__ import annotations

import argparse
import json
import sys

from ufa.adapters.last_line.adapter import FULL_LOOT_KEY, LastLineAdapter
from ufa.contract import Action

STOPS = {"armed_with_reserve", "attacked", "time_cap", "unarmed_time_cap", "dead", "finished", None}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", required=True)
    ap.add_argument("--idle-steps", type=int, default=10)
    ap.add_argument("--port-block", type=int, nargs=2, default=[40960, 40979])
    a = ap.parse_args(argv)
    bad = 0
    ad = LastLineAdapter()
    try:
        ad.launch(a.seeds[0], {FULL_LOOT_KEY: True, "port_block": a.port_block})
        for s in a.seeds:
            obs = ad.reset(s)
            fl = ad.last_full_loot or {}
            raw = ad._raw or {}
            checks = {
                "combat_at_tick0": raw.get("phase") == "combat",
                "only_round_start": [e["type"] for e in obs["events"]] == ["round_start"],
                "no_kills_at_tick0": obs["extra"]["kills"] == 0,
                "armed": obs["self"]["weapon"] is not None,
                "record_present": bool(fl) and fl.get("stop") in STOPS,
            }
            for _ in range(a.idle_steps):
                obs, _ev = ad.step(Action())
                if obs["episode"]["done"]:
                    break
            row = {"seed": s, "retries": obs["extra"]["prelude"].get("retries"),
                   "seed_used": obs["extra"]["prelude"].get("seed_used"),
                   "prelude_ticks": obs["extra"]["prelude"].get("ticks"),
                   "loot_ticks": obs["extra"]["prelude"].get("loot_ticks"),
                   "full_loot": fl, "weapon": obs["self"]["weapon"], "reserve": obs["self"]["ammo_reserve"],
                   "armor": obs["self"]["armor"], "checks": checks}
            print(json.dumps(row), flush=True)
            bad += not all(checks.values())
    finally:
        ad.close()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
