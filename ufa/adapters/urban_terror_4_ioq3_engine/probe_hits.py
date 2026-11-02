"""Prove that shots land, through contract actions only. Writes probes.json beside this file.

Run from the repository root:
    python -m ufa.adapters.urban_terror_4_ioq3_engine.probe_hits
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter

from ufa.adapters.urban_terror_4_ioq3_engine.adapter import UrbanTerrorAdapter

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probes.json")


def aimer(steps: int, seed: int, config: dict) -> dict:
    ad = UrbanTerrorAdapter()
    try:
        ad.launch(seed, config)
        obs = ad.reset(seed)
        seen: Counter = Counter()
        dmg = hits = shots = kills = deaths = 0
        rows = []
        hp_low = 100.0
        spawn_gap = []
        dead_at = None
        speed = 0.0
        last = None
        for i in range(steps):
            a = ad.aim_action(obs)
            obs, ev = ad.step(a)
            for e in ev:
                seen[e["type"]] += 1
                if e["type"] == "hit":
                    hits += 1
                    if len(rows) < 6:
                        rows.append(e)
                elif e["type"] == "damage_dealt":
                    dmg += e["amount"]
                elif e["type"] == "weapon_fired":
                    shots += e["amount"]
                elif e["type"] == "kill":
                    kills += 1
                    if len(rows) < 12:
                        rows.append(e)
                elif e["type"] == "death":
                    deaths += 1
                    dead_at = i
                    if len(rows) < 12:
                        rows.append(e)
                elif e["type"] == "round_end":
                    rows.append(e)
                elif e["type"] == "respawn" and dead_at is not None:
                    spawn_gap.append(i - dead_at)
                    dead_at = None
            hp_low = min(hp_low, obs["self"]["hp"])
            if obs["episode"]["done"]:
                break
        return {"steps": i + 1, "seed": seed, "events": dict(seen), "hits": hits, "shots": shots,
                "damage_percent": dmg, "kills": kills, "deaths": deaths, "lowest_hp": hp_low,
                "respawn_gaps_steps": spawn_gap[:10], "sample": rows,
                "last_reason": obs["episode"]["reason"]}
    finally:
        ad.close()


def main() -> int:
    res = {"aimer": aimer(3000, 3, {})}
    res["fraglimit1"] = aimer(1500, 4, {"fraglimit": 1})
    with open(OUT, "w", encoding="ascii") as fh:
        json.dump(res, fh, indent=1)
    print(json.dumps({k: {x: v[x] for x in v if x != "sample"} for k, v in res.items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
