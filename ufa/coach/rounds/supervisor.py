"""Supervisor of the coach v3 round games. Starts, pauses and resumes them by machine state only.

Built after ``bridges/openfire/humanlike/mixtest/auto_supervisor.py`` (2026-11-14). It never reads an
episode's numbers. It only does what a person would do by hand: it starts ``driver run`` for the
next game through the slot tool, it writes the round's STOP file so a running game stops at its
next cell boundary, and it removes that file once no game of the round runs.

Every 60 seconds it reads free commit and free physical memory, whether the OpenFire first look
fleet runs (by identity, the rule of the mixtest supervisor), whether that study's supervisor is
alive and whether its STAGE1-COMPLETE.flag exists, whether another game job holds a shared slot
in ``D:/fps-slr/locks``, and which of its own games run.

  PRIORITY  The first look study has machine priority until its STAGE1-COMPLETE.flag exists.
            Its gate counts ``ufa.coach.rounds`` with ``run`` as a game job, so the two never run
            together. To take turns without starving either: while the flag is absent and that
            study's supervisor is alive, this supervisor starts a game only after the first look
            fleet has been idle for YIELD_S seconds (long enough for that supervisor's three
            checks and its launch grace), and after each of its own games it waits YIELD_S again
            before the next. While the fleet runs it starts nothing and pauses its own games.
  START     no fleet, no foreign game job, free commit >= 13 GiB and free physical >= 8 GiB on 3
            consecutive checks. One lane by default. With --max-lanes N a further lane opens only
            when commit >= 13 + 7 k GiB and physical >= 8 + 4 k GiB for the k-th extra lane, and
            never two games of one runtime family at once. Games that need the screen run only
            with --allow-screen. Order is the plan's, cheapest first.
  PAUSE     own games run and free commit < 10 GiB or free physical < 5 GiB, or the fleet runs:
            write the STOP file. The game ends its current episode and stops cleanly.
  CLEAR     no own game runs and the STOP file is present: remove it.
  STALL     an own game whose heartbeat is older than STALL_S is reported at once (event STALL),
            and killed after KILL_S, which the driver counts as a failed attempt of that cell.
  HOLD      a game whose run exits with a refusal (pins, waits, defect) is not started again.
  EXIT      every game finished or held, or a file SUPERVISOR-STOP in the round folder.

    python -m ufa.coach.rounds.supervisor --round 0 --detach     start detached, hidden, below normal
    python -m ufa.coach.rounds.supervisor --round 0              the loop itself
"""
from __future__ import annotations

import argparse
import re
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import driver as D
from .games import GAMES

GiB = 1024 ** 3
START_COMMIT, START_PHYS = 13 * GiB, 8 * GiB
PAUSE_COMMIT, PAUSE_PHYS = 10 * GiB, 5 * GiB
LANE_COMMIT_STEP, LANE_PHYS_STEP = 7 * GiB, 4 * GiB
START_STREAK = 3
PERIOD_S = 60
YIELD_S = 600
STALL_S = 900
KILL_S = 2700
FLAGS = 0x00000200 | 0x08000000 | 0x01000000 | 0x00004000     # new group, no window, breakaway, below normal
NOWIN = 0x08000000
SLOT_RUN = Path("D:/fps-slr/adapters/tools/slot_run.py")
LOCKS = Path("D:/fps-slr/locks")
MIX = D.main_repo() / "bridges" / "openfire" / "humanlike" / "mixtest"      # P2-16, the study writes there
MIX_FLAG = MIX / "runs" / "stage1" / "STAGE1-COMPLETE.flag"
REFUSAL_EXITS = {D.EXIT_REFUSED, D.EXIT_PIN, D.EXIT_DEFECT}
RETRY_EXITS = {D.EXIT_OK, D.EXIT_MEMORY, D.EXIT_STOPPED, D.EXIT_BUSY}
MAX_UNKNOWN_EXITS = 3
#: Section 24.6. Three consecutive games failing at launch, before any step, stop the supervisor.
BREAKER_LAUNCH_FAILURES = 3


# ---------------------------------------------------------------- the pure decision
def lanes_allowed(commit: float | None, phys: float | None, max_lanes: int) -> int:
    if commit is None or phys is None or commit < START_COMMIT or phys < START_PHYS:
        return 0
    n = 1
    while n < max_lanes and commit >= START_COMMIT + n * LANE_COMMIT_STEP and phys >= START_PHYS + n * LANE_PHYS_STEP:
        n += 1
    return n


def decide(r: dict[str, Any], s: dict[str, Any], max_lanes: int = 1) -> tuple[str, int]:
    """One action from one reading ``r`` and the state ``s`` (updates ``s["streak"]``).
    r: commit, phys, fleet_running, mix_priority, fleet_idle_s, since_own_end_s, own_running, stop_file,
       sup_stop, foreign_job, todo. Returns (action, lanes to fill), action one of exit_requested,
       done, pause, hold, clear_stop, start, wait."""
    if r.get("sup_stop"):
        return "exit_requested", 0
    if not r.get("todo") and not r.get("own_running"):
        return "done", 0
    low = r["commit"] is None or r["phys"] is None or r["commit"] < PAUSE_COMMIT or r["phys"] < PAUSE_PHYS
    unknown = r.get("fleet_running") is None                    # the process query failed, fail closed (P1-7)
    if r.get("own_running"):
        if low:
            s["streak"] = 0
            return ("hold", 0) if r.get("stop_file") else ("pause", 0)
        if r.get("fleet_running") or unknown:
            s["streak"] = 0
            return ("hold", 0) if r.get("body_stop_file") else ("pause_at_body", 0)
        if r.get("stop_file") or r.get("body_stop_file"):
            return "hold", 0
    elif r.get("stop_file") or r.get("body_stop_file"):
        s["streak"] = 0
        return "clear_stop", 0
    if unknown or r.get("fleet_running") or r.get("foreign_job"):
        s["streak"] = 0
        return "wait", 0
    if r.get("mix_priority") and (r.get("fleet_idle_s", 0) < YIELD_S or r.get("since_own_end_s", 1e9) < YIELD_S):
        s["streak"] = 0
        return "wait", 0
    n = lanes_allowed(r["commit"], r["phys"], max_lanes)
    s["streak"] = s.get("streak", 0) + 1 if n else 0
    free = n - int(r.get("own_running") or 0)
    if s["streak"] >= START_STREAK and free > 0 and r.get("todo"):
        return "start", free
    return ("hold" if r.get("own_running") else "wait"), 0


def shares_machine(g: str, plan: dict[str, Any] | None = None) -> bool:
    """Section 35 item 9. Lockstep and timescale games may share the machine with other games. A real time game, a
    game whose class is unknown or not in the plan, and a game the plan marks to run alone, runs with nothing beside
    it. The class is read from the plan, written before name, never from the live adapter source."""
    gp = ((plan or {}).get("games") or {}).get(g) or {}
    return gp.get("timing_class") in ("lockstep", "timescale") and not gp.get("runs_alone")


def pick(todo: list[str], running_families: set[str], n: int, allow_screen: bool, held: set[str],
         running: list[str] | None = None, plan: dict[str, Any] | None = None) -> list[str]:
    out, fams = [], set(running_families)
    running = list(running or [])
    if any(not shares_machine(r, plan) for r in running):
        return []                                    # a real time game runs alone
    for g in todo:
        if len(out) >= n:
            break
        if g in held or (D.NEEDS_SCREEN.get(g) and not allow_screen):
            continue
        f = GAMES[g].family
        if f in fams:
            continue
        if not shares_machine(g, plan):
            if running or out:
                continue                             # it waits until nothing else runs
            return [g]
        out.append(g)
        fams.add(f)
    return out


# ---------------------------------------------------------------- readings
def memory() -> tuple[int | None, int | None]:
    o = D._ps_json("Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory,FreeVirtualMemory | "
                   "ConvertTo-Json -Compress")
    try:
        return int(o["FreeVirtualMemory"]) * 1024, int(o["FreePhysicalMemory"]) * 1024
    except (TypeError, KeyError, ValueError):
        return None, None


def mix_supervisor_alive(procs: list[dict[str, Any]]) -> bool:
    return any("auto_supervisor.py" in str(p.get("CommandLine") or "") and "mixtest" in str(p.get("CommandLine") or "")
               for p in procs)


_ROUND_ARG = re.compile(r"--round[ =](\d+)")


def round_of(cmd: Any) -> int | None:
    m = _ROUND_ARG.search(str(cmd or ""))
    return int(m.group(1)) if m else None


def other_round_jobs(rnd: int, procs: list[dict[str, Any]] | None) -> list[str] | None:
    """Ruling of 2026-11-15 on P1-D: a supervisor or driver of any OTHER round that is running. None when the
    process query failed (the caller fails closed)."""
    if procs is None:
        return None
    # review P2-B: one matcher for the driver and the supervisor (module or script path, read only commands
    # ignored, no round number counts as busy), the supervisor's own process and its ancestors excluded
    return D.rounds_jobs(procs, rnd, own_pids=D.own_ancestry(procs))


def foreign_slot_jobs(own_pids: set[int], rnd: int | None = None) -> list[str]:
    """Slot jobs this supervisor did not start. A rounds job of another round counts as foreign (ruling on
    P1-D); only a rounds job of this supervisor's own round is exempt, as before."""
    out = []
    if not LOCKS.exists():
        return out
    for p in LOCKS.glob("slot*.lock"):
        try:
            d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            pid = int(d.get("pid"))
        except (OSError, ValueError, TypeError):
            continue
        cmd = str(d.get("cmd"))
        same_round = "ufa.coach.rounds" in cmd and (rnd is None or round_of(cmd) == rnd)
        if pid not in own_pids and D._pid_alive(pid) and not same_round:
            out.append(f"{p.name} pid {pid} {cmd[:80]}")
    return out


def heartbeat_age(hb: Path, started: float) -> float | None:
    """Sections 34 and 35 item 1. The age of a running game's heartbeat, from its modified time in a listing
    of its folder. Neither the file nor its attributes are opened: the driver replaces it with ``os.replace``
    many times a second, and on Windows a reader holding it open makes that replace fail with PermissionError,
    which aborted episodes of arena and sandstorm_cla_go in Round 0. ``os.stat`` still takes a short attribute
    handle on the file, measured to make about 0.6 per cent of replaces fail (34.2 item 3). A listing by
    ``os.scandir`` reads the folder, and ``DirEntry.stat`` of a plain file on Windows answers from that
    listing without a call on the file, measured to make none fail (``tools/coach_rounds/heartbeat_stress.py``)."""
    try:
        with os.scandir(hb.parent) as it:
            for e in it:
                if e.name == hb.name:
                    return time.time() - max(e.stat(follow_symlinks=False).st_mtime, started)
    except OSError:
        return None
    return None


def _popen(cmd: list[str], **kw: Any) -> Any:
    return subprocess.Popen(cmd, creationflags=FLAGS, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, close_fds=True, **kw)


class Supervisor:
    def __init__(self, rnd: int, max_lanes: int = 1, allow_screen: bool = False, mode: str = "run", *,
                 spawn=None, memory_fn=None, procs_fn=None, period: float | None = None,
                 holder_wait: float = 10.0) -> None:
        if mode not in ("run", "smoke"):
            raise SystemExit(f"unknown mode {mode}")
        # the record note of 2026-11-15: every outside call goes through these, so the stand-in mode and the
        # tests drive the real start path with only the spawn itself replaced
        self.spawn = spawn or _popen
        self.memory_fn = memory_fn or memory
        self.procs_fn = procs_fn or D.processes
        self.period = PERIOD_S if period is None else period
        self.holder_wait = holder_wait
        self.rnd, self.max_lanes, self.allow_screen, self.mode = rnd, max_lanes, allow_screen, mode
        self.root = D.out_dir(rnd)
        self.log_path = self.root / "supervisor.log"
        self.events = self.root / "supervisor-events.jsonl"
        self.stop_file = self.root / "STOP"
        self.body_stop = self.root / "STOP-AT-BODY"
        self.sup_stop = self.root / "SUPERVISOR-STOP"
        self.state_path = self.root / "supervisor-state.json"
        self.jobs: dict[str, dict[str, Any]] = {}
        self.s: dict[str, Any] = {"streak": 0, "held": {}, "unknown_exits": {}, "fleet_last_seen": 0.0,
                                  "own_last_end": 0.0, "launch_failures_in_a_row": [], "tripped": False}
        self.breaker_path = self.root / "CIRCUIT-BREAKER.md"
        self.check_eol = True
        self.screen_confirmation: str | None = None
        #: section 35 item 2, the driver state the smoke mode smokes under, read once at the start of the loop
        self.digest: str | None = None
        self._smoke_seen: dict[str, tuple[int, bool]] = {}
        self.needs_reason: dict[str, list[Any]] = {}

    def log(self, msg: str, r: dict[str, Any] | None = None, kind: str | None = None) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        mem = ""
        if r:
            mem = " (commit %s GiB, phys %s GiB, fleet %s, own %s)" % (
                None if r["commit"] is None else round(r["commit"] / GiB, 2),
                None if r["phys"] is None else round(r["phys"] / GiB, 2), r.get("fleet_running"), r.get("own_running"))
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(f"{D.now()} {msg}{mem}\n")
        if kind:
            with open(self.events, "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": D.now(), "event": kind, "msg": msg,
                                    "commit": r and r["commit"], "phys": r and r["phys"]}) + "\n")

    def todo(self, plan: dict[str, Any]) -> list[str]:
        out = []
        for g, gp in plan["games"].items():
            if gp.get("waits") or g in self.s["held"] or g in self.jobs:
                continue
            if D.NEEDS_SCREEN.get(g) and not self.allow_screen:
                continue                       # waits for a free screen, listed at the end, never started here
            if self.mode == "smoke":
                # section 35 item 2: every ready game with no smoke under the current driver state is smoked. A
                # game whose smoke under this state passed is done. A game whose smoke under this state failed
                # is never retried here (26.5 item 1): a person reruns it by name with --retry-reason, and the
                # retry gate of section 32 item 8 is applied by the driver to every start
                if self.smoke_needed(g):
                    out.append(g)
                continue
            p = D.out_dir(self.rnd, g) / "episodes.json"
            if p.exists():
                rec = json.loads(p.read_text(encoding="utf-8"))
                if rec.get("finished"):
                    continue
                if rec.get("held") and not rec.get("held_ruling"):
                    # section 28 item 4: a hold read from disk, so it survives a restart of the supervisor
                    self.s["held"][g] = "held for a ruling (on disk)"
                    continue
            out.append(g)
        return out

    def smoke_needed(self, g: str) -> bool:
        digest = self.digest or D.driver_digest()
        hist = D.smoke_history(self.rnd, g)
        seen = self._smoke_seen.get(g)
        if seen is not None and seen[0] == len(hist):
            return seen[1]
        same = [h for h in hist if D.smoke_digest(self.rnd, g, h) == digest]
        need = not same
        if same and not any(h.get("passed") for h in same):
            self.needs_reason[g] = [h.get("attempt") for h in same]
        else:
            self.needs_reason.pop(g, None)
        self._smoke_seen[g] = (len(hist), need)
        return need

    def start_game(self, g: str) -> bool:
        """Start one game job. Returns False and starts nothing when a pre start check fails."""
        if self.digest is not None and D.driver_digest() != self.digest:
            # section 35 item 7: the driver files changed while the supervisor ran, so nothing more starts
            self.s["digest_moved"] = True
            self.log(f"NOT STARTED {g}: the driver state moved from {self.digest} to {D.driver_digest()} while the "
                     "supervisor ran", kind="digest_moved")
            return False
        if not SLOT_RUN.exists():
            self.log(f"NOT STARTED {g}: the slot tool {SLOT_RUN} is missing", kind="not_started")
            return False
        if GAMES[g].family == "WSL":
            procs = self.procs_fn()
            if procs is None:
                self.log(f"NOT STARTED {g}: the process query failed, the WSL session holder cannot be checked",
                         kind="not_started")
                return False
            if not D.wsl_holder(procs):
                hp = self.spawn(["wsl.exe", "-d", "Ubuntu", "--exec", "tail", "-f", "/dev/null"])
                self.log(f"WSL session holder started, pid {hp.pid}", kind="holder_start")
                time.sleep(self.holder_wait)
        interp = sys.executable
        log = self.root / g / "job.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        cmd = [interp, "-B", str(SLOT_RUN), str(log), "--", interp, "-B", "-m", "ufa.coach.rounds.driver", self.mode,
               "--round", str(self.rnd), "--game", g]
        if D.NEEDS_SCREEN.get(g):
            if not self.allow_screen:
                self.log(f"NOT STARTED {g}: it needs a free screen and the supervisor runs without --allow-screen",
                         kind="not_started")
                return False
            if not (self.screen_confirmation or "").strip():
                self.log(f"NOT STARTED {g}: --allow-screen needs --screen-confirmation (review P2-3)",
                         kind="not_started")
                return False
            cmd += ["--allow-screen", "--screen-confirmation", self.screen_confirmation]
        if self.mode == "run":
            cmd += ["--started-by", "supervisor"]   # section 35 item 3, recorded by the driver, never blocks
        env = dict(os.environ, PYTHONPATH=str(D.REPO))
        env.pop("UFA_ADAPTER_FIXES", None)
        p = self.spawn(cmd, cwd=str(D.REPO), env=env)
        self.jobs[g] = {"proc": p, "pid": p.pid, "started": time.time(), "stall_reported": False}
        self.log(f"START {g} pid {p.pid}: {' '.join(cmd[-7:])}", kind="start")
        return True

    def poll_jobs(self) -> None:
        for g, j in list(self.jobs.items()):
            rc = j["proc"].poll()
            hb = (D.smoke_dir(self.rnd, g) if self.mode == "smoke" else D.out_dir(self.rnd, g)) / "heartbeat.json"
            age = heartbeat_age(hb, j["started"])
            if rc is None:
                ref = age if age is not None else time.time() - j["started"]
                if ref > STALL_S and not j["stall_reported"]:
                    j["stall_reported"] = True
                    self.log(f"STALL {g}: no heartbeat for {int(ref)} s, reported at once", kind="stall")
                    (self.root / "STALL.flag").write_text(f"{D.now()} {g} {int(ref)} s\n", encoding="utf-8")
                if ref > KILL_S:
                    kill = getattr(j["proc"], "kill_tree", None)
                    if callable(kill):
                        kill()
                    else:
                        subprocess.run(["taskkill", "/PID", str(j["pid"]), "/T", "/F"], capture_output=True,
                                       creationflags=NOWIN)
                    self.log(f"KILLED {g} after {int(ref)} s without a heartbeat (a machine fault for the cell)",
                             kind="kill")
                continue
            del self.jobs[g]
            self.s["own_last_end"] = time.time()
            if rc == D.EXIT_LAUNCH:
                # section 24.6. Held, never started again by the supervisor, and counted for the breaker
                self.s["held"][g] = rc
                self.s["launch_failures_in_a_row"].append(g)
                self.log(f"LAUNCH FAILURE {g}: failed at launch before any step, held "
                         f"({len(self.s['launch_failures_in_a_row'])} in a row)", kind="launch_failure")
                if len(self.s["launch_failures_in_a_row"]) >= BREAKER_LAUNCH_FAILURES:
                    self.trip()
                continue
            self.s["launch_failures_in_a_row"] = []
            if rc in REFUSAL_EXITS:
                self.s["held"][g] = rc
                self.log(f"HELD {g}: run exited {rc} (a refusal), not started again", kind="held")
            elif rc in RETRY_EXITS:
                self.log(f"{g} exited {rc}", kind="exit")
            else:
                n = self.s["unknown_exits"][g] = self.s["unknown_exits"].get(g, 0) + 1
                self.log(f"{g} exited {rc} ({n} unexplained)", kind="exit")
                if n >= MAX_UNKNOWN_EXITS:
                    self.s["held"][g] = rc
                    self.log(f"HELD {g}: {n} unexplained exits", kind="held")

    def trip(self) -> None:
        """Section 24.6. Write the breaker report and stop starting games."""
        gs = self.s["launch_failures_in_a_row"]
        lines = [f"# Circuit breaker, round {self.rnd}, mode {self.mode}", "",
                 f"Tripped at {D.now()} after {len(gs)} consecutive games failed at launch before any step.",
                 "The supervisor started no further game and exited. Nothing was retried.", "",
                 "| game | job log | last smoke or run record |", "|---|---|---|"]
        for g in gs:
            rec = (D.smoke_dir(self.rnd, g) if self.mode == "smoke" else D.out_dir(self.rnd, g))
            err = ""
            if self.mode == "smoke":
                sr = D.latest_smoke(self.rnd, g) or {}
                err = str(sr.get("error") or "")[:300]
            lines.append(f"| {g} | {self.root / g / 'job.log'} | {rec} {err} |")
        lines += ["", "A person reads the job logs, fixes the shared cause, and starts the supervisor again."]
        self.breaker_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.s["tripped"] = True
        self.log(f"CIRCUIT BREAKER: {gs} failed at launch in a row, report {self.breaker_path}", kind="breaker")

    def reading(self, plan: dict[str, Any]) -> dict[str, Any]:
        commit, phys = self.memory_fn()
        procs = self.procs_fn()
        fleet = D.mix_fleet_running(procs)
        if fleet or procs is None:
            self.s["fleet_last_seen"] = time.time()
        prio = (not MIX_FLAG.exists()) and (procs is None or mix_supervisor_alive(procs))
        own = {j["pid"] for j in self.jobs.values()}
        return {"commit": commit, "phys": phys, "fleet_running": None if procs is None else bool(fleet),
                "mix_priority": prio, "body_stop_file": self.body_stop.exists(),
                "fleet_idle_s": time.time() - self.s["fleet_last_seen"] if self.s["fleet_last_seen"] else 1e9,
                "since_own_end_s": time.time() - self.s["own_last_end"] if self.s["own_last_end"] else 1e9,
                "own_running": len(self.jobs), "stop_file": self.stop_file.exists(),
                "sup_stop": self.sup_stop.exists(),
                "foreign_job": bool(foreign_slot_jobs(own, self.rnd)) or bool(other_round_jobs(self.rnd, procs)),
                "todo": self.todo(plan)}

    def loop(self) -> int:
        plan = D.load_plan(self.rnd)
        bad = D.env_problems()
        if plan.get("outing") and self.max_lanes != 1:
            # ruling on P1-D: the first outing runs one game at a time with nothing beside it
            bad.append("an outing round runs one game at a time (max lanes 1)")
        others = other_round_jobs(self.rnd, self.procs_fn())
        if others is None:
            bad.append("the process query failed, so a supervisor or driver of another round cannot be ruled out")
        elif others:
            bad.append(f"a supervisor or driver of another round is running: {others[:3]}")
        # sections 35 items 2 and 7: the supervisor starts games only under a driver state a recorded review
        # cleared, in both modes, and checks before every start that it has not moved
        self.digest = D.driver_digest()
        if self.digest not in {r.get("driver_digest") for r in D.load_reviews()}:
            bad.append(f"the driver state {self.digest} has no recorded review in SMOKE-REVIEWS.json "
                       "(section 32 item 8 and section 35 items 2 and 7), so the supervisor starts nothing")
        if self.check_eol:
            # section 35 item 10: the hook line end attributes are checked for every game before anything starts
            eol = [x for g, gp in plan["games"].items() if not gp.get("waits") for x in D.hook_eol_problems(g)]
            if eol:
                bad.append("the hook line end attributes are not applied in this worktree (section 35 item 10): "
                           + "; ".join(eol[:5]))
        if bad:
            self.log("EXIT: " + "; ".join(bad), kind="exit")
            return 2
        self.log(f"supervisor start, round {self.rnd}, mode {self.mode}, max lanes {self.max_lanes}, pid {os.getpid()}",
                 kind="supervisor_start")
        last = None
        while True:
            self.poll_jobs()
            if self.s.get("digest_moved"):
                self.log("EXIT: the driver state moved while the supervisor ran (section 35 item 7)", kind="exit")
                return 4
            if self.s["tripped"]:
                self.log("EXIT: circuit breaker tripped", kind="exit")
                return 3
            r = self.reading(plan)
            a, n = decide(r, self.s, self.max_lanes)
            if a == "exit_requested":
                self.log("EXIT: SUPERVISOR-STOP present", r, kind="exit")
                return 0
            if a == "done":
                screen = [g for g in plan["games"] if D.NEEDS_SCREEN.get(g) and not self.allow_screen
                          and not plan["games"][g].get("waits")]
                self.log(f"EXIT: nothing left to start, held {self.s['held']}, waiting for a free screen {screen}"
                         + (f", failed under this driver state and rerun only by a person with --retry-reason "
                            f"{self.needs_reason}" if self.needs_reason else ""), r, kind="done")
                return 0
            if a == "pause":
                self.stop_file.write_text(f"written by the rounds supervisor at {D.now()}\n", encoding="utf-8")
                self.log("PAUSE: STOP file written, running games stop at their next cell boundary", r, kind="pause")
            elif a == "pause_at_body":
                self.body_stop.write_text(f"written by the rounds supervisor at {D.now()}" + chr(10), encoding="utf-8")
                self.log("PAUSE AT BODY: the first look fleet runs or the machine state is unknown, running games "
                         "stop where a body's cells end", r, kind="pause_at_body")
            elif a == "clear_stop":
                self.stop_file.unlink(missing_ok=True)
                self.body_stop.unlink(missing_ok=True)
                self.log("no game runs, STOP file removed", r, kind="stop_cleared")
            elif a == "start":
                fams = {GAMES[g].family for g in self.jobs}
                for g in pick(r["todo"], fams, n, self.allow_screen, set(self.s["held"]), list(self.jobs), plan):
                    if self.start_game(g):
                        self.log(f"RESUME: started {g}", r, kind="resume")
            if a != last and a not in ("pause", "pause_at_body", "clear_stop", "start"):
                self.log(f"state {a}", r)
            last = a
            D.write_json_atomic(self.state_path, {"at": D.now(), "action": a, "jobs": {g: j["pid"] for g, j in
                                                                                       self.jobs.items()},
                                                  "held": self.s["held"], "pid": os.getpid()})
            time.sleep(self.period)


def detach(rnd: int, max_lanes: int, allow_screen: bool, mode: str = "run", confirmation: str | None = None) -> int:
    root = D.out_dir(rnd)
    root.mkdir(parents=True, exist_ok=True)
    out = open(root / "supervisor.out", "a", encoding="utf-8")
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    cmd = [sys.executable, "-B", "-m", "ufa.coach.rounds.supervisor", "--round", str(rnd), "--max-lanes",
           str(max_lanes), "--mode", mode] + (["--allow-screen", "--screen-confirmation", str(confirmation)]
                                              if allow_screen else [])
    p = subprocess.Popen(cmd, cwd=str(D.REPO), env=dict(os.environ, PYTHONPATH=str(D.REPO)), stdout=out,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=FLAGS, startupinfo=si,
                         close_fds=True)
    time.sleep(3)
    print(json.dumps({"supervisor_pid": p.pid, "alive_after_3s": p.poll() is None}))
    return 0


class StandInJob:
    """A stand-in for one game job: after ``ticks`` polls it writes what the real job would leave behind for
    the supervisor (a smoke history line, or a finished record) and exits 0. Nothing is launched."""
    n = 0

    def __init__(self, cmd: list[str], rnd: int, mode: str, ticks: int = 2) -> None:
        StandInJob.n += 1
        self.pid = 900000 + StandInJob.n
        self.cmd, self.rnd, self.mode, self.ticks = cmd, rnd, mode, ticks
        self.game = cmd[cmd.index("--game") + 1] if "--game" in cmd else None

    def poll(self) -> Any:
        if self.game is None:
            return None                                     # a stand-in session holder never ends
        self.ticks -= 1
        if self.ticks > 0:
            return None
        if self.mode == "smoke":
            d = D.smoke_dir(self.rnd, self.game)
            d.mkdir(parents=True, exist_ok=True)
            dg = D.driver_digest()
            (d / "smoke-001.json").write_text(json.dumps({"passed": True, "stand_in": True, "attempt": 1,
                                                          "driver_digest": dg}), encoding="utf-8")
            with open(d / "smoke-history.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"attempt": 1, "record": "smoke-001.json", "passed": True, "stand_in": True,
                                    "driver_digest": dg}) + "\n")
        else:
            d = D.out_dir(self.rnd, self.game)
            d.mkdir(parents=True, exist_ok=True)
            (d / "episodes.json").write_text(json.dumps({"finished": True, "stand_in": True}), encoding="utf-8")
        return D.EXIT_OK

    def kill_tree(self) -> None:
        self.ticks = 0


def stand_in(rnd: int, out: Path, max_lanes: int, allow_screen: bool, mode: str,
             procs_fn: Any = None) -> int:
    """Run the real loop end to end with every game job and holder replaced by ``StandInJob``, memory read as
    plentiful, and the real process list unless ``procs_fn`` is given (review P2-AA: a test passes an empty list, so
    a round running on the machine does not decide the test), against the scratch output folder ``out``. Starts
    nothing."""
    out = Path(out)
    if out.resolve() == Path(D.OUT_ROOT).resolve():
        raise SystemExit("the stand-in needs its own output folder, never the round's")
    D.OUT_ROOT = out
    started: list[str] = []

    def spawn(cmd: list[str], **kw: Any) -> Any:
        j = StandInJob(cmd, rnd, mode)
        if j.game:
            started.append(j.game)
        return j
    sv = Supervisor(rnd, max_lanes, allow_screen, mode, spawn=spawn, memory_fn=lambda: (64 * GiB, 32 * GiB),
                    procs_fn=procs_fn, period=0.05, holder_wait=0.0)
    real_reviews = D.load_reviews
    sv.check_eol = False                   # the stand-in exercises the loop, not the worktree's attributes
    sv.screen_confirmation = "stand-in, no game is started"
    # the stand-in exercises the loop under whatever driver state the worktree holds, cleared for it alone
    D.load_reviews = lambda path=None: [{"driver_digest": D.driver_digest(), "review": "stand-in only"}]
    try:
        rc = sv.loop()
    finally:
        D.load_reviews = real_reviews
    plan = D.load_plan(rnd)
    expect = [g for g, gp in plan["games"].items() if not gp.get("waits")
              and (allow_screen or not D.NEEDS_SCREEN.get(g))]
    print(json.dumps({"exit": rc, "started": len(started), "distinct": len(set(started)), "expected": len(expect),
                      "missing": sorted(set(expect) - set(started)), "twice": sorted({g for g in started
                                                                                      if started.count(g) > 1})}))
    return 0 if rc == 0 and set(started) == set(expect) and len(started) == len(expect) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.coach.rounds.supervisor")
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--max-lanes", type=int, default=1)
    ap.add_argument("--allow-screen", action="store_true")
    ap.add_argument("--screen-confirmation", default=None, help="where the student's confirmation is recorded")
    ap.add_argument("--detach", action="store_true")
    ap.add_argument("--mode", choices=("run", "smoke"), default="run")
    ap.add_argument("--stand-in", metavar="SCRATCH_DIR", help="run the loop with stand-in jobs in this folder")
    a = ap.parse_args(argv)
    if not 1 <= a.max_lanes <= 3:
        raise SystemExit("lanes are 1 to 3 (section 9)")
    if a.stand_in:
        return stand_in(a.round, Path(a.stand_in), a.max_lanes, a.allow_screen, a.mode)
    if a.detach:
        if a.allow_screen and not (a.screen_confirmation or "").strip():
            raise SystemExit("--allow-screen needs --screen-confirmation (review P2-3)")
        return detach(a.round, a.max_lanes, a.allow_screen, a.mode, a.screen_confirmation)
    if a.allow_screen and not (a.screen_confirmation or "").strip():
        raise SystemExit("--allow-screen needs --screen-confirmation (review P2-3)")
    sv = Supervisor(a.round, a.max_lanes, a.allow_screen, a.mode)
    sv.screen_confirmation = a.screen_confirmation
    return sv.loop()


if __name__ == "__main__":
    sys.exit(main())
