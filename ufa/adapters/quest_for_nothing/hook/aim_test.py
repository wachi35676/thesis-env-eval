"""Scripted aimer: prove through the adapter that shots land, and compare two builds.

    python -m ufa.adapters.quest_for_nothing.hook.aim_test [--seed N] [--steps N] [--out f.json]
                                                           [--noskip] [--shot path.png]

Aims at the nearest monster with line of sight, walks towards the nearest monster otherwise,
and fires when the view is on target. Prints the event counts and a hash of every observation,
so a run with --noskip (full wall loop) can be compared with the default run.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math

from ufa.adapters.quest_for_nothing.adapter import EYE_HEIGHT, QuestForNothingAdapter
from ufa.contract import Action, wrap_deg


def aim(obs, target):
    me = obs["self"]
    dx = target["pos"][0] - me["pos"][0]
    dy = target["pos"][1] - me["pos"][1]
    dz = target["pos"][2] + 0.3 - (me["pos"][2] + EYE_HEIGHT)
    want_yaw = math.degrees(math.atan2(dy, dx))
    want_pitch = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
    return wrap_deg(want_yaw - me["yaw_deg"]), want_pitch - me["pitch_deg"], math.hypot(dx, dy)


def policy(obs, tick):
    live = [a for a in obs["actors"] if a["alive"]]
    seen = [a for a in live if a["los"]]
    me = obs["self"]["pos"]
    dist = lambda a: math.dist(a["pos"], me)
    if not seen:
        # No target: sweep the view while walking, turning at the walls
        return Action(move=1, turn=2 if tick % 40 < 30 else 3)
    d_yaw, d_pitch, rng = aim(obs, min(seen, key=dist))
    turn = 0
    if abs(d_yaw) > 14:
        turn = 3 if d_yaw > 0 else 4
    elif abs(d_yaw) > 4.6:
        turn = 1 if d_yaw > 0 else 2
    pitch = 0
    if abs(d_pitch) > 4.6:
        pitch = 1 if d_pitch > 0 else 2
    on_target = abs(d_yaw) <= 6 and abs(d_pitch) <= 6
    return Action(turn=turn, pitch=pitch, fire=1 if on_target else 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--steps", type=int, default=900)
    ap.add_argument("--episodes", type=int, default=3)
    ap.add_argument("--out")
    ap.add_argument("--noskip", action="store_true")
    ap.add_argument("--shot")
    args = ap.parse_args()

    ad = QuestForNothingAdapter()
    ad.launch(args.seed, {"extra_env": {"UFA_NO_SKIP": "1"}} if args.noskip else {})
    counts: collections.Counter = collections.Counter()
    digest = hashlib.sha256()
    shot_done = False
    per_episode = []
    try:
        for ep in range(args.episodes):
            obs = ad.reset(args.seed + ep)
            ep_counts: collections.Counter = collections.Counter()
            hp_seen = []
            for t in range(args.steps):
                digest.update(json.dumps(obs, sort_keys=True).encode())
                if obs["episode"]["done"]:
                    break
                obs, events = ad.step(policy(obs, t))
                for e in events:
                    counts[e["type"]] += 1
                    ep_counts[e["type"]] += 1
                hp_seen.append(obs["self"]["hp"])
                if args.shot and not shot_done and any(a["los"] for a in obs["actors"]) \
                        and any(e["type"] == "weapon_fired" for e in events):
                    shot_done = ad.screenshot(args.shot)
            per_episode.append({"seed": args.seed + ep, "steps": t + 1, "events": dict(ep_counts),
                                "end": obs["episode"], "kills": obs["extra"]["kills"],
                                "monsters": obs["extra"]["monsters_total"],
                                "min_hp": min(hp_seen), "max_hp": max(hp_seen),
                                "health_wrapped": obs["extra"]["health_wrapped"]})
    finally:
        ad.close()
    report = {"events": dict(counts), "obs_sha256": digest.hexdigest(), "episodes": per_episode,
              "hit_verified": counts["hit"] > 0 and counts["damage_dealt"] > 0}
    text = json.dumps(report, indent=1)
    print(text)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text)


if __name__ == "__main__":
    main()
