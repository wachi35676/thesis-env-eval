"""The crash rule of the R-1b plan, section 3 (draft 2, 2026-11-17), as code. Standard library only.

What counts as a crash (3.1): after the first observation of a launch, the game process exits, the
game stops answering and the stall rule fires, or the connection is lost. NOT crashes (they keep
R-1's own rules): a launch that fails before its first observation, a stop by the memory or disk
guard, a stop file, the key guard, a refusal because a pinned file changed. ``classify`` sorts an
exception into one of these.

The rule (3.3 for an evaluation episode, 3.4 for a training episode), per game, counters on disk:

* A crashed episode is replayed on its seed in fresh launches. The first crash counts as one.
* A replay that crashes at the SAME step as the crash before it adds one to the run. A replay that
  crashes at a DIFFERENT step starts the run again at one for the new step.
* Ten crashes in a row at one step (the first crash and nine replays) END the game's part.
* A replay that completes the episode (3.3) or runs past the crash step (3.4) AND matched the cut
  record up to the crash step is a RANDOM crash: the crash is counted and the run carries on.
* A replay that completes but did NOT match the cut record up to the crash step is not the same
  episode: it is recorded and the game PAUSES at once (H176, draft 4 section 3.3 item 4).
* Row 22 (proposed): MORE than 30 random crashes in one game, or 30 replays of one episode with no
  verdict, PAUSES the game. A pause never ends, discards or replaces anything. A person decides one
  of two things (draft 4 section 3.7): ``resume`` unchanged, or ``end_at_pause``. Every record stays.
"""
from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path
from typing import Any, Mapping

from . import plan_f as P

CRASH_KINDS = ("process_exit", "stall", "connection_lost")
NOT_CRASH_KINDS = ("launch_failed", "memory_guard", "disk_guard", "stop_file", "key_guard", "pin_changed", "other")


class Paused(RuntimeError):
    """The game is paused by row 22. Nothing runs until a person resumes it."""


class Ended(RuntimeError):
    """The game's part ended by the crash rule. Nothing more is played or replayed."""


def classify(exc: BaseException | None, *, first_obs: bool, stall: bool = False, process_exited: bool = False,
             guard: str | None = None) -> str:
    """One of CRASH_KINDS or NOT_CRASH_KINDS.

    ``guard`` names a stop by our own side (memory_guard, disk_guard, stop_file, key_guard,
    pin_changed); it always wins, since those are never crashes. Before the first observation of
    a launch nothing is a crash: that is a failed launch, retried by R-1's rule."""
    if guard is not None:
        if guard not in NOT_CRASH_KINDS:
            raise ValueError(f"unknown guard {guard!r}")
        return guard
    try:
        from ..reflex.obs_guard import ObsKeyViolation
        if isinstance(exc, ObsKeyViolation):
            return "key_guard"
    except Exception:                                                     # noqa: BLE001
        pass
    if not first_obs:
        return "launch_failed"
    if stall:
        return "stall"
    if process_exited:
        return "process_exit"
    if isinstance(exc, (ConnectionError, EOFError, TimeoutError, socket.timeout, BrokenPipeError)):
        return "connection_lost"
    return "other"


def is_crash(kind: str) -> bool:
    return kind in CRASH_KINDS


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class GameLedger:
    """All crash counters of one game, kept in one JSON file and rewritten atomically after
    every event (R-1 kept its failure count in memory only; a loop restart lost it)."""

    def __init__(self, path: str | os.PathLike[str], game: str) -> None:
        self.path = Path(path)
        if self.path.exists():
            self.s = json.loads(self.path.read_text(encoding="utf-8"))
            if self.s.get("game") != game:
                raise ValueError(f"ledger {self.path} is for {self.s.get('game')}, not {game}")
        else:
            self.s = {"game": game, "status": "running", "random_crashes": 0, "episodes": {}, "history": [],
                      "rule": {"consistent_in_a_row": P.CONSISTENT_IN_A_ROW,
                               "random_crash_pause_over": P.RANDOM_CRASH_PAUSE_OVER,
                               "replays_no_verdict_pause_at": P.REPLAYS_NO_VERDICT_PAUSE_AT}}
            self._save()

    # ------------------------------------------------------------ state
    @property
    def status(self) -> str:
        return self.s["status"]

    def episode(self, key: str) -> dict[str, Any]:
        return self.s["episodes"].setdefault(key, {"crashes": [], "replays": [], "run_step": None, "run": 0,
                                                   "verdict": None, "no_verdict_replays": 0})

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.s, indent=1, default=str), encoding="utf-8")
        os.replace(tmp, self.path)

    def _log(self, event: str, **kw: Any) -> None:
        self.s["history"].append({"at": _now(), "event": event, **kw})

    def _body(self, info: Mapping[str, Any] | None) -> dict[str, int]:
        b = str((info or {}).get("body") or "unknown")
        return self.s.setdefault("per_body", {}).setdefault(b, {"crashes": 0, "replays": 0, "random": 0,
                                                                 "mismatched_replays": 0})

    @staticmethod
    def _no_gdb(info: Mapping[str, Any] | None) -> None:
        """Review P1-6 item 7: gdb changes timing and address layout. A run under gdb is an extra
        capture after a verdict, never an input to one."""
        if (info or {}).get("under_gdb"):
            raise ValueError("a run under gdb never classifies or completes an episode")

    def _open(self) -> None:
        if self.s["status"] == "paused":
            raise Paused(f"{self.s['game']} is paused: {self.s.get('pause', {}).get('reason')}")
        if self.s["status"] == "ended":
            raise Ended(f"{self.s['game']} part ended by the crash rule: {self.s.get('end')}")

    def _pause(self, reason: str, key: str | None) -> None:
        self.s["status"] = "paused"
        self.s["pause"] = {"at": _now(), "reason": reason, "episode": key}
        self._log("pause", reason=reason, episode=key)

    # ------------------------------------------------------------ events
    def crash(self, key: str, step: int, kind: str, info: Mapping[str, Any] | None = None) -> str:
        """A crash of episode ``key`` at control step ``step``: the step whose action was sent and
        did not return (draft 5 section 3.2), 0 for a crash during the episode's reset. The first
        call for an episode is its first crash; every later call is a replay that crashed.
        Returns "replay", "end" or "pause"."""
        if not is_crash(kind):
            raise ValueError(f"{kind!r} is not a crash; it follows R-1's own rules")
        self._no_gdb(info)
        self._open()
        e = self.episode(key)
        if e["verdict"] is not None:
            raise ValueError(f"episode {key} already has a verdict ({e['verdict']})")
        is_replay = bool(e["crashes"])
        pb = self._body(info)
        pb["crashes"] += 1
        pb["replays"] += int(is_replay)
        if is_replay:
            e["replays"].append({"at": _now(), "result": "crashed", "step": int(step)})
        if e["run_step"] == int(step) and e["run"] > 0:
            e["run"] += 1
        else:
            e["run_step"], e["run"] = int(step), 1
        e["crashes"].append({"at": _now(), "step": int(step), "kind": kind, "replay": is_replay, **dict(info or {})})
        self._log("crash", episode=key, step=int(step), kind=kind, run=e["run"], replay=is_replay)
        if e["run"] >= P.CONSISTENT_IN_A_ROW:
            e["verdict"] = "consistent"
            self.s["status"] = "ended"
            self.s["end"] = {"at": _now(), "episode": key, "step": int(step), "crashes_in_a_row": e["run"],
                             "replays": len(e["replays"])}
            self._log("end", episode=key, step=int(step))
            self._save()
            return "end"
        if self._replay_pause_due(e):
            self._pause(f"{len(e['replays'])} replays of {key} with no verdict", key)
            self._save()
            return "pause"
        self._save()
        return "replay"

    @staticmethod
    def _replay_pause_due(e: Mapping[str, Any]) -> bool:
        """Every 30th replay of one episode with no verdict pauses (30, then 60 after a resume)."""
        n = len(e["replays"])
        return n > 0 and n % P.REPLAYS_NO_VERDICT_PAUSE_AT == 0

    def replay_survived(self, key: str, matched_to_crash_step: bool, info: Mapping[str, Any] | None = None) -> str:
        """A replay of a crashed episode completed it (3.3) or ran past the crash step (3.4).
        Returns "random" (the crash is counted as random; for 3.3 this replay is the completed
        episode that is used), "replay" (no verdict: it diverged before the crash step), or
        "pause" (row 22). A paused game keeps the verdict just given."""
        self._no_gdb(info)
        self._open()
        e = self.episode(key)
        if not e["crashes"]:
            raise ValueError(f"episode {key} has no crash to replay")
        if e["verdict"] is not None:
            raise ValueError(f"episode {key} already has a verdict ({e['verdict']})")
        e["replays"].append({"at": _now(), "result": "survived", "matched": bool(matched_to_crash_step),
                             **dict(info or {})})
        pb = self._body(info)
        pb["replays"] += 1
        pb["random" if matched_to_crash_step else "mismatched_replays"] += 1
        if matched_to_crash_step:
            e["verdict"] = "random"
            self.s["random_crashes"] += 1
            self._log("random", episode=key, random_crashes=self.s["random_crashes"])
            if self.s["random_crashes"] > P.RANDOM_CRASH_PAUSE_OVER and not self.s.get("random_pause_given"):
                self.s["random_pause_given"] = True          # after a person resumes, the run goes on
                self._pause(f"{self.s['random_crashes']} random crashes in {self.s['game']}", key)
                self._save()
                return "pause"
            self._save()
            return "random"
        e["no_verdict_replays"] += 1
        self._log("mismatch", episode=key, replays=len(e["replays"]))
        if P.MISMATCH_PAUSES:
            # H176 (draft 4 section 3.3 item 4): the replay is not the same episode. That is a failure
            # of the instrument to repeat itself, never settled by keeping the run that survived.
            self._pause(f"a replay of {key} did not repeat the cut episode before its crash step", key)
            self._save()
            return "pause"
        if self._replay_pause_due(e):
            self._pause(f"{len(e['replays'])} replays of {key} with no verdict", key)
            self._save()
            return "pause"
        self._save()
        return "replay"

    def pause_for_defect(self, key: str, reason: str) -> None:
        """A record defect (driver review P2-AN), such as stored actions that stop short. It pauses
        the game and is never counted as a crash."""
        self._open()
        self._pause(reason, key)
        self._save()

    def end_at_pause(self, by: str, note: str) -> None:
        """Draft 4 section 3.7: the only other decision at a pause. The game's part ends as "ended by
        the crash rule", with the pause's reason named. Nothing recorded is changed or removed."""
        if self.s["status"] != "paused":
            raise ValueError("not paused")
        if not str(by).strip() or not str(note).strip():
            raise ValueError("an end at a pause names who decided and why")
        p = self.s.get("pause", {})
        self.s["status"] = "ended"
        self.s["end"] = {"at": _now(), "by": by, "note": note, "at_pause": p, "episode": p.get("episode")}
        self._log("end_at_pause", by=by, note=note)
        self._save()

    def resume(self, by: str, note: str) -> None:
        """Only a person lifts a pause (row 22). Nothing recorded is changed or removed."""
        if self.s["status"] != "paused":
            raise ValueError("not paused")
        if not str(by).strip() or not str(note).strip():
            raise ValueError("a resume names who decided and why")
        self.s["status"] = "running"
        self.s.setdefault("resumes", []).append({"at": _now(), "by": by, "note": note, "pause": self.s.pop("pause")})
        self._log("resume", by=by, note=note)
        self._save()
