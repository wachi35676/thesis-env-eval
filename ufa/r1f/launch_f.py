"""R-1f launches: a game under contract 1.4 with the human-like layer 1.1 and the aim helper the body needs,
behind ``UfaEnv14``, with its own server log per launch and the clean build checks of design section 8.

* ``E14Env`` gives R-1d's layer-like interface (``reset(seed) -> obs``, ``step(action) -> (obs, events)``,
  ``capabilities()``, ``last_applied``, ``macro``) over a ``UfaEnv14``. ``obs`` is the STRIPPED observation
  (what the policy and the coach see, with ``perceived``). The full 1.4 observation is ``full``.
* ``check_launch_config`` allows exactly ONE key beyond the plan's settings, ``log_path``, and refuses every
  bug or oracle key.
* ``check_build`` hashes the served build (binary or served tree) and refuses it unless it is the clean one,
  and every hash of the refusal list.
* ``make_env`` launches with the launch seed as the first (warm up) reset, the public path of ``UfaEnv``.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from . import plan_f as P

REPO = Path(__file__).resolve().parents[2]


class LaunchRefused(RuntimeError):
    pass


def next_log_path(unit_dir: str | Path) -> tuple[int, Path]:
    d = Path(unit_dir) / "logs"
    d.mkdir(parents=True, exist_ok=True)
    n = 1
    while (d / f"launch-{n}-server.log").exists() or (d / f"launch-{n}-reserved").exists():
        n += 1
    (d / f"launch-{n}-reserved").write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n", encoding="utf-8")
    return n, d / f"launch-{n}-server.log"


def env_problem(environ: Mapping[str, str] | None = None) -> str | None:
    """Design section 8 item 3: no UFA_BUG* or UFA_ADAPTER_FIXES variable may reach a child."""
    e = os.environ if environ is None else environ
    for k in e:
        if k in P.FORBIDDEN_ENV or any(k.startswith(p) for p in P.FORBIDDEN_ENV_PREFIXES):
            return f"the environment variable {k} is set"
    return None

    """A Windows drive path as the WSL games see it (/mnt/d/...)."""
def wsl_path(p: str | Path) -> str:
    """``D:\a\b`` as ``/mnt/d/a/b`` (a Windows path as the WSL games see it)."""
    s = str(Path(p).resolve()).replace("\\", "/")
    return f"/mnt/{s[0].lower()}{s[2:]}" if len(s) > 2 and s[1] == ":" else s


def home_dir_for(unit_dir: str | Path, n: int) -> str:
    """A scratch ``home_dir`` per launch (PROOF-PRECONDITIONS, Cube 2 row), under the unit's own folder."""
    return f"{wsl_path(Path(unit_dir) / 'logs')}/home-{int(n)}"


def check_launch_config(game: str, config: Mapping[str, Any], plan_config: Mapping[str, Any],
                        unit_dir: str | Path) -> None:
    """R-1b's rule plus the allowed keys (``log_path`` always, ``home_dir`` only for a game whose plan says
    ``per_launch_home``), plus the R-1f forbidden key list (every game)."""
    from ..reflex.obs_guard import ObsKeyViolation, oracle_keys_in
    cfg = dict(config)
    lp = cfg.pop(P.LOG_KEY, None)
    if (P.GAMES.get(game) or {}).get("per_launch_home"):
        hd = cfg.pop("home_dir", None)
        want = None if lp is None else home_dir_for(unit_dir, int(Path(lp).name.split("-")[1]))
        if hd is None or hd != want:
            raise LaunchRefused(f"{game}: home_dir must be the per launch scratch {want!r}, not {hd!r}")
    if P.LOG_KEY in plan_config:
        raise LaunchRefused(f"{game}: the plan's own settings may not set {P.LOG_KEY}; the driver sets it per launch")
    if cfg != dict(plan_config):
        raise LaunchRefused(f"{game}: the launch config differs from the plan's launch_config beyond {P.LOG_KEY}")
    bad = oracle_keys_in(config) + [k for k in config if "bug" in str(k).lower() or str(k) in P.FORBIDDEN_CONFIG_KEYS]
    ref = (P.GAMES.get(game) or {}).get("refuse_config_keys", ())
    bad += [k for k in config if k in ref]
    if bad:
        raise ObsKeyViolation(f"{game}: the launch config names a bug, oracle or build choosing key: {sorted(set(bad))}")
    fixes = list(cfg.get("adapter_fixes") or [])
    if "contract_1_4" not in fixes:
        raise LaunchRefused(f"{game}: adapter_fixes must name contract_1_4")
    if lp is None:
        raise LaunchRefused(f"{game}: no per launch {P.LOG_KEY}; every R-1f launch keeps its own server log")
    logs = (Path(unit_dir) / "logs").resolve()
    p = Path(lp).resolve()
    if p.parent != logs or not p.name.startswith("launch-") or not p.name.endswith("-server.log"):
        raise LaunchRefused(f"{game}: {P.LOG_KEY} must be logs/launch-<n>-server.log under the unit folder")
    if p.exists():
        raise LaunchRefused(f"{game}: {p} exists; a launch log is never reused")


# ---------------------------------------------------------------- the clean build checks
def _sha_file(p: str) -> str | None:
    q = Path(p)
    if not q.exists():
        return None
    h = hashlib.sha256()
    with open(q, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha_wsl(p: str) -> str | None:
    try:
        r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "sha256sum", p], capture_output=True, text=True,
                           timeout=120, creationflags=0x08000000 if os.name == "nt" else 0)
    except Exception:                                                     # noqa: BLE001
        return None
    out = (r.stdout or "").split()
    return out[0] if r.returncode == 0 and out else None


def build_hashes(game: str, *, wsl_hash=_sha_wsl, file_hash=_sha_file, tree=None) -> dict[str, dict[str, str | None]]:
    """The hash of every file or tree the plan names as clean for ``game``, as read now."""
    if tree is None:
        from ..c14_pilot import tree_hash as _t
        tree = lambda p: _t(Path(p)).get("sha256")                        # noqa: E731
    cf = P.GAMES[game].get("clean_files") or {}
    out: dict[str, dict[str, str | None]] = {"windows": {}, "wsl": {}, "tree": {}}
    for p in cf.get("windows", {}):
        out["windows"][p] = file_hash(p)
    for p in cf.get("wsl", {}):
        out["wsl"][p] = wsl_hash(p)
    for p in cf.get("tree", {}):
        out["tree"][p] = tree(p)
    return out


def build_problem(game: str, now: Mapping[str, Mapping[str, str | None]] | None = None) -> str | None:
    """None when every served file or tree is the clean one and none is on the refusal list."""
    now = build_hashes(game) if now is None else now
    cf = P.GAMES[game].get("clean_files") or {}
    refuse = set((P.GAMES[game].get("refuse_hashes") or {}))
    for kind in ("windows", "wsl", "tree"):
        for path, want in (cf.get(kind) or {}).items():
            got = (now.get(kind) or {}).get(path)
            if got is None:
                return f"{game}: {path} cannot be hashed"
            if got in refuse:
                return f"{game}: {path} is on the refusal list ({P.GAMES[game]['refuse_hashes'][got]})"
            if got != want:
                return f"{game}: {path} is {got[:8]}, the clean build is {want[:8]}"
    return None


# ---------------------------------------------------------------- the env
class E14Env:
    """Layer-like interface over a ``UfaEnv14``. ``obs`` is the stripped observation, ``full`` the 1.4 one."""

    def __init__(self, env: Any, layer: Any) -> None:
        self.env, self.layer = env, layer
        self.full: dict[str, Any] | None = None

    @property
    def macro(self) -> Any:
        return getattr(self.layer, "macro", None)

    @property
    def last_applied(self) -> Any:
        return getattr(self.layer, "last_applied", None)

    def capabilities(self) -> dict[str, Any]:
        return self.layer.capabilities()

    def reset(self, seed: int) -> dict[str, Any]:
        _, info = self.env.reset(seed=int(seed))
        self.full = info.get("obs_1_4")
        return info["obs"]

    def step(self, action: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        _, _r, _term, _trunc, info = self.env.step(action)
        self.full = info.get("obs_1_4")
        obs = info["obs"]
        return obs, list(obs.get("events") or [])

    def close(self) -> None:
        self.env.close()


def make_env(game: str, aim_version: str, launch_seed: int, unit_dir: str | Path, *, adapter: Any = None,
             plan_config: Mapping[str, Any] | None = None,
             require_contract: str | None = P.CONTRACT) -> tuple[E14Env, dict[str, Any]]:
    """The game under contract 1.4 behind layer 1.1 with the named aim helper, with its own server log.
    Returns the env and the launch record. ``adapter``, ``plan_config`` and ``require_contract`` (None) are for
    tests with the stand in, which speaks contract 1.3; a real launch always requires "1.4"."""
    from ..env_1_4 import UfaEnv14
    from ..humanlike_v1_1 import LAYERS
    from ..reflex import aim_v2
    why = env_problem()
    if why:
        raise LaunchRefused(why)
    n, log = next_log_path(unit_dir)
    pc = dict(P.GAMES[game]["launch_config"] if plan_config is None else plan_config)
    cfg = {**pc, P.LOG_KEY: str(log)}
    if P.GAMES[game].get("per_launch_home"):
        cfg["home_dir"] = home_dir_for(unit_dir, n)
    check_launch_config(game, cfg, pc, unit_dir)
    if adapter is None:
        from ..registry import load_adapter_class
        adapter = load_adapter_class(P.GAMES[game]["adapter_module"])()
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": aim_version}, game=game,
                              aim_seed=launch_seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]:
        raise RuntimeError("the layer is not exactly layer 1.1")
    rec: dict[str, Any] = {"n": n, "game": game, "aim_helper": aim_version, "launch_seed": int(launch_seed),
                           "server_log": str(log), "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "contract_env": "UfaEnv14"}
    log.touch()
    (log.parent / f"launch-{n}-reserved").unlink(missing_ok=True)
    env = UfaEnv14(layer, config=cfg, max_steps=0, launch_seed=int(launch_seed))
    e = E14Env(env, layer)
    try:
        e.reset(int(launch_seed))                       # the launch: the first reset of a UfaEnv launches the game
    except BaseException as ex:
        rec["launch_error"] = repr(ex)[:400]
        close_launch(e, rec)
        raise
    caps = e.capabilities()
    problems = []
    if require_contract is not None and caps.get("contract") != require_contract:
        problems.append(f"capabilities()['contract'] reads {caps.get('contract')!r}, not {require_contract!r}")
    if not caps["humanlike_layer"]["active"]:
        problems.append("human-like layer not active on this adapter")
    if aim_v2.aim_version_of(layer) != aim_version:
        problems.append("the layer carries the wrong aim helper")
    if problems:
        close_launch(e, rec)
        raise RuntimeError("; ".join(problems))
    rec["contract"] = caps.get("contract")
    # design 8.1: ``progs_sha256`` recorded. Open Quartz runs the SHIPPED progs, so the adapter must report None.
    inner = getattr(layer, "inner", None)
    rec["adapter_progs_sha256"] = getattr(inner, "progs_sha256", None)
    rec["home_dir"] = cfg.get("home_dir")
    if P.GAMES[game].get("progs_sha256_must_be_none") and rec["adapter_progs_sha256"] is not None:
        close_launch(e, rec)
        raise RuntimeError(f"{game}: the adapter reports progs_sha256 {rec['adapter_progs_sha256']}, not the shipped progs")
    if rec["adapter_progs_sha256"] in (P.GAMES[game].get("refuse_hashes") or {}):
        close_launch(e, rec)
        raise RuntimeError(f"{game}: the adapter runs a progs on the refusal list")
    return e, rec


def _tail(path: Path, n: int) -> list[str]:
    try:
        lines = path.read_bytes().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-n:]


def _copy_wsl_file(src_wsl: str, dst: Path) -> bool:
    try:
        r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "cat", src_wsl], capture_output=True, timeout=30)
    except Exception:                                                     # noqa: BLE001
        return False
    if r.returncode != 0:
        return False
    dst.write_bytes(r.stdout)
    return True


def close_launch(env: Any, rec: dict[str, Any]) -> dict[str, Any]:
    """Close the launch (whatever state it is in) and seal its log record."""
    try:
        env.close()
    except Exception as e:                                                # noqa: BLE001
        rec["close_error"] = repr(e)[:300]
    log = Path(rec["server_log"])
    rec["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if log.exists():
        b = log.read_bytes()
        rec["server_log_bytes"] = len(b)
        rec["server_log_sha256"] = hashlib.sha256(b).hexdigest()
        rec["server_log_tail"] = _tail(log, P.LOG_TAIL_LINES)
    own = P.GAMES.get(rec.get("game", ""), {}).get("own_log_wsl")
    if own:
        inner = getattr(getattr(env, "layer", None), "inner", None)
        home = (getattr(inner, "config", {}) or {}).get("home_dir")
        if home:
            dst = log.with_name(f"launch-{rec['n']}-game-log.txt")
            if _copy_wsl_file(f"{home}/{own}", dst):
                rec["game_log"] = str(dst)
                rec["game_log_sha256"] = hashlib.sha256(dst.read_bytes()).hexdigest()
    return rec
