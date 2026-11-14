"""Coach free live probe of the OpenFire smooth look (NOT run by its author; for the orchestrator).

    bridges/piqueserver/.venv/Scripts/python.exe ufa/adapters/openfire/hook/look_probe.py [--out probe.json]

OpenFire is a held out game: no coach acts here and no stored stream is opened, like the smoke.
It launches the adapter once with ``smooth_look`` on the dated look tree, sends a fixed script of
looks (no aim macro, no policy), and reports, per step, the commanded and realised yaw and pitch,
plus the adapter's own ``look_audit``. Pass: every alive step realises 8 x the commanded per tick
rate within 0.01 deg, the frozen discrete turns still realise 9.167 / 27.50 deg, and a step with no
look after a look step does not turn (no stale latch).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from ufa.adapters.openfire.adapter import OpenFireAdapter, SMOOTH_LOOK_KEY   # noqa: E402
from ufa.contract import Action, wrap_deg                                    # noqa: E402

TREE = "D:/fps-slr/adapters/work/R12912/bugs/rollout-2026-11-08/trees/hook_look-2026-11-15"
CONFIG = {SMOOTH_LOOK_KEY: True, "runtime": TREE, "mode": "dom", "map": "res://maps/ruins.tscn",
          "bots": 6, "skill": 1.0}
SCRIPT = ([Action()] * 10 + [Action(look=(4.0, 0.0))] * 5 + [Action(look=(-1.3, 0.7))] * 5
          + [Action()] * 3 + [Action(turn=1)] * 2 + [Action(turn=3)] * 2 + [Action(look=(53.0, 0.0))] * 3
          + [Action(look=(0.0, -6.0))] * 4 + [Action(pitch=1)] * 2 + [Action(look=(2.5, 2.5), fire=1)] * 5
          # fix pass 2026-11-15 (review P1-1): looks whose per tick rates json.dumps would write in
          # exponent form; they now go out in fixed notation (adapter.step_line)
          + [Action(look=(0.01, -0.003))] * 3 + [Action(look=(0.0, 0.0002))] * 3 + [Action()] * 2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="openfire-look-probe.json")
    ap.add_argument("--seed", type=int, default=341900)
    args = ap.parse_args()
    ad = OpenFireAdapter()
    rows = []
    try:
        ad.launch(args.seed, CONFIG)
        obs = ad.reset(args.seed)
        for k, act in enumerate(SCRIPT):
            y0, p0, alive0 = obs["self"]["yaw_deg"], obs["self"]["pitch_deg"], obs["self"]["alive"]
            obs, _ = ad.step(act)
            rows.append({"k": k, "look": act.look, "turn": act.turn, "pitch": act.pitch,
                         "dyaw": round(wrap_deg(obs["self"]["yaw_deg"] - y0), 4),
                         "dpitch": round(obs["self"]["pitch_deg"] - p0, 4),
                         "alive": [alive0, obs["self"]["alive"]], "sent": obs["extra"]["openfire_action"]})
    finally:
        ad.close()
    out = {"config": CONFIG, "seed": args.seed, "caps": ad.capabilities().get(SMOOTH_LOOK_KEY),
           "look_audit": ad.look_audit, "rows": rows}
    Path(args.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
    ok = ad.look_audit.get("mismatch", 1) == 0 and ad.look_audit.get("checked", 0) > 0
    print(json.dumps({"ok": ok, "look_audit": ad.look_audit, "out": args.out}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
