"""Acceptance of the generic coach v2 under the UNCHANGED rules (student ruling G1, 2026-11-08).

``ufa/coach/acceptance.py`` and ``acceptance_rules.json`` are used exactly as shipped. This
driver only swaps the coach body for ``GenericCoachV2`` and records the fingerprint of
``coach_v2.py`` instead of ``coach.py``. Everything else (the layer, the macro, the random
body, the seed groups, the meter and the pure evaluation) is the shipped module's own code.

    python -m ufa.coach.acceptance_v2 run --game openarena --out D:/fps-slr/pilot/coach-v2/passA
    python -m ufa.coach.acceptance_v2 run --game openarena --out .../passB --random-from .../passA
    python -m ufa.coach.acceptance_v2 report --games openarena ... --out .../passA
    python -m ufa.coach.acceptance_v2 diag --game openarena --out .../diag --groups 21001 --max-steps 300

``--random-from`` copies the random arm's records of an earlier v2 pass (same rules file, same
seed groups, same random body and runtime) instead of measuring them again; the copy is marked
in the record. ``diag`` is a diagnostic run OUTSIDE the instrument: its seed groups must lie in
21000 to 21999 and it writes ``"diagnostic": true``; it is never a measured pass.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import acceptance as A
from .coach import RandomBody
from .coach_v2 import COACH_VERSION as V2_VERSION
from .coach_v2 import GenericCoachV2, coach_fingerprint as v2_fingerprint


def make_body_v2(arm: str, caps: Any, seed: int) -> Any:
    if arm == "coach":
        return GenericCoachV2(caps, seed=seed, keep_trace=True)
    if arm == "random":
        return RandomBody(caps, seed=seed)
    raise ValueError(arm)


def install() -> None:
    """Point the shipped acceptance module at the v2 coach (module globals only, no file edit)."""
    A.make_body = make_body_v2
    A.coach_fingerprint = v2_fingerprint
    A.COACH_VERSION = V2_VERSION


def seed_random_from(game: str, out_root: Path, src_root: Path) -> int:
    """Start ``out_root/game/episodes.json`` with the random records of ``src_root``."""
    dst = out_root / game / "episodes.json"
    if dst.exists():
        return 0
    src = json.loads((src_root / game / "episodes.json").read_text(encoding="utf-8"))
    if src["rules_sha256"] != A.rules_hash():
        raise SystemExit(f"{src_root}: rules changed, random records cannot be reused")
    rnd = [e for e in src["episodes"] if e["arm"] == "random"]
    rec = {"game": game, "rules_sha256": A.rules_hash(), "coach_sha256": v2_fingerprint(),
           "coach_version": V2_VERSION, "episodes": rnd,
           "random_reused_from": str(src_root / game / "episodes.json"),
           "random_launches": [l for l in src.get("launches", []) if l.get("arm") == "random"]}
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    return len(rnd)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.coach.acceptance_v2")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--game", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--random-from", default=None)
    rp = sub.add_parser("report")
    rp.add_argument("--games", nargs="+", required=True)
    rp.add_argument("--out", required=True)
    d = sub.add_parser("diag")
    d.add_argument("--game", required=True)
    d.add_argument("--out", required=True)
    d.add_argument("--groups", nargs="+", type=int, required=True)
    d.add_argument("--episodes", type=int, default=1)
    d.add_argument("--max-steps", type=int, default=1000)
    sub.add_parser("hash")
    a = ap.parse_args(argv)
    install()

    def log(msg: str) -> None:
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    rules = A.load_rules()
    if a.cmd == "hash":
        print(json.dumps({"rules_sha256": A.rules_hash(), "coach_v2_sha256": v2_fingerprint(),
                          "coach_version": V2_VERSION}, indent=1))
    elif a.cmd == "run":
        out = Path(a.out)
        if a.random_from:
            n = seed_random_from(a.game, out, Path(a.random_from))
            log(f"[{a.game}] random records reused from {a.random_from}: {n}")
        A.run_game(a.game, out, rules, log)
    elif a.cmd == "diag":
        if not all(21000 <= g <= 21999 for g in a.groups):
            raise SystemExit("diagnostic seed groups must lie in 21000 to 21999")
        dr = json.loads(json.dumps(rules))
        dr["design"].update(seed_groups=a.groups, episodes_per_group=a.episodes, max_steps=a.max_steps,
                            launch_seed=a.groups[0] * 10)
        A.run_game(a.game, Path(a.out), dr, log, arms=("coach",))
        p = Path(a.out) / a.game / "episodes.json"
        rec = json.loads(p.read_text(encoding="utf-8"))
        rec["diagnostic"] = True
        p.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    else:
        print(A.report(Path(a.out), a.games))
    return 0


if __name__ == "__main__":
    sys.exit(main())
