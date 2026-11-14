"""Short live check of the ``ads_on_aim`` handicap fix (2026-11-15). NOT run by its author.

Starts Greywatch once (headless Edge, real GPU), wraps it in the human-like layer, plays the
v3 coach for ``--steps`` steps with ``ads_on_aim`` on, and reports:

  * that the page wrapper was installed (reset raises otherwise);
  * the live ``self.fov_deg`` on steps where ADS was asked against steps where it was not,
    which must narrow on ADS steps (about 54.4 deg hip to about 35.7 deg with the holo sight);
  * shots, hits and kills by the agent, from the adapter's own events.

Run only when the orchestrator schedules it, with a free screen, one game job at a time:

    bridges/piqueserver/.venv/Scripts/python.exe -m ufa.adapters.greywatch.dev_check_ads --seed <dev seed> --steps 300 --out <dir>
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

from ufa.adapters.greywatch.adapter import ADS_KEY, GreywatchAdapter
from ufa.coach.coach_v3 import GenericCoachV3
from ufa.humanlike_v1_1 import make_layer

# Round 0 launch settings for greywatch (LAUNCH-SETTINGS.json), plus the opt in key.
ROUND0_LAUNCH = {"score_obs": True,
                 "src_root": "D:/fps-slr/adapters/work/R40000/bugs/rollout-2026-11-08/hook_only"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--steps", type=int, default=300)
    ap.add_argument("--layer", default="1.1")
    ap.add_argument("--default-tree", action="store_true",
                    help="serve the default working copy instead of the Round 0 hook_only copy")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = {} if a.default_tree else dict(ROUND0_LAUNCH)
    cfg.update({ADS_KEY: True, "max_steps": a.steps, "log_path": str(out / "edge.log")})
    inner = GreywatchAdapter()
    seen = {"ads": False}
    inner_step = inner.step

    def recording_step(action):
        # The action exactly as the layer delivers it to the adapter, so the label is the
        # flag the adapter itself sent for this step.
        seen["ads"] = GreywatchAdapter.ads_wanted(action)
        return inner_step(action)

    inner.step = recording_step
    layer = make_layer(inner, {"humanlike_layer": a.layer}, aim_seed=a.seed)
    rows, fov_ads, fov_hip = [], [], []
    shots = hits = kills = 0
    try:
        layer.launch(a.seed, cfg)
        caps = layer.capabilities()
        coach = GenericCoachV3(caps, seed=a.seed)
        obs = layer.reset(a.seed)
        for n in range(a.steps):
            obs, events = layer.step(coach.act(obs))
            asked = seen["ads"]
            fov = (obs.get("self") or {}).get("fov_deg")
            (fov_ads if asked else fov_hip).append(fov)
            for e in events:
                if e.get("source") == "self":
                    shots += e["type"] == "weapon_fired"
                    hits += e["type"] == "hit"
                    kills += e["type"] == "kill"
            rows.append({"step": n, "ads_asked": asked, "fov_deg": fov,
                         "weapon": (obs.get("self") or {}).get("weapon")})
            if obs["episode"]["done"]:
                break
    finally:
        layer.close()
    summary = {"steps": len(rows), "ads_steps": len(fov_ads), "hip_steps": len(fov_hip),
               "fov_ads_median": statistics.median(fov_ads) if fov_ads else None,
               "fov_hip_median": statistics.median(fov_hip) if fov_hip else None,
               "shots": shots, "hits": hits, "kills": kills,
               "layer_counters": getattr(layer, "counters", None)}
    (out / "steps.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary))
    ok = bool(fov_ads) and summary["fov_ads_median"] < summary["fov_hip_median"] - 5.0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
