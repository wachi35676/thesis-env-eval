"""CLI for the bug injection framework. Run from the repository root:

    python -m ufa.bugs <command> --spec <armed_set.json|toml> [options]

Commands
  validate    load and check the spec (catalogue rows, gate and oracle types, composition)
  apply       write the marked blocks into the patched copy (--target sabotage for the
              selftest tree); --build runs the spec's build command afterwards
  revert      copy the touched files back from the hook-only copy
  markers     list every marker block in a copy
  strip-hash  proof 1: strip the markers and compare with the hook-only copy
  replay      proof 2: disarmed replay hash, hook-only vs patched with nothing armed
  legs        run verification legs (pristine, armed, only, minus, sabotage) into --out
  report      proofs 3 and on from the cached legs: clean suite, sabotage, k-only
              placement, cross-trigger, agent share, foreclosing, perception
  confirm     three body class confirmation and ceiling check from the pristine leg
  loc         shared-code share in lines over saved streams

Exit code 0 when the command's proof passes (or it has none), 1 when it fails, 2 on error.
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path
from typing import Any

from . import patchctl
from .policies import load_factory
from .spec import composition, load_armed_set


def _dump(obj: Any, out: str | None) -> None:
    s = patchctl.dump(obj, out)
    print(s if len(s) < 6000 else s[:6000] + "\n... (truncated, see --out)")


def _bodies(items: list[str] | None, default: dict[str, str]) -> dict[str, Any]:
    if not items:
        return {k: load_factory(v) for k, v in default.items()}
    out = {}
    for it in items:
        name, _, ref = it.partition("=")
        out[name] = load_factory(ref or name)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.bugs", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["validate", "apply", "revert", "markers", "strip-hash", "replay", "legs",
                                        "report", "confirm", "loc"])
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", default=None, help="output file (or directory for legs/report/confirm)")
    ap.add_argument("--catalogue", default=None, help="path to bugs-with-sources.csv")
    ap.add_argument("--no-catalogue", action="store_true", help="skip the catalogue row check")
    ap.add_argument("--target", default="patched", choices=["patched", "sabotage"])
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--whole-tree", action="store_true")
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--policy", default="replay_v5")
    ap.add_argument("--no-baseline", action="store_true")
    ap.add_argument("--legs", nargs="+", default=["pristine"])
    ap.add_argument("--body", action="append", help="name=factory, e.g. random=random or coach=ufa.coach:Coach")
    ap.add_argument("--groups", type=int, nargs="+", default=[1, 2])
    ap.add_argument("--episodes", type=int, default=1)
    ap.add_argument("--ids", nargs="+", default=None, help="restrict only/minus/sabotage to these cause ids")
    ap.add_argument("--save-streams", action="store_true")
    ap.add_argument("--no-memory-check", action="store_true")
    ap.add_argument("--streams", nargs="+", default=None, help="stream files or globs for loc")
    ap.add_argument("--names", nargs="+", default=None, help="body names for confirm: random=X coach=Y pilot=Z")
    a = ap.parse_args(argv)

    try:
        aset = load_armed_set(a.spec, catalogue=a.catalogue, check_catalogue=not a.no_catalogue)
    except Exception as e:
        print(f"spec error: {e}", file=sys.stderr)
        return 2

    if a.command == "validate":
        from .spec import validate_armed_set
        probs = validate_armed_set(aset, catalogue=a.catalogue, check_catalogue=not a.no_catalogue)
        _dump({"game": aset.game, "causes": len(aset.causes), "composition": composition(aset),
               "warnings": probs}, a.out)
        return 0
    if a.command == "apply":
        man = patchctl.apply(aset, target=a.target)
        if a.build:
            man["build"] = patchctl.run_build(aset, target=a.target)
        _dump(man, a.out)
        return 0 if not a.build or man["build"].get("built") else 1
    if a.command == "revert":
        _dump(patchctl.revert(aset, target=a.target), a.out)
        return 0
    if a.command == "markers":
        _dump(patchctl.markers(aset, target=a.target), a.out)
        return 0
    if a.command == "strip-hash":
        r = patchctl.strip_hash(aset, target=a.target, whole_tree=a.whole_tree)
        _dump(r, a.out)
        return 0 if r["pass"] else 1

    from .runner import Runner
    from .verify import Legs, disarmed_replay, report

    runner = Runner(aset, check_memory=not a.no_memory_check, steps=a.steps, log=lambda m: print(m, flush=True))
    if a.command == "replay":
        r = disarmed_replay(aset, runner, seeds=a.seeds, steps=a.steps or 600, policy=a.policy,
                            baseline=not a.no_baseline)
        _dump(r, a.out)
        return 0 if r["pass"] else 1
    out_dir = Path(a.out or "bugs_out")
    loc_file = None
    if a.command == "loc" and a.out and a.out.lower().endswith(".json"):
        # --out DIR/loc.json writes that file; the legs directory is DIR (2026-11-06)
        loc_file, out_dir = a.out, Path(a.out).parent
    legs = Legs(aset, runner, out_dir, save_streams=a.save_streams, log=lambda m: print(m, flush=True))
    if a.command == "legs":
        bodies = _bodies(a.body, {"random": "random"})
        for leg in a.legs:
            if leg == "pristine":
                legs.pristine(bodies, a.groups, a.episodes, a.steps)
            elif leg == "armed":
                legs.armed(bodies, a.groups, a.episodes, a.steps)
            elif leg == "only":
                legs.only(bodies, a.groups, a.steps, ids=a.ids)
            elif leg == "minus":
                legs.minus(bodies, a.groups, a.steps, ids=a.ids)
            elif leg == "sabotage":
                (name, fac), = list(bodies.items())[:1]
                legs.sabotage(name, fac, a.groups, a.steps, ids=a.ids)
            else:
                print(f"unknown leg {leg}", file=sys.stderr)
                return 2
        print(json.dumps({x: len(legs.rows(x)) for x in ("pristine", "armed", "only", "minus", "sabotage")}))
        return 0
    if a.command == "report":
        r = report(legs)
        (out_dir / "report.json").write_text(json.dumps(r, indent=2, default=str), encoding="utf-8")
        from .verify import crosstrigger_markdown
        (out_dir / "CROSSTRIGGER.md").write_text(crosstrigger_markdown(r["crosstrigger"], aset.ids()),
                                                 encoding="utf-8")
        _dump({k: (v.get("pass") if isinstance(v, dict) else v) for k, v in r.items()}, None)
        ok = all(r[k].get("pass") for k in ("clean_suite", "sabotage", "gate_placement"))
        return 0 if ok else 1
    if a.command == "confirm":
        from .confirm import confirm
        names = dict(n.partition("=")[::2] for n in a.names) if a.names else None
        r = confirm(aset, legs.rows("pristine"), armed=legs.rows("armed"), names=names)
        (out_dir / "confirm.json").write_text(json.dumps(r, indent=2, default=str), encoding="utf-8")
        _dump({k: r.get(k) for k in ("confirmed_counts", "countable", "meets_minimum", "ceiling", "provisional",
                                     "pass", "error")}, None)
        return 0 if r.get("pass") else 1
    if a.command == "loc":
        from .loc import share_report
        from .stream import load_stream
        paths = sorted({p for g in (a.streams or []) for p in glob.glob(g)})
        if not paths:
            paths = [r["stream"] for leg in ("armed", "only", "sabotage", "pristine") for r in legs.rows(leg)
                     if r.get("stream")]
        r = share_report(aset, (load_stream(p) for p in paths))
        _dump(r, loc_file or str(out_dir / "loc.json") if a.out else None)
        return 0 if r["pass"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
