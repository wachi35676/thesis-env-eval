"""The abstract adapter (ADAPTER-DESIGN.md section 2.4) and the helpers adapters share.

Standard library only; runs on Windows and inside WSL/Linux.

Helpers:
  * ``ProcessGroup``    start processes (native or through ``wsl.exe``), record
                        their PIDs, kill ONLY those PIDs on close, on exceptions
                        and at interpreter exit.
  * ``JsonLineChannel`` newline-delimited JSON over TCP, client or server side,
                        with timeouts on every call.
  * ``Xvfb``            a virtual X display inside WSL Ubuntu plus a PNG screenshot.
  * ``find_free_port``  a bindable port inside a given range.
  * ``RealTimeStepper`` pace a real-time game to the 133.3 ms grid and report drift.
"""
from __future__ import annotations

import abc
import json
import os
import shlex
import signal
import socket
import subprocess
import time
import uuid
import weakref
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Iterable, Mapping, Sequence

from .contract import ACTION_FIELDS, STEP_S, Action

IS_WINDOWS: bool = os.name == "nt"
DEFAULT_DISTRO: str = "Ubuntu"

TIERS: tuple[str, ...] = ("T1", "T2", "T3", "T4")
SPEED_MODES: tuple[str, ...] = ("lockstep", "timescale", "realtime")
DETERMINISM: tuple[str, ...] = ("expected", "none", "unknown")
OBS_SOURCES: tuple[str, ...] = ("authoritative", "derived", "pixel", "absent")


# =================================================================== adapter

class Adapter(abc.ABC):
    """Base class for every per-game adapter.

    Subclasses set the three class attributes and implement the five methods.
    ``screenshot`` is optional: override it to return True after writing a PNG.
    An adapter must hold NO module-level state: everything lives on the instance,
    so two adapters (different ports, displays) can run in one process.
    """

    name: str = "unnamed"     # slug, same as the folder name under ufa/adapters/
    tier: str = "T1"          # T1 hook, T2 console/logs, T3 network client, T4 pixels
    engine: str = "unknown"   # e.g. "godot4", "ioquake3", "cube2", "three.js"

    @abc.abstractmethod
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        """Start the game (headless or offscreen) and reach a playable state."""

    @abc.abstractmethod
    def reset(self, seed: int) -> dict[str, Any]:
        """Start a new episode and return the first canonical observation."""

    @abc.abstractmethod
    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Advance one control step (133.3 ms of game time); return (obs, obs['events'])."""

    @abc.abstractmethod
    def close(self) -> None:
        """Stop every process this adapter started. Must be idempotent and never raise."""

    @abc.abstractmethod
    def capabilities(self) -> dict[str, Any]:
        """Describe the adapter; build it with :func:`make_capabilities`."""

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Optional: write a PNG of the current view to ``path``; False if unsupported."""
        return False

    # context-manager sugar: `with MyAdapter() as a: ...` always closes
    def __enter__(self) -> "Adapter":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def make_capabilities(*, tier: str, engine: str,
                      actions: Mapping[str, bool] | Iterable[str],
                      obs: Mapping[str, str],
                      speed: str, determinism: str, headless: bool,
                      units: str = "m", units_per_m: float | None = 1.0,
                      fov_deg: bool = False, los: bool = False,
                      real_time_factor_max: float | None = None,
                      eye_height: float | None = None,
                      aspect: float | None = None,
                      turn_deg: Mapping[str, float] | None = None,
                      look: bool = False,
                      target_height: float | None = None,
                      ready_after_steps: int | None = None,
                      notes: str = "") -> dict[str, Any]:
    """Build the capabilities dict in the one shape the smoke harness and roll-up read.

    actions : supported action fields (iterable of names, or {name: bool}).
    obs     : {field: source}, source in OBS_SOURCES, e.g. {"self.pos": "authoritative"}.
    speed   : "lockstep" | "timescale" | "realtime".
    fov_deg, los : whether the adapter supplies them (gates the human-like layer).
    eye_height   : height of the camera above ``self.pos`` (0 if pos is the eye), same units.
    aspect       : render width / height, used for the horizontal field of view.
    turn_deg     : the game's REALISED yaw per step, {"slow": deg, "fast": deg}, when
                   it differs from the contract's 9.2 / 27.5 (the layer caps on it).
    look         : True when ``step`` honours ``Action.look``, the continuous
                   (dyaw_deg, dpitch_deg) per step, applied as an angular RATE spread
                   evenly over the step's engine ticks (never one snap, Stage 3H R10).
                   False (the default): the core never sends a look and converts the
                   aim macro's output to discrete turns instead.
    target_height: height above an actor's ``pos`` of the point the human-like layer
                   tests for visibility and the aim macro aims at (torso centre), same
                   units. None: the layer falls back to ``eye_height``.
    ready_after_steps: optional. The number of control steps after ``reset`` before the
                   shipped game lets the player act (a buy freeze, a level-start weapon
                   raise, a spawn transport). The smoke harness waits that many no-op
                   steps before its action probes. None (the default): the key is left
                   out and the harness falls back to ``extra.can_act`` or its generic
                   movement test (see ufa/smoke.py, "Probe readiness").

    ``actions["aim"]`` is always True: the aim field is resolved by the core macro
    (``ufa.aim``) and never reaches the adapter, so no adapter has to support it.
    """
    if isinstance(actions, Mapping):
        act = {k: bool(actions.get(k, False)) for k in ACTION_FIELDS}
    else:
        s = set(actions)
        act = {k: k in s for k in ACTION_FIELDS}
    act["aim"] = True               # resolved by ufa.aim, never sent to the adapter
    caps = {
        "tier": tier, "engine": engine,
        "actions": act,
        "obs": dict(obs),
        "speed": {"mode": speed, "real_time_factor_max": real_time_factor_max},
        "determinism": determinism,
        "headless": bool(headless),
        "units": units, "units_per_m": units_per_m,
        "look": bool(look),
        "humanlike": {"fov_deg": bool(fov_deg), "los": bool(los),
                      "supported": bool(fov_deg and los),
                      "eye_height": eye_height, "aspect": aspect,
                      "turn_deg": dict(turn_deg) if turn_deg else None,
                      "target_height": target_height},
        "notes": notes,
    }
    if ready_after_steps is not None:
        caps["ready_after_steps"] = ready_after_steps
    probs = validate_capabilities(caps)
    if probs:
        raise ValueError("bad capabilities: " + "; ".join(probs))
    return caps


def validate_capabilities(caps: Any) -> list[str]:
    """Return problems with a capabilities dict (empty list = valid)."""
    p: list[str] = []
    if not isinstance(caps, dict):
        return ["capabilities is not a dict"]
    if caps.get("tier") not in TIERS:
        p.append(f"tier must be one of {TIERS}")
    acts = caps.get("actions")
    if not isinstance(acts, dict) or set(acts) != set(ACTION_FIELDS):
        p.append("actions must map every action field to bool")
    if not isinstance(caps.get("obs"), dict):
        p.append("obs must be a dict field -> source")
    else:
        for k, v in caps["obs"].items():
            if v not in OBS_SOURCES:
                p.append(f"obs[{k!r}]={v!r} not in {OBS_SOURCES}")
    if not isinstance(caps.get("speed"), dict) or caps["speed"].get("mode") not in SPEED_MODES:
        p.append(f"speed.mode must be one of {SPEED_MODES}")
    if caps.get("determinism") not in DETERMINISM:
        p.append(f"determinism must be one of {DETERMINISM}")
    if caps.get("units") not in ("m", "game_units"):
        p.append("units must be 'm' or 'game_units'")
    hl = caps.get("humanlike")
    if not isinstance(hl, dict) or not {"fov_deg", "los"} <= set(hl):
        p.append("humanlike must carry fov_deg and los booleans")
    elif hl.get("target_height") is not None and not isinstance(hl["target_height"], (int, float)):
        p.append("humanlike.target_height must be a number or null")
    if "look" in caps and not isinstance(caps["look"], bool):
        p.append("look must be a bool")
    if "ready_after_steps" in caps:
        r = caps["ready_after_steps"]
        if not (isinstance(r, int) and not isinstance(r, bool) and r >= 0):
            p.append("ready_after_steps must be a non-negative int")
    return p


# =================================================================== WSL paths

def win_to_wsl_path(path: str | os.PathLike[str]) -> str:
    """``C:\\a\\b.png`` -> ``/mnt/c/a/b.png``. POSIX paths are returned unchanged."""
    s = str(path)
    if s.startswith("/"):
        return s
    pw = PureWindowsPath(os.path.abspath(s) if IS_WINDOWS else s)
    drive = pw.drive.rstrip(":").lower()
    if not drive:
        raise ValueError(f"not an absolute Windows path: {s}")
    return "/mnt/" + drive + "/" + "/".join(pw.parts[1:])


def wsl_argv(argv: Sequence[str], distro: str = DEFAULT_DISTRO) -> list[str]:
    """Wrap a Linux argv so it runs in WSL from Windows (unchanged when already on Linux)."""
    if IS_WINDOWS:
        return ["wsl.exe", "-d", distro, "--exec", *argv]   # --exec: no shell re-parsing
    return list(argv)


def run_wsl(script: str, *, distro: str = DEFAULT_DISTRO, timeout: float = 30.0,
            check: bool = False) -> subprocess.CompletedProcess[str]:
    """Run a short bash script in WSL (or locally on Linux) and capture its output."""
    return subprocess.run(wsl_argv(["bash", "-c", script], distro), capture_output=True,
                          text=True, timeout=timeout, check=check)


# =================================================================== processes

def _kill_win_tree(pid: int) -> None:
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)],
                       capture_output=True, timeout=15)
    except Exception:
        pass


def _kill_wsl_group(linux_pid: int, distro: str) -> None:
    script = (f"kill -TERM -- -{linux_pid} 2>/dev/null; kill -TERM {linux_pid} 2>/dev/null; "
              f"for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 {linux_pid} 2>/dev/null || exit 0; "
              f"sleep 0.2; done; kill -KILL -- -{linux_pid} 2>/dev/null; "
              f"kill -KILL {linux_pid} 2>/dev/null; true")
    # A timed-out wsl.exe on a busy machine must not leave the process alive and marked done.
    for timeout in (15, 30, 30):
        try:
            run_wsl(script, distro=distro, timeout=timeout)
            return
        except Exception:
            continue


def _kill_tracked(entries: list[dict[str, Any]], grace_s: float = 3.0) -> None:
    """Kill every tracked entry by its own PID. Module-level so ``weakref.finalize`` can call it."""
    for e in reversed(entries):
        if e.get("done"):
            continue
        pop: subprocess.Popen[Any] | None = e.get("popen")
        try:
            if e.get("linux_pid"):
                _kill_wsl_group(int(e["linux_pid"]), e.get("distro", DEFAULT_DISTRO))
            if pop is not None and pop.poll() is None and not IS_WINDOWS:
                # POSIX: polite SIGTERM to our own session first.
                try:
                    os.killpg(pop.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    pop.wait(timeout=grace_s)
                except subprocess.TimeoutExpired:
                    pass
            # Windows: taskkill /T while the root is still alive, so launcher
            # processes (e.g. Godot's console wrapper) take their children with them.
            if (pop is not None and pop.poll() is None) or (pop is None and e.get("pid")):
                pid = int(e["pid"])
                if IS_WINDOWS:
                    _kill_win_tree(pid)
                else:
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError):
                            pass
            if pop is not None:
                try:
                    pop.wait(timeout=5)
                except Exception:
                    pass
        except Exception:
            pass
        finally:
            fh = e.get("log")
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
            e["done"] = True


class ProcessGroup:
    """Own a set of subprocesses and kill exactly those on close.

    Every process started (or adopted) is recorded by PID. ``close()`` kills them
    in reverse start order: Windows trees with ``taskkill /T /F /PID <pid>``, WSL
    processes by their Linux process group (recorded through a pid file), POSIX
    processes by their own session. A ``weakref.finalize`` hook runs the same
    cleanup at interpreter exit or garbage collection, so a crashed adapter
    still leaves nothing behind. Nothing is ever killed by name.
    """

    def __init__(self, label: str = "ufa", distro: str = DEFAULT_DISTRO) -> None:
        self.label = label
        self.distro = distro
        self._entries: list[dict[str, Any]] = []
        self._finalizer = weakref.finalize(self, _kill_tracked, self._entries)

    # -- start
    def start(self, argv: Sequence[str], *, cwd: str | os.PathLike[str] | None = None,
              env: Mapping[str, str] | None = None, wsl: bool = False,
              log_path: str | os.PathLike[str] | None = None,
              pid_timeout: float = 15.0) -> subprocess.Popen[bytes]:
        """Start ``argv`` and record it.

        Native: ``env`` is merged over ``os.environ``; ``cwd`` is a host path.
        ``wsl=True``: argv is a Linux command run under ``setsid`` in WSL (or
        directly when already on Linux); ``env`` is passed through ``env K=V``
        and ``cwd`` is a Linux path. Output goes to ``log_path`` (else discarded).
        """
        fh = open(log_path, "ab") if log_path else None
        out = fh if fh is not None else subprocess.DEVNULL
        entry: dict[str, Any] = {"argv": list(argv), "log": fh, "distro": self.distro}
        if wsl and IS_WINDOWS:
            pidfile = f"/tmp/ufa-pid-{uuid.uuid4().hex}"
            envs = " ".join(f"{k}={shlex.quote(str(v))}" for k, v in (env or {}).items())
            cd = f"cd {shlex.quote(str(cwd))} && " if cwd else ""
            inner = f'echo $$ > {pidfile}; {cd}exec env {envs} "$@"'
            full = wsl_argv(["setsid", "-w", "bash", "-c", inner, "ufa", *argv], self.distro)
            pop = subprocess.Popen(full, stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=subprocess.STDOUT)
            entry.update(popen=pop, pid=pop.pid)
            self._entries.append(entry)
            entry["linux_pid"] = self._read_linux_pid(pidfile, pop, pid_timeout)
            return pop
        full_env = dict(os.environ)
        full_env.update({k: str(v) for k, v in (env or {}).items()})
        kw: dict[str, Any] = {}
        if IS_WINDOWS:
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        else:
            kw["start_new_session"] = True
        pop = subprocess.Popen(list(argv), cwd=str(cwd) if cwd else None, env=full_env,
                               stdin=subprocess.DEVNULL, stdout=out,
                               stderr=subprocess.STDOUT, **kw)
        entry.update(popen=pop, pid=pop.pid)
        self._entries.append(entry)
        return pop

    def _read_linux_pid(self, pidfile: str, pop: subprocess.Popen[Any], timeout: float) -> int | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                r = run_wsl(f"cat {pidfile} 2>/dev/null", distro=self.distro, timeout=10)
            except subprocess.TimeoutExpired:   # a busy machine, not a failed launch: retry
                continue
            if r.stdout.strip().isdigit():
                # Removed separately: a timeout after the removal would lose the pid for good.
                try:
                    run_wsl(f"rm -f {pidfile}", distro=self.distro, timeout=10)
                except subprocess.TimeoutExpired:
                    pass
                return int(r.stdout.strip())
            if pop.poll() is not None:
                return None
            time.sleep(0.1)
        return None

    def adopt(self, popen: subprocess.Popen[Any] | None = None, *, pid: int | None = None,
              linux_pid: int | None = None) -> None:
        """Track a process somebody else started (e.g. a frozen bridge's Popen)."""
        self._entries.append({"popen": popen, "pid": pid if pid is not None else
                              (popen.pid if popen else None), "linux_pid": linux_pid,
                              "distro": self.distro, "log": None, "argv": ["<adopted>"]})

    # -- inspect
    def pids(self) -> list[int]:
        """Host PIDs recorded so far (Windows PIDs, or POSIX PIDs on Linux)."""
        return [int(e["pid"]) for e in self._entries if e.get("pid")]

    def alive(self) -> list[int]:
        """Host PIDs whose process is still running (only for processes we hold a Popen of)."""
        return [int(e["pid"]) for e in self._entries
                if e.get("popen") is not None and e["popen"].poll() is None]

    # -- stop
    def close(self) -> None:
        """Kill every recorded process. Idempotent, never raises."""
        _kill_tracked(self._entries)

    def __enter__(self) -> "ProcessGroup":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


# =================================================================== ports

def find_free_port(lo: int, hi: int, *, host: str = "127.0.0.1", kind: str = "tcp") -> int:
    """First port in ``[lo, hi)`` that binds right now (kind: 'tcp', 'udp' or 'both').

    Each game gets its own port block; pass that block so concurrent adapters never race.
    """
    for port in range(lo, hi):
        ok = True
        for k in (("tcp", "udp") if kind == "both" else (kind,)):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM if k == "tcp" else socket.SOCK_DGRAM)
            try:
                s.bind((host, port))
            except OSError:
                ok = False
            finally:
                s.close()
            if not ok:
                break
        if ok:
            return port
    raise RuntimeError(f"no free {kind} port in [{lo}, {hi})")


# =================================================================== JSON lines

class JsonLineChannel:
    """Newline-delimited JSON over one TCP connection. Every call has a timeout."""

    def __init__(self, sock: socket.socket, io_timeout: float = 30.0) -> None:
        self.sock = sock
        self.io_timeout = io_timeout
        self._buf = b""
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    @classmethod
    def connect(cls, host: str, port: int, *, timeout: float = 30.0,
                io_timeout: float = 30.0,
                alive: Callable[[], bool] | None = None) -> "JsonLineChannel":
        """Retry connecting until ``timeout``; stop early if ``alive()`` turns False."""
        deadline = time.monotonic() + timeout
        last: Exception | None = None
        while time.monotonic() < deadline:
            if alive is not None and not alive():
                raise ConnectionError(f"peer process died before {host}:{port} accepted")
            try:
                s = socket.create_connection((host, port), timeout=min(2.0, timeout))
                return cls(s, io_timeout)
            except OSError as e:
                last = e
                time.sleep(0.05)
        raise TimeoutError(f"no listener on {host}:{port} after {timeout:.0f}s ({last})")

    @classmethod
    def serve(cls, port: int, *, host: str = "127.0.0.1", accept_timeout: float = 30.0,
              io_timeout: float = 30.0) -> "JsonLineChannel":
        """Listen on ``host:port`` and accept exactly one peer (e.g. a game-side hook)."""
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((host, port))
            srv.listen(1)
            srv.settimeout(accept_timeout)
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                raise TimeoutError(f"no peer connected to {host}:{port} in {accept_timeout:.0f}s") from None
            return cls(conn, io_timeout)
        finally:
            srv.close()

    def send(self, obj: Any) -> None:
        self.sock.settimeout(self.io_timeout)
        self.sock.sendall((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))

    def recv(self, timeout: float | None = None) -> Any:
        """Read one JSON line. Raises TimeoutError or ConnectionError, never blocks forever."""
        deadline = time.monotonic() + (self.io_timeout if timeout is None else timeout)
        while b"\n" not in self._buf:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("timed out waiting for a JSON line")
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(1 << 16)
            except socket.timeout:
                raise TimeoutError("timed out waiting for a JSON line") from None
            if not chunk:
                raise ConnectionError("peer closed the connection")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return json.loads(line.decode("utf-8"))

    def request(self, obj: Any, timeout: float | None = None) -> Any:
        """send + recv."""
        self.send(obj)
        return self.recv(timeout)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


# =================================================================== Xvfb

class Xvfb:
    """A virtual X display ``:N`` inside WSL Ubuntu (or local Linux), owned by a ProcessGroup.

    Use one display number per game (see the port/display block in ufa/README.md).
    Start Linux game processes with ``group.start(argv, wsl=True, env=xvfb.env())``.
    """

    def __init__(self, display: int, group: ProcessGroup, *, width: int = 1280,
                 height: int = 720, depth: int = 24) -> None:
        self.number = int(display)
        self.group = group
        self.width, self.height, self.depth = width, height, depth
        self.distro = group.distro

    @property
    def display(self) -> str:
        return f":{self.number}"

    def env(self) -> dict[str, str]:
        return {"DISPLAY": self.display}

    def start(self, timeout: float = 15.0) -> None:
        """Start Xvfb and wait until it answers ``xdpyinfo``. Refuses a display already in use."""
        r = run_wsl(f"test -e /tmp/.X{self.number}-lock && echo busy || echo free",
                    distro=self.distro, timeout=20)
        if "busy" in r.stdout:
            raise RuntimeError(f"X display {self.display} already in use (lock file exists); "
                               "pick another display number, never kill someone else's")
        self.group.start(["Xvfb", self.display, "-screen", "0",
                          f"{self.width}x{self.height}x{self.depth}", "-nolisten", "tcp"],
                         wsl=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                r = run_wsl(f"xdpyinfo -display {self.display} >/dev/null 2>&1 && echo up",
                            distro=self.distro, timeout=10)
            except subprocess.TimeoutExpired:   # a busy machine, not a failed launch: retry
                continue
            if "up" in r.stdout:
                return
            time.sleep(0.2)
        raise TimeoutError(f"Xvfb {self.display} did not come up in {timeout:.0f}s")

    def screenshot(self, png_path: str | os.PathLike[str], timeout: float = 30.0) -> bool:
        """Write the whole virtual screen to ``png_path`` (a Windows or POSIX path)."""
        out = win_to_wsl_path(Path(png_path).resolve()) if IS_WINDOWS else str(Path(png_path).resolve())
        q = shlex.quote(out)
        script = (f"import -display {self.display} -window root png:{q} 2>/dev/null || "
                  f"(xwd -root -silent -display {self.display} | convert xwd:- png:{q})")
        try:
            run_wsl(script, distro=self.distro, timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        return Path(png_path).exists() and Path(png_path).stat().st_size > 0


# =================================================================== real time

class RealTimeStepper:
    """Pace a game that cannot lockstep onto the 133.3 ms control grid.

    Call ``start()`` once, then ``wait()`` after sending each action: it sleeps
    until the next grid point. ``stats()`` reports how late the loop ran.
    """

    def __init__(self, step_s: float = STEP_S, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.step_s = step_s
        self._clock, self._sleep = clock, sleep
        self._next: float | None = None
        self.steps = 0
        self.overruns = 0
        self._drift_sum = 0.0
        self.max_drift_s = 0.0

    def start(self) -> None:
        self._next = self._clock() + self.step_s
        self.steps = self.overruns = 0
        self._drift_sum = self.max_drift_s = 0.0

    def wait(self) -> float:
        """Sleep to the next grid point; return the lateness (s) at which we arrived."""
        if self._next is None:
            self.start()
        assert self._next is not None
        now = self._clock()
        late = now - self._next
        if late < 0:
            self._sleep(-late)
            late = 0.0
        if late > self.step_s:          # missed a whole slot: re-anchor, count it
            self.overruns += 1
            self._next = self._clock()
        self._next += self.step_s
        self.steps += 1
        self._drift_sum += late
        self.max_drift_s = max(self.max_drift_s, late)
        return late

    def stats(self) -> dict[str, float]:
        n = max(1, self.steps)
        return {"steps": self.steps, "mean_drift_ms": 1000 * self._drift_sum / n,
                "max_drift_ms": 1000 * self.max_drift_s, "overruns": self.overruns}
