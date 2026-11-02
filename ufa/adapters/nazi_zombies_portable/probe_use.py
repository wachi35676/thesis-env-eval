"""Scripted walk to a buy point: proves use, next_weapon, pickup, objective and respawn.

    python -m ufa.adapters.nazi_zombies_portable.probe_use --out ufa/adapters/nazi_zombies_portable/probes_use.json

Canonical actions only. Episode A walks to the cheapest wall weapon, buys it, then presses
next_weapon. Episode B walks to Quick Revive, buys it, then stands still until downed.
"""
from __future__ import annotations

import argparse
import json
import math

from ufa.adapters.nazi_zombies_portable.adapter import NazizombiesPortableAdapter
from ufa.contract import Action, wrap_deg


def target(obs, cls):
    rows = [r for r in obs["extra"]["interactables"] if r[1] == cls]
    return min(rows, key=lambda r: r[7])


def walk(ad, obs, xy, log, limit=400, reach=70.0):
    prev, stuck = None, 0
    for n in range(limit):
        s = obs["self"]
        dx, dy = xy[0] - s["pos"][0], xy[1] - s["pos"][1]
        d = math.hypot(dx, dy)
        if d < reach or obs["episode"]["done"]:
            return obs, d
        err = wrap_deg(math.degrees(math.atan2(dy, dx)) - s["yaw_deg"])
        turn = 0
        if abs(err) > 15:
            turn = 3 if err > 0 else 4
        elif abs(err) > 5:
            turn = 1 if err > 0 else 2
        stuck = stuck + 1 if prev and math.dist(prev, s["pos"]) < 2 else 0
        prev = s["pos"]
        move = 3 if 8 < stuck < 16 else 1          # side step around an obstacle
        obs, ev = ad.step(Action(move=move, turn=turn))
        log.extend(e["type"] for e in ev)
    return obs, d


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--seed", type=int, default=11)
    a = p.parse_args()
    ad = NazizombiesPortableAdapter()
    rep: dict = {}
    try:
        ad.launch(a.seed, {"map": "nzp_warehouse"})
        for name, cls, seed in (("buy_weapon", "buy_weapon", a.seed), ("buy_revive", "perk_revive", a.seed + 1)):
            obs = ad.reset(seed)
            log: list[str] = []
            r = target(obs, cls)
            start = obs["self"]["pos"]
            obs, d = walk(ad, obs, (r[2], r[3]), log)
            pts0, w0 = obs["extra"]["points"], obs["self"]["weapon"]
            for n in range(40):
                obs, ev = ad.step(Action(use=n % 2))
                log.extend(e["type"] for e in ev)
                if obs["extra"]["points"] != pts0:
                    break
            for _ in range(30):                     # buying animations
                obs, ev = ad.step(Action())
                log.extend(e["type"] for e in ev)
            row = {"start": start, "target": r, "end_dist": round(d, 1), "points": [pts0, obs["extra"]["points"]],
                   "weapon": [w0, obs["self"]["weapon"]], "perks": obs["extra"]["perks"]}
            if name == "buy_weapon":
                seen = [obs["self"]["weapon"]]
                for n in range(60):
                    obs, ev = ad.step(Action(next_weapon=int(n % 20 == 0)))
                    log.extend(e["type"] for e in ev)
                    seen.append(obs["self"]["weapon"])
                row["weapons_after_next"] = sorted({w for w in seen if w})
            else:
                downs = 0
                for n in range(1200):
                    obs, ev = ad.step(Action())
                    log.extend(e["type"] for e in ev)
                    downs += sum(e["type"] == "death" for e in ev)
                    if obs["episode"]["done"] or any(e["type"] == "respawn" for e in ev):
                        break
                row["downs"], row["done"] = downs, obs["episode"]
            row["events"] = {t: log.count(t) for t in sorted(set(log))}
            rep[name] = row
    finally:
        ad.close()
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    print(json.dumps(rep)[:1800])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
