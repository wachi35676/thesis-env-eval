"""Episode runner for the bug tools: launch an adapter on one build with a given armed
list, drive a policy, and return each episode as a ``Stream``.

* Builds: "hook_only", "patched", "sabotage" (``ArmedSet.config``). The armed list
  reaches the game through the single guard (the adapter's ``bugs_key`` config entry).
* Seeding follows Stage 3 (F3 seeding): seed group g is one launch with launch seed g,
  and its episodes e = 0..E-1 use episode seed g * 10 + e.
* The human-like layer is on unless the spec's ``launch.humanlike`` is False, because
  the expansion contract runs every body under it (PROTOCOL A8).
* Memory guard (pilot brief rule 6): before every launch the runner requires available
  physical memory >= 4 GB and available commit >= 10 GB, and refuses otherwise. A spec
  may add ``launch.preflight`` ("module:function", called with no arguments, raising to
  refuse), for example the adapter's own memguard.
* Results are cached per cell in a JSON-lines file, so a killed job resumes where it
  stopped (``Cache``).

Standard library only.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..aim import ActionResolver
from ..base import Adapter
from ..contract import Action, declared_extra_keys, validate_obs
from ..replay import step_hash
from ..smoke import obs_signature
from .policies import PolicyFactory, load_factory
from .spec import ArmedSet, resolve_callable
from .stream import Stream, safe_filename, save_stream

MIN_AVAIL_GB = 4.0
MIN_COMMIT_GB = 10.0


# ================================================================== memory guard

def memory_state() -> dict[str, float | None]:
    """Available physical memory and available commit, in GB."""
    if sys.platform == "win32":
        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):  # type: ignore[attr-defined]
            return {"avail_gb": m.ullAvailPhys / 2**30, "commit_avail_gb": m.ullAvailPageFile / 2**30}
        return {"avail_gb": None, "commit_avail_gb": None}
    info: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            info[k] = int(v.split()[0]) * 1024
    except OSError:
        return {"avail_gb": None, "commit_avail_gb": None}
    commit = info.get("CommitLimit", 0) - info.get("Committed_AS", 0)
    return {"avail_gb": info.get("MemAvailable", 0) / 2**30, "commit_avail_gb": commit / 2**30}


def memory_ok(min_avail_gb: float = MIN_AVAIL_GB, min_commit_gb: float = MIN_COMMIT_GB) -> tuple[bool, dict]:
    st = memory_state()
    ok = (st["avail_gb"] is not None and st["avail_gb"] >= min_avail_gb
          and st["commit_avail_gb"] is not None and st["commit_avail_gb"] >= min_commit_gb)
    return ok, st


class MemoryRefused(RuntimeError):
    pass


# ================================================================== hashing

def _r(v: Any, nd: int = 4) -> Any:
    if isinstance(v, float):
        return round(v, nd) if math.isfinite(v) else str(v)
    if isinstance(v, (list, tuple)):
        return [_r(x, nd) for x in v]
    if isinstance(v, dict):
        return {str(k): _r(x, nd) for k, x in sorted(v.items(), key=lambda kv: str(kv[0]))}
    return v


def sig_hash(obs: Mapping[str, Any], tick0: int) -> str:
    """The ``ufa.replay`` per-step hash (``obs_signature``, tick rebased)."""
    sig = obs_signature(dict(obs))
    sig["tick"] = (sig["tick"] or 0) - tick0
    return step_hash(sig)


def event_hash(obs: Mapping[str, Any]) -> str:
    """A stricter per-step hash: every event's type, source, target and amount, plus the
    four contract 1.3 extra keys when present (floats rounded to 4 places). Event
    ``detail`` is left out, since some adapters put diagnostics there."""
    evs = sorted((str(e.get("type")), str(e.get("source")), str(e.get("target")), _r(e.get("amount")))
                 for e in obs.get("events") or [] if isinstance(e, dict))
    ex = obs.get("extra") or {}
    keys = {k: _r(ex.get(k)) for k in ("items", "score", "reload_active", "phase") if k in ex}
    return hashlib.sha256(json.dumps([evs, keys], sort_keys=True, default=str).encode()).hexdigest()[:16]


# ================================================================== runner

class Runner:
    """Launch, run and close adapters for one armed set."""

    def __init__(self, aset: ArmedSet, *, adapter_factory: Callable[[], Adapter] | None = None,
                 humanlike: bool | None = None, check_memory: bool = True, steps: int | None = None,
                 log: Callable[[str], None] | None = None) -> None:
        self.aset = aset
        L = aset.launch
        self.humanlike = bool(L.get("humanlike", True)) if humanlike is None else bool(humanlike)
        self.steps = int(steps if steps is not None else L.get("steps", 2000))
        self.check_memory = check_memory
        self.log = log or (lambda m: None)
        if adapter_factory is None:
            from ..registry import load_adapter_class
            spec = aset.data.get("adapter")
            if not spec:
                raise ValueError("spec has no 'adapter' and no adapter_factory was given")
            cls = load_adapter_class(str(spec))
            adapter_factory = cls
        self.adapter_factory = adapter_factory

    # ----------------------------------------------------------- launch
    def launch(self, build: str, armed: Iterable[str], launch_seed: int,
               extra_config: Mapping[str, Any] | None = None) -> tuple[Adapter, ActionResolver, dict]:
        if self.check_memory:
            ok, st = memory_ok()
            if not ok:
                raise MemoryRefused(f"memory guard refused the launch: {st} (need avail >= {MIN_AVAIL_GB} GB, "
                                    f"commit >= {MIN_COMMIT_GB} GB)")
        pre = self.aset.launch.get("preflight")
        if pre:
            resolve_callable(str(pre))()
        cfg = self.aset.config(build, list(armed), extra=extra_config)
        ad: Adapter = self.adapter_factory()
        if self.humanlike:
            from ..humanlike import HumanLikeLayer
            ad = HumanLikeLayer(ad)
        try:
            ad.launch(int(launch_seed), cfg)
            caps = ad.capabilities()
        except BaseException:
            try:
                ad.close()
            finally:
                raise
        return ad, ActionResolver(ad).configure(caps), caps

    # ----------------------------------------------------------- one episode
    def episode(self, ad: Adapter, res: ActionResolver, caps: Mapping[str, Any], policy: Any, seed: int,
                steps: int | None = None, *, hook: Callable[..., Any] | None = None,
                meta: Mapping[str, Any] | None = None) -> Stream:
        """Run one seeded episode. ``hook(adapter, obs, step)`` (a callable sabotage
        route) is called before the policy acts on each step, including step 0."""
        steps = self.steps if steps is None else int(steps)
        keys = declared_extra_keys(caps)
        policy.reset(int(seed))
        res.reset(int(seed))
        obs = ad.reset(int(seed))
        tick0 = obs.get("tick") or 0
        recs = [{"i": 0, "obs": obs, "action": None}]
        hs, es = [sig_hash(obs, tick0)], [event_hash(obs)]
        problems: dict[str, int] = {}

        def check(o: Mapping[str, Any]) -> None:
            for p in validate_obs(o, keys):
                problems[p] = problems.get(p, 0) + 1
        check(obs)
        t0 = time.monotonic()
        for i in range(1, steps + 1):
            if hook is not None:
                hook(ad, obs, i)
            a = policy(obs)
            if not isinstance(a, Action):
                raise TypeError(f"policy returned {type(a).__name__}, not Action")
            delivered = res(a, obs)
            obs, _ = ad.step(delivered)
            applied = getattr(ad, "last_applied", None) if res.passthrough else delivered
            recs.append({"i": i, "obs": obs, "action": (applied or delivered).to_dict()})
            hs.append(sig_hash(obs, tick0))
            es.append(event_hash(obs))
            check(obs)
            if (obs.get("episode") or {}).get("done"):
                break
        m = dict(meta or {})
        m.update(seed=int(seed), steps_run=len(recs) - 1, wall_s=round(time.monotonic() - t0, 3),
                 sig_hashes=hs, event_hashes=es, obs_problems=problems, extra_keys=list(keys))
        return Stream(recs, meta=m)

    # ----------------------------------------------------------- a cell
    def run_group(self, build: str, armed: Iterable[str], factory: PolicyFactory | str, group: int,
                  episodes: int = 1, *, steps: int | None = None, label: str = "",
                  on_episode: Callable[[Stream], None] | None = None, hook: Callable[..., Any] | None = None,
                  extra_config: Mapping[str, Any] | None = None) -> list[Stream]:
        """One launch (launch seed = group), ``episodes`` episodes with seeds
        group * 10 + e. Returns the streams (also passed to ``on_episode``)."""
        fac = load_factory(factory) if isinstance(factory, str) else factory
        armed = list(armed)
        ad, res, caps = self.launch(build, armed, group, extra_config)
        out = []
        try:
            pol = fac(caps)
            for e in range(int(episodes)):
                seed = int(group) * 10 + e
                self.log(f"[{label}] build={build} armed={armed} group={group} ep={e} seed={seed}")
                s = self.episode(ad, res, caps, pol, seed, steps, hook=hook,
                                 meta={"label": label, "build": build, "armed": armed, "group": int(group),
                                       "episode": e, "policy": getattr(pol, "name", type(pol).__name__)})
                if on_episode:
                    on_episode(s)
                out.append(s)
        finally:
            ad.close()
        return out


# ================================================================== resumable cache

class Cache:
    """Append-only JSON-lines cache of per-cell results keyed by a tuple, so a killed
    job resumes without redoing finished cells (two writers may append; a torn last
    line is ignored)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.rows: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                self.rows[r["key"]] = r

    @staticmethod
    def key(*parts: Any) -> str:
        return "|".join(str(p) for p in parts)

    def has(self, key: str) -> bool:
        return key in self.rows

    def get(self, key: str) -> dict[str, Any] | None:
        return self.rows.get(key)

    def put(self, key: str, row: Mapping[str, Any]) -> None:
        r = dict(row)
        r["key"] = key
        self.rows[key] = r
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(r, default=str) + "\n")


def maybe_save(stream: Stream, out_dir: str | Path | None, name: str) -> str | None:
    if not out_dir:
        return None
    return str(save_stream(Path(out_dir) / (safe_filename(name) + ".jsonl.gz"), stream))


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip() not in ("", "0", "false", "False")
