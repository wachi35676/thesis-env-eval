"""Machine reading and the yield decision of R-1: a third, lower priority party beside the two
supervisors already on this machine. Reads only; starts nothing.

How the two others detect each other (read from their source, 2026-11-15):

* ``bridges/openfire/humanlike/mixtest/auto_supervisor.py`` (MIX-1 first look) starts its fleet
  when no fleet of its own runs, the VPN is off and memory holds (13 GiB commit, 8 GiB physical,
  three checks), and pauses it below 10 and 5 GiB. Its FLEET (``mix_fleet.py machine``) refuses to
  run when ANY foreign game process exists (``GAME_NAMES``, not in its own tree) or a python game
  driver runs; the supervisor counts that stop as a machine stop and retries later.
* ``ufa/coach/rounds/supervisor.py`` gives the first look study priority while its
  ``STAGE1-COMPLETE.flag`` is absent and its supervisor is alive (it starts a game only after the
  fleet has been idle ``YIELD_S`` = 600 s), waits while any live slot lock in ``D:/fps-slr/locks``
  is held by a command that is not ``ufa.coach.rounds``, and runs its games under
  ``slot_run.py``.

So R-1 behaves as follows (all in ``decide``, a pure function the tests drive):

1. Every R-1 game job runs under ``D:/fps-slr/adapters/tools/slot_run.py``. Its lock names
   ``ufa.reflex.r1``, so the rounds supervisor sees a foreign job and starts nothing meanwhile.
2. R-1 starts nothing while a mix fleet, a rounds game, any other game process or any other slot
   holder is running, or while the process list cannot be read (fails closed).
3. While the first look study has priority, R-1 starts a SHORT unit (a set of evaluation
   episodes, minutes) only after its fleet has been idle ``YIELD_S`` and R-1's own last unit ended
   ``YIELD_S`` ago, the rounds supervisor's own rule. It never starts a LONG unit (a training
   run, about an hour) while either supervisor is alive.
4. While the rounds supervisor is alive, R-1 starts a short unit only after no rounds game has run
   for ``ROUNDS_YIELD_S`` (900 s, longer than that supervisor's three check start), so it never
   takes a slot the rounds were about to take.
5. While either supervisor is alive, R-1 waits ``OWN_GAP_S`` (600 s) after each of its own units
   before the next, so the others get their three quiet checks. With neither alive it does not wait.
6. A running R-1 unit is asked to stop (its STOP file) when memory falls under 10 GiB commit or
   5 GiB physical, D: under 20 GiB, or a fleet, a rounds game or another game job appears; a long
   unit also when either supervisor appears. It stops at the next episode or rollout boundary.
7. Start bars: 13 GiB commit and 8 GiB physical on three consecutive checks, the others' bars.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

GiB = 1024 ** 3
START_COMMIT, START_PHYS = 13 * GiB, 8 * GiB
PAUSE_COMMIT, PAUSE_PHYS = 10 * GiB, 5 * GiB
DISK_MIN = 20 * GiB                              # slot_run.py's D: bar
START_STREAK = 3
PERIOD_S = 60
YIELD_S = 600                                    # ufa/coach/rounds/supervisor.py YIELD_S
ROUNDS_YIELD_S = 900
OWN_GAP_S = 600
NOWIN = 0x08000000
LOCKS = Path("D:/fps-slr/locks")
SLOT_RUN = Path("D:/fps-slr/adapters/tools/slot_run.py")
REPO = Path(__file__).resolve().parents[2]
MIX_FLAG = REPO / "bridges" / "openfire" / "humanlike" / "mixtest" / "runs" / "stage1" / "STAGE1-COMPLETE.flag"
#: mix_fleet.py GAME_NAMES (2026-11-14), copied: a process whose image name holds one is a game
GAME_NAMES = ("godot", "hlds", "unity", "openarena", "ioq3", "quake", "xonotic", "redeclipse", "sauer",
              "tesseract", "cs2", "hl.exe", "cstrike", "linux_64_client")
#: mix_fleet.py DRIVER_MARKERS and UFA_DRIVERS (amendment A2), copied: python game drivers
DRIVER_MARKERS = ("ahl2_", "brhl_", "hl_run", "hl_eval", "hl_fleet", "nzp_", "eval_cell", "train_unit", "fleet",
                  "pass5_", "pass6_", "pass7_", "fuse45", "slot_run", "ufa.bugs", "sequence_h8", "sequence_h9",
                  "ufa.coach.rounds.driver", "acceptance")
OWN_MARK = "ufa.reflex.r1"


def ps_json(script: str, timeout: int = 90) -> Any:
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                         text=True, timeout=timeout, creationflags=NOWIN)
    if out.returncode != 0:
        raise RuntimeError(f"powershell rc {out.returncode}: {(out.stderr or '')[:300]}")
    t = out.stdout.strip()
    return json.loads(t) if t else None


def memory() -> tuple[int | None, int | None]:
    try:
        o = ps_json("Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory,FreeVirtualMemory | "
                    "ConvertTo-Json -Compress")
        return int(o["FreeVirtualMemory"]) * 1024, int(o["FreePhysicalMemory"]) * 1024
    except Exception:                                                     # noqa: BLE001
        return None, None


def processes() -> list[dict[str, Any]] | None:
    try:
        rows = ps_json("Get-CimInstance Win32_Process | Select-Object Name,ProcessId,ParentProcessId,CommandLine,"
                       "@{n='Created';e={$_.CreationDate.ToString('o')}} | ConvertTo-Json -Compress") or []
    except Exception:                                                     # noqa: BLE001
        return None
    return [rows] if isinstance(rows, dict) else rows


def pid_alive(pid: int) -> bool:
    import ctypes
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
    if not h:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return code.value == 259


def classify(procs: list[dict[str, Any]], own_pids: set[int], locks: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure: what runs on the machine, from a process list and the slot locks."""
    by_pid = {int(p.get("ProcessId") or 0): p for p in procs}

    def ours(pid: int) -> bool:
        seen = 0
        while pid and seen < 12:
            p = by_pid.get(pid)
            if pid in own_pids or (p and OWN_MARK in str(p.get("CommandLine") or "")):
                return True
            if not p:
                return False
            pid = int(p.get("ParentProcessId") or 0)
            seen += 1
        return False

    r = {"mix_fleet": [], "mix_supervisor": False, "rounds_supervisor": False, "rounds_game": [],
         "foreign_games": [], "foreign_drivers": [], "foreign_slots": [], "own": []}
    for p in procs:
        name = str(p.get("Name") or "").lower()
        cmd = str(p.get("CommandLine") or "")
        lc = cmd.lower()
        pid = int(p.get("ProcessId") or 0)
        mine = ours(pid)
        if mine and OWN_MARK in cmd and " worker" in cmd:
            r["own"].append(pid)
        if name.startswith("python"):
            if "mix_fleet.py" in cmd and " run" in cmd and "--smoke-arm" not in cmd:
                r["mix_fleet"].append(pid)
            if "auto_supervisor.py" in cmd and "mixtest" in cmd:
                r["mix_supervisor"] = True
            if "ufa.coach.rounds.supervisor" in cmd:
                r["rounds_supervisor"] = True
            if "ufa.coach.rounds.driver" in cmd and (" run" in cmd or " smoke" in cmd):
                r["rounds_game"].append(pid)
            elif not mine and "mix_" not in lc and any(m in lc for m in DRIVER_MARKERS):
                r["foreign_drivers"].append(pid)
        if any(g in name for g in GAME_NAMES) and not mine:
            r["foreign_games"].append({"pid": pid, "name": p.get("Name")})
    for lk in locks:
        if OWN_MARK not in str(lk.get("cmd")) and lk.get("alive"):
            r["foreign_slots"].append(lk)
    return r


def slot_locks() -> list[dict[str, Any]]:
    out = []
    if not LOCKS.exists():
        return out
    for p in LOCKS.glob("slot*.lock"):
        try:
            d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            pid = int(d.get("pid"))
        except (OSError, ValueError, TypeError):
            continue
        out.append({"lock": p.name, "pid": pid, "cmd": str(d.get("cmd"))[:160], "alive": pid_alive(pid)})
    return out


def reading(own_pids: set[int]) -> dict[str, Any]:
    commit, phys = memory()
    procs = processes()
    try:
        dfree = shutil.disk_usage("D:\\").free
    except OSError:
        dfree = None
    r: dict[str, Any] = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "commit": commit, "phys": phys, "d_free": dfree,
                         "procs_ok": procs is not None, "mix_flag": MIX_FLAG.exists()}
    if procs is not None:
        r.update(classify(procs, own_pids, slot_locks()))
    return r


# ---------------------------------------------------------------- the pure decision
def decide(r: dict[str, Any], s: dict[str, Any]) -> str:
    """One action from one reading and the loop state. ``r`` keys: commit, phys, d_free, procs_ok,
    mix_flag, mix_fleet, mix_supervisor, rounds_supervisor, rounds_game, foreign_games,
    foreign_drivers, foreign_slots, own_running, stop_file, sup_stop, todo, next_long,
    fleet_idle_s, rounds_idle_s, since_own_end_s. ``s`` holds the streak. Returns exit_requested,
    done, pause, hold, clear_stop, start or wait."""
    if r.get("sup_stop"):
        return "exit_requested"
    if not r.get("todo") and not r.get("own_running"):
        return "done"
    low = (r.get("commit") is None or r.get("phys") is None or r["commit"] < PAUSE_COMMIT or r["phys"] < PAUSE_PHYS
           or r.get("d_free") is None or r["d_free"] < DISK_MIN)
    others = bool(r.get("mix_fleet") or r.get("rounds_game") or r.get("foreign_games") or r.get("foreign_drivers")
                  or r.get("foreign_slots"))
    unknown = not r.get("procs_ok")
    mix_priority = (not r.get("mix_flag")) and bool(r.get("mix_supervisor"))
    sup_alive = mix_priority or bool(r.get("rounds_supervisor"))
    if r.get("own_running"):
        s["streak"] = 0
        if low or others or unknown or (r.get("own_long") and sup_alive):
            return "hold" if r.get("stop_file") else "pause"
        return "hold"
    if r.get("stop_file"):
        s["streak"] = 0
        return "clear_stop"
    if unknown or others:
        s["streak"] = 0
        return "wait"
    if r.get("next_long") and sup_alive:
        s["streak"] = 0
        return "wait"
    if mix_priority and (r.get("fleet_idle_s", 0) < YIELD_S or r.get("since_own_end_s", 1e9) < YIELD_S):
        s["streak"] = 0
        return "wait"
    if r.get("rounds_supervisor") and r.get("rounds_idle_s", 0) < ROUNDS_YIELD_S:
        s["streak"] = 0
        return "wait"
    if sup_alive and r.get("since_own_end_s", 1e9) < OWN_GAP_S:
        s["streak"] = 0
        return "wait"
    ok = not low and r["commit"] >= START_COMMIT and r["phys"] >= START_PHYS
    s["streak"] = s.get("streak", 0) + 1 if ok else 0
    if s["streak"] >= START_STREAK:
        s["streak"] = 0
        return "start"
    return "wait"


def worker_guard(stop_file: Path) -> str | None:
    """What a running worker checks at every episode or rollout boundary: its STOP file and the
    memory and disk bars. Returns a reason to stop, or None."""
    if stop_file.exists():
        return "STOP file"
    commit, phys = memory()
    if commit is None or phys is None:
        return "memory unreadable"
    if commit < PAUSE_COMMIT or phys < PAUSE_PHYS:
        return f"memory below the bars (commit {commit / GiB:.2f} GiB, physical {phys / GiB:.2f} GiB)"
    try:
        if shutil.disk_usage("D:\\").free < DISK_MIN:
            return "D: below 20 GiB free"
    except OSError:
        return "D: unreadable"
    return None


def wsl_holder_running(procs: list[dict[str, Any]] | None) -> bool:
    for p in procs or []:
        if str(p.get("Name") or "").lower() == "wsl.exe" and "tail -f /dev/null" in str(p.get("CommandLine") or ""):
            return True
    return False


def own_env() -> dict[str, str]:
    env = dict(os.environ, PYTHONPATH=str(REPO))
    env.pop("UFA_ADAPTER_FIXES", None)
    return env
