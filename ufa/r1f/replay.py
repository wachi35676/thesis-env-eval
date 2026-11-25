"""The R-1b stream replay command (plan draft 2, section 3.7).

Feeds a recorded episode's stored actions back into the game, on the recorded seed, in a FRESH
launch, and reports the step reached and whether every step matched the recording.

Sources, in order of preference:
* the R-1b action log (``actionlog.py``): the action handed to the layer at every step, written
  before the step, so a crashed episode's in-flight action is there too. Replayed through the same
  layer version and aim helper, the layer must hand the adapter exactly the recorded ``applied``
  action, and the observation must hash to the recorded ``obs_sha``;
* a gzip stream (R-1's format, a ``.part`` or ``.crashed-N`` cut file included): when it is given
  too, every observation is compared in full and the first difference is named by key path. A
  stream alone (no action log) is replayed from its stored applied actions.

Usage (from the repository, the main checkout's venv, PYTHONPATH at the tree):

    python -m ufa.r1b.replay --game cube_2_sauerbraten --actions <file> [--stream <file>]
        --unit-dir <folder for the launch logs> --out <report.json>

The aim helper and the launch seed are read from the log's meta unless given.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Mapping

from ..contract import Action
from .actionlog import comparable, obs_sha, read_action_log, read_stream_tolerant


def first_diff(a: Any, b: Any, path: str = "") -> str | None:
    """Key path of the first difference between two JSON values, or None."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                return f"{path}/{k} (present on one side only)"
            d = first_diff(a[k], b[k], f"{path}/{k}")
            if d:
                return d
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{path} (length {len(a)} vs {len(b)})"
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_diff(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    return None if a == b else f"{path} ({a!r} vs {b!r})"[:300]


def load_record(actions: str | Path | None, stream: str | Path | None) -> dict[str, Any]:
    rec: dict[str, Any] = {"meta": {}, "intended": {}, "applied": {}, "obs_sha": {}, "obs": {}, "source": []}
    if actions:
        a = read_action_log(actions)
        rec.update(meta=a["meta"], intended=a["intended"], applied=a["applied"], obs_sha=a["obs_sha"],
                   end=a["end"], torn=a["torn"], last_obs_step=a["last_obs_step"], in_flight=a["in_flight"])
        rec["source"].append("action_log")
    if stream:
        rows = list(read_stream_tolerant(stream))
        smeta = rows[0].get("meta", {}) if rows and "meta" in rows[0] else {}
        for r in rows:
            if "i" in r:
                i = int(r["i"])
                rec["obs"][i] = r.get("obs")
                if not actions and r.get("action") is not None:
                    rec["applied"][i] = r["action"]
        if not actions:
            rec["meta"] = smeta
            rec["last_obs_step"] = max(rec["obs"]) if rec["obs"] else -1
            rec["in_flight"] = []
        rec["stream_meta"] = smeta
        rec["source"].append("stream")
    return rec


def replay_on(layer: Any, rec: Mapping[str, Any], *, stop_at_first_diff: bool = False) -> dict[str, Any]:
    """Replay ``rec`` on a launched layer whose last episode is behind it. Never raises for a game
    crash: a lost connection or a dead game is reported as ``crashed`` with its step."""
    meta = rec["meta"]
    seed = int(meta["seed"])
    intended: Mapping[int, Any] = rec["intended"]
    applied: Mapping[int, Any] = rec["applied"]
    steps_known = sorted(set(intended) | set(applied))
    last_t = max(steps_known) if steps_known else 0
    out: dict[str, Any] = {"seed": seed, "recorded_steps": last_t, "recorded_last_obs_step": rec.get("last_obs_step"),
                           "in_flight_recorded": list(rec.get("in_flight") or []), "step_reached": -1,
                           "diffs": 0, "first_diff": None, "crashed": None, "compared_full_obs": 0,
                           "compared_obs_sha": 0, "compared_applied": 0}
    t0 = time.time()

    def check(t: int, obs: Mapping[str, Any]) -> None:
        if t in rec["obs"] and rec["obs"][t] is not None:
            out["compared_full_obs"] += 1
            d = first_diff(comparable(rec["obs"][t]), comparable(obs))
            if d:
                out["diffs"] += 1
                out["first_diff"] = out["first_diff"] or {"step": t, "what": "obs", "path": d}
        elif t in rec["obs_sha"]:
            out["compared_obs_sha"] += 1
            if rec["obs_sha"][t] != obs_sha(obs):
                out["diffs"] += 1
                out["first_diff"] = out["first_diff"] or {"step": t, "what": "obs_sha", "path": None}

    try:
        obs = layer.reset(seed)
    except Exception as e:                                                # noqa: BLE001
        out["crashed"] = {"step": 0, "error": repr(e)[:300], "at": "reset"}
        out["wall_s"] = round(time.time() - t0, 2)
        return out
    out["step_reached"] = 0
    check(0, obs)
    for t in range(1, last_t + 1):
        if stop_at_first_diff and out["first_diff"]:
            break
        src = intended.get(t) if t in intended else applied.get(t)
        if src is None:
            out["first_diff"] = out["first_diff"] or {"step": t, "what": "missing action", "path": None}
            break
        a = Action.from_dict(src)
        try:
            obs, _ = layer.step(a)
        except Exception as e:                                            # noqa: BLE001
            out["crashed"] = {"step": t, "error": repr(e)[:300], "at": "step"}
            break
        out["step_reached"] = t
        if t in applied and applied[t] is not None:
            out["compared_applied"] += 1
            got = layer.last_applied.to_dict() if getattr(layer, "last_applied", None) is not None else None
            d = first_diff(applied[t], got)
            if d:
                out["diffs"] += 1
                out["first_diff"] = out["first_diff"] or {"step": t, "what": "applied action", "path": d}
        check(t, obs)
    out["matched"] = out["diffs"] == 0 and out["crashed"] is None and out["step_reached"] == last_t
    lo = rec.get("last_obs_step")
    out["ran_past_recorded_crash_step"] = bool(lo is not None and out["step_reached"] > lo)
    out["wall_s"] = round(time.time() - t0, 2)
    return out


def matched_to_step(cut: Mapping[str, Any], new: Mapping[str, Any], upto: int) -> tuple[bool, str | None]:
    """Did a NEW action log (a body's rerun of a crashed evaluation episode, plan 3.3) match the
    CUT one at every step up to ``upto``: the same action handed to the layer and the same
    observation hash? A rerun that completes is a random crash only if this holds."""
    for t in range(0, upto + 1):
        if t >= 1 and cut["intended"].get(t) != new["intended"].get(t):
            return False, f"action differs at step {t}"
        if cut["obs_sha"].get(t) != new["obs_sha"].get(t):
            return False, f"observation differs at step {t}"
    return True, None


def write_guard(*paths: str | Path) -> None:
    """Review P1-7: the replay command is a diagnosis tool. It never writes under a run root
    (``plan.NO_WRITE_ROOTS``) or into any ``units`` folder, so it can never touch a unit record
    or an analysed file."""
    from . import plan_f as P
    for p in paths:
        n = str(Path(p).resolve()).replace("\\", "/").lower().rstrip("/") + "/"
        for root in P.NO_WRITE_ROOTS:
            r = root.lower().rstrip("/") + "/"
            if n.startswith(r):
                raise SystemExit(f"refused: the replay command never writes under {root}")
        if "/units/" in n:
            raise SystemExit("refused: the replay command never writes into a units folder")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.r1b.replay")
    ap.add_argument("--game", required=True)
    ap.add_argument("--actions", default=None)
    ap.add_argument("--stream", default=None)
    ap.add_argument("--aim-version", default=None)
    ap.add_argument("--launch-seed", type=int, default=None)
    ap.add_argument("--unit-dir", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if not a.actions and not a.stream:
        ap.error("give --actions or --stream")
    write_guard(a.out, a.unit_dir)
    from .launch_f import close_launch, make_env
    rec = load_record(a.actions, a.stream)
    meta = rec["meta"]
    ver = a.aim_version or meta.get("aim_helper")
    ls = a.launch_seed if a.launch_seed is not None else meta.get("launch_seed")
    if ver is None or ls is None:
        ap.error("the aim helper and the launch seed are not in the record; give them")
    layer, lrec = make_env(a.game, str(ver), int(ls), a.unit_dir)
    try:
        res = replay_on(layer, rec)
    finally:
        close_launch(layer, lrec)
    res.update(game=a.game, sources=rec["source"], actions=a.actions, stream=a.stream, launch=lrec)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("step_reached", "recorded_steps", "matched", "first_diff", "crashed")},
                     default=str))
    return 0 if res.get("matched") else 2


if __name__ == "__main__":
    sys.exit(main())
