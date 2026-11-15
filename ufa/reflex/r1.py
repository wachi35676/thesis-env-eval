r"""Experiment R-1: the command line. BUILT AND DRY RUN ONLY. No real run without a dated student yes.

    python -m ufa.reflex.r1 plan                        print the plan and its hash (no game)
    python -m ufa.reflex.r1 pin                         write the pin file R1-PIN.json (no game)
    python -m ufa.reflex.r1 verify-seeds                prove the R-1 seed band unused on disk (no game)
    python -m ufa.reflex.r1 init --ruling H?? --part all   start the real run record (no game)
    python -m ufa.reflex.r1 extend --ruling H?? --part 2   add part 2 to a part 1 record (no game)
    python -m ufa.reflex.r1 smoke --game openarena --out D:\fps-slr\reflex-r1-smoke   (a GAME, smoke band)
    python -m ufa.reflex.r1 launch --detach             start the loop detached, hidden, below normal
    python -m ufa.reflex.r1 loop                        the loop itself (yields to the two supervisors)
    python -m ufa.reflex.r1 worker --unit UNIT          one unit, normally started by the loop
    python -m ufa.reflex.r1 analyse --part 1|2          the readings and the verdict (no game)
    python -m ufa.reflex.r1 status                      one screen of state (no game)
    python -m ufa.reflex.r1 dry-run --out DIR           the whole harness against the STAND IN

The one run root is ``D:/fps-slr/reflex-r1`` (``r1_plan.RUN_ROOT``); a real run anywhere else is
refused (audit C6, review P2-13). Layout:

    manifest.json              ruling, plan hash, pin hash, every pinned file hash at init
    units/<unit>/unit.json     status, attempts, every launch's provenance, one row per episode
    units/<unit>/streams/      the full per step stream of every episode (format of ufa/bugs/stream.py);
                               a cut attempt kept as <name>.crashed-N, a refused one as <name>.refused-N
    units/<unit>/heartbeat.json, units/<unit>/obs-keys.json
    units/train__<game>/train/resume.pt   the training state, written after every update
    loop-state.json, loop.log, loop-events.jsonl, STOP, LOOP-STOP, STALL.flag
    analysis-part1.json, analysis-part2.json (each with a .sha256 beside it)

FREEZE (review P1-1, P1-2). Every file that can change a number is listed in ``PIN_FILES``. ``pin``
writes their hashes and the plan hash into ``docs/fps-expansion/reflex-explore/R1-PIN.json``. A real
``init`` refuses unless that file exists and matches the tree, and records it; every unit's preflight
and the analysis refuse unless every listed file still has its recorded hash. The steward commits the
pin file and the files it lists in one named freeze commit before ``init``.

Exit codes of ``worker``: 0 unit complete, 3 stopped by the STOP file, 4 memory or disk, 5 refused
(plan or pinned file changed, held out game, missing ruling, preflight, observation key outside the
allowlist), 6 launch failure, 7 waiting for the auditor's AssaultCube key answer, 8 another game job
appeared after the slot was taken, 1 anything else.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from . import machine as M
from . import r1_plan as P

REPO = Path(__file__).resolve().parents[2]
DEFAULT_OUT = Path(P.RUN_ROOT)
PIN_PATH = REPO / "docs" / "fps-expansion" / "reflex-explore" / "R1-PIN.json"
EXIT_OK, EXIT_CRASH, EXIT_STOPPED, EXIT_MEMORY, EXIT_REFUSED, EXIT_LAUNCH, EXIT_WAIT, EXIT_BUSY = 0, 1, 3, 4, 5, 6, 7, 8
RETRY_EXITS = (EXIT_OK, EXIT_STOPPED, EXIT_MEMORY, EXIT_WAIT, EXIT_BUSY)
MAX_ATTEMPTS = 3
STALL_S, KILL_S = 900, 2700
FLAGS = 0x00000200 | 0x08000000 | 0x01000000 | 0x00004000     # new group, no window, breakaway, below normal
#: Every file whose change could change an R-1 number (review P1-2, P2-6). Hashed with LF line ends
#: so a CRLF checkout of the same commit hashes the same.
EXTERNAL_PIN = ("ufa/aim.py", "ufa/humanlike.py", "ufa/humanlike_v1_1.py", "ufa/contract.py", "ufa/env.py",
                "ufa/base.py", "ufa/registry.py", "ufa/coach/coach_v2.py", "ufa/coach/coach.py", "ufa/pilot/ppo_h8.py",
                "ufa/pilot/shared.py", "ufa/adapters/openarena/adapter.py", "ufa/adapters/assaultcube/adapter.py")
REFLEX_PIN = ("__init__.py", "aim_v2.py", "bodies.py", "debounce.py", "machine.py", "measure.py", "obs_guard.py",
              "r1.py", "r1_plan.py", "replay_check.py", "standin.py", "track.py")
PIN_FILES = tuple(f"ufa/reflex/{f}" for f in REFLEX_PIN) + EXTERNAL_PIN
STEPS_EXACT = P.STEPS_PER_EPISODE


# ====================================================================== small tools
def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def sha256_lf(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def files_hashes() -> dict[str, str | None]:
    return {f: (sha256_lf(REPO / f) if (REPO / f).exists() else None) for f in PIN_FILES}


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str) + "\n", encoding="utf-8")
    for _ in range(100):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.1)
    os.replace(tmp, path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def unit_dir(out: Path, unit: str) -> Path:
    return out / "units" / unit.replace(":", "__")


def imported_hashes() -> dict[str, str]:
    """sha256 of every ``ufa`` module this process has actually imported (the code that ran)."""
    out = {}
    for name, mod in sorted(sys.modules.items()):
        f = getattr(mod, "__file__", None)
        if (name == "ufa" or name.startswith("ufa.")) and f and f.endswith(".py") and Path(f).exists():
            out[name] = sha256_lf(Path(f))
    return out


def git_head() -> str | None:
    try:
        o = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20,
                           creationflags=M.NOWIN if os.name == "nt" else 0)
        return o.stdout.strip() or None
    except Exception:                                                     # noqa: BLE001
        return None


def _norm(p: Path | str) -> str:
    return str(Path(p).resolve()).replace("\\", "/").rstrip("/").lower()


def root_problem(out: Path, standin: bool) -> str | None:
    """Audit C6: never under the census or bug folders; a real run only at the one run root."""
    n = _norm(out) + "/"
    if "fps-slr/adapters/work" in n or "/census" in n or "/bugs/" in n:
        return "the run root is inside a census or bug folder"
    if not standin and _norm(out) != _norm(P.RUN_ROOT):
        return f"a real run writes only under {P.RUN_ROOT} (audit C6); any other root is a new experiment"
    return None


def write_pin(path: Path = PIN_PATH) -> dict[str, Any]:
    pin = {"experiment": P.EXPERIMENT, "written": now(), "plan_sha256": P.plan_hash(), "run_root": P.RUN_ROOT,
           "seed_band": [P.BAND_BASE, P.BAND_TOP], "smoke_base": P.SMOKE_BASE, "files_sha256_lf": files_hashes(),
           "note": "commit this file and every file it lists in one named freeze commit before init (review P1-1)"}
    write_json(path, pin)
    return pin


# ====================================================================== the run record
class Run:
    """One run root: real (``standin`` False) or the dry run against the stand in."""

    def __init__(self, out: Path, *, standin: bool = False) -> None:
        self.out = Path(out)
        self.standin = standin
        self.manifest_path = self.out / "manifest.json"

    def manifest(self) -> dict[str, Any]:
        return read_json(self.manifest_path, {}) or {}

    def games(self) -> list[str]:
        return list(self.manifest().get("games") or (["_r1_standin"] if self.standin else list(P.GAMES)))

    def block(self, game: str) -> int:
        return P.DRYRUN_BASE if self.standin else P.block_base(game)

    def groups(self, game: str, part: str) -> list[int]:
        off = {"part1": P.PART1_OFFSETS, "gocheck": P.GOCHECK_OFFSETS}[part]
        return [self.block(game) + o for o in off]

    def train_seed_of(self, game: str, k: int) -> int:
        if not self.standin:
            return P.train_episode_seed(game, k)
        g = self.block(game) + P.TRAIN_OFFSETS[0] + k // P.TRAIN_EPISODES_PER_GROUP
        return P.episode_seed(g, k % P.TRAIN_EPISODES_PER_GROUP)

    def launch_config(self, game: str) -> dict[str, Any]:
        """From the plan file only in a real run (review P1-2); nothing for the stand in."""
        return {} if self.standin else dict(P.GAMES[game]["launch_config"])

    def train_steps(self) -> int:
        """The plan's budget; a manifest value is honoured for the stand in only (review P1-2)."""
        return int(self.manifest().get("train_steps") or P.TRAIN_STEPS) if self.standin else P.TRAIN_STEPS

    def force_train(self) -> bool:
        return bool(self.manifest().get("force_train")) if self.standin else P.FORCE_TRAIN

    def parts(self) -> list[str]:
        return list(self.manifest().get("parts") or ["1", "2"])

    def units(self) -> list[str]:
        out: list[str] = []
        parts = self.parts()
        for g in self.games():
            if "1" in parts:
                out += [f"part1:{g}:{b}" for b in P.PART1_BODIES]
        if "2" in parts:
            for g in self.games():
                out.append(f"train:{g}")
                out += [f"gocheck:{g}:{b}" for b in P.GOCHECK_BODIES]
        return out

    def unit(self, unit: str) -> dict[str, Any]:
        return read_json(unit_dir(self.out, unit) / "unit.json", {}) or {}

    def save_unit(self, unit: str, rec: dict[str, Any]) -> None:
        write_json(unit_dir(self.out, unit) / "unit.json", rec)

    def expected_episodes(self, unit: str) -> list[tuple[int, int]]:
        kind, game = unit.split(":")[:2]
        if kind == "part1":
            return [(g, k) for g in self.groups(game, "part1") for k in range(P.PART1_EPISODES)]
        if kind == "gocheck":
            return [(g, k) for g in self.groups(game, "gocheck") for k in range(P.GOCHECK_EPISODES)]
        return []

    def complete(self, unit: str) -> bool:
        rec = self.unit(unit)
        if unit.startswith("train:"):
            return rec.get("status") == "trained"
        done = {(e["group"], e["episode"]) for e in rec.get("episodes") or []}
        return all(x in done for x in self.expected_episodes(unit))

    def held(self, unit: str) -> bool:
        return self.unit(unit).get("status") == "held"

    def ac_record_only(self, unit: str) -> bool:
        """Audit C1 for AssaultCube: with no auditor allowlist filed, the FIRST AssaultCube unit runs
        one episode that only records the key sets, and nothing else of AssaultCube runs."""
        from .obs_guard import load_ac_allowlist
        if self.standin or unit.split(":")[1] != "assaultcube" or load_ac_allowlist() is not None:
            return False
        first = next(u for u in self.units() if u.split(":")[1] == "assaultcube")
        return unit == first and not (self.out / "ac-keys-for-auditor.json").exists()

    def ac_waiting(self, unit: str) -> str | None:
        from .obs_guard import load_ac_allowlist, recorded_outside
        if self.standin or unit.split(":")[1] != "assaultcube":
            return None
        allow = load_ac_allowlist()
        if allow is not None:
            rec_path = self.out / "ac-keys-for-auditor.json"
            if rec_path.exists():
                bad = recorded_outside(read_json(rec_path), allow)
                if bad:
                    return ("refused by the auditor's AssaultCube allowlist: the record only episode carried "
                            f"keys outside it {bad} (audit C1)")
            return None
        if self.ac_record_only(unit):
            return None
        return "waiting for the auditor's answer on the AssaultCube observation keys (audit C1)"

    def eligible(self, unit: str) -> tuple[bool, str]:
        kind, game = unit.split(":")[:2]
        w = self.ac_waiting(unit)
        if w:
            return False, w
        if kind == "part1":
            return True, ""
        a1 = read_json(self.out / "analysis-part1.json")
        if a1 is None:
            return False, "part 1 not analysed yet"
        if not (a1.get("games", {}).get(game, {}).get("P1b", {}).get("pass") or self.force_train()):
            return False, f"{game} failed P1-b, so it is not trained (judgement section 4)"
        if kind == "gocheck" and not self.complete(f"train:{game}"):
            return False, "training not complete"
        return True, ""

    def todo(self) -> list[str]:
        return [u for u in self.units() if not self.complete(u) and not self.held(u) and self.eligible(u)[0]]

    def ckpt(self, game: str) -> Path:
        return unit_dir(self.out, f"train:{game}") / "train" / "resume.pt"


# ====================================================================== preflight
def init_run(out: Path, ruling: str, parts: str, *, standin: bool = False, force_train: bool = False,
             note: str = "") -> dict[str, Any]:
    """Create the run record. Refuses an existing record with another plan hash, a root outside the
    one run root, and (real runs) a missing or stale pin file."""
    if not str(ruling or "").strip():
        raise SystemExit("refused: a real run needs --ruling, the dated DECISION-LOG row of the student's yes")
    why = root_problem(out, standin)
    if why:
        raise SystemExit(f"refused: {why}")
    run = Run(out, standin=standin)
    old = read_json(run.manifest_path)
    if old is not None:
        if old.get("plan_sha256") != P.plan_hash():
            raise SystemExit("refused: a run record with another plan hash exists here")
        return old
    fh = files_hashes()
    pin_sha = None
    if not standin:
        pin = read_json(PIN_PATH)
        if pin is None:
            raise SystemExit(f"refused: no pin file {PIN_PATH}; run `r1 pin` and commit it first (review P1-1)")
        if pin.get("plan_sha256") != P.plan_hash() or pin.get("files_sha256_lf") != fh:
            raise SystemExit("refused: the pin file does not match the tree; re-pin and commit before init")
        pin_sha = sha256_file(PIN_PATH)
    games = ["_r1_standin"] if standin else list(P.GAMES)
    m = {"experiment": P.EXPERIMENT, "created": now(), "ruling": ruling, "note": note,
         "label": "STAND-IN, NOT A RESULT" if standin else "real run", "standin": standin,
         "parts": ["1", "2"] if parts == "all" else [parts], "games": games,
         "force_train": bool(force_train) if standin else P.FORCE_TRAIN,
         "plan_sha256": P.plan_hash(), "pin_sha256": pin_sha, "files_sha256_lf": fh, "plan": P.plan_dict(),
         "launch_config": {g: ({} if standin else P.GAMES[g]["launch_config"]) for g in games},
         "git_head": git_head()}
    write_json(run.manifest_path, m)
    return m


def extend_run(out: Path, ruling: str, part: str) -> dict[str, Any]:
    """Add part 2 (or 1) under a further dated ruling. The plan and every pinned file must be as recorded."""
    if not str(ruling or "").strip():
        raise SystemExit("refused: extending a run needs --ruling")
    run = Run(out, standin=bool((read_json(Path(out) / "manifest.json", {}) or {}).get("standin")))
    m = read_json(run.manifest_path)
    if m is None:
        raise SystemExit("refused: no run record here")
    if m.get("plan_sha256") != P.plan_hash() or m.get("files_sha256_lf") != files_hashes():
        raise SystemExit("refused: the plan or a pinned file changed since the run record was made")
    if part not in m["parts"]:
        m["parts"] = sorted(set(m["parts"]) | {part})
        m.setdefault("extensions", []).append({"at": now(), "part": part, "ruling": ruling})
        write_json(run.manifest_path, m)
    return m


def preflight(run: Run, game: str | None) -> str | None:
    """A reason to refuse, or None. Read by every worker before it launches anything, and by analyse."""
    m = read_json(run.manifest_path)
    if m is None:
        return "no run record (run init first)"
    if m.get("plan_sha256") != P.plan_hash():
        return "the plan or its pass rule changed since the run record was made"
    cur = files_hashes()
    rec = m.get("files_sha256_lf") or {}
    if set(rec) != set(cur):
        return "the pinned file list differs from the run record's"
    for f, h in rec.items():
        if cur.get(f) != h:
            return f"pinned file {f} changed since the run record was made"
    why = root_problem(run.out, run.standin)
    if why:
        return why
    if run.standin:
        return None if game in ("_r1_standin", None) else "the dry run plays the stand in only"
    if not PIN_PATH.exists() or sha256_file(PIN_PATH) != m.get("pin_sha256"):
        return "the pin file is missing or changed since init"
    if game is None:
        return None
    if game in P.HELD_OUT:
        return f"{game} is a held out game"
    if game not in P.GAMES:
        return f"{game} is not an R-1 game"
    return None


# ====================================================================== environment
class GuardedEnv:
    """A launched layer whose every observation passes the audit C1 key guard."""

    def __init__(self, layer: Any, guard: Any) -> None:
        self.layer, self.guard = layer, guard

    def __getattr__(self, k: str) -> Any:
        return getattr(self.layer, k)

    def reset(self, seed: int) -> dict[str, Any]:
        obs = self.layer.reset(seed)
        self.guard.check(obs)
        return obs

    def step(self, action: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        obs, ev = self.layer.step(action)
        self.guard.check(obs)
        return obs, ev


def make_env(run: Any, game: str, aim_version: str, seed: int) -> Any:
    """The game (or the stand in) behind layer 1.1 with the named aim helper, launched."""
    from . import aim_v2
    from ..humanlike_v1_1 import LAYERS
    from .obs_guard import check_launch_config
    cfg = run.launch_config(game)
    if not run.standin:
        check_launch_config(game, cfg, P.GAMES[game]["launch_config"])
        from ..registry import load_adapter_class
        adapter = load_adapter_class(str(REPO / "ufa" / "adapters" / game / "adapter.py"))()
    else:
        from .standin import StandIn
        adapter = StandIn()
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": aim_version}, game=game,
                              aim_seed=seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]:
        raise RuntimeError("the layer is not exactly layer 1.1")
    layer.launch(seed, cfg)
    caps = layer.capabilities()
    if not caps["humanlike_layer"]["active"]:
        layer.close()
        raise RuntimeError("human-like layer not active on this adapter, refusing")
    if aim_v2.aim_version_of(layer) != aim_version:
        layer.close()
        raise RuntimeError("the layer carries the wrong aim helper")
    return layer


def provenance(run: Run, game: str, unit: str, extra: dict[str, Any]) -> dict[str, Any]:
    try:
        import torch
        tv = torch.__version__
    except Exception:                                                     # noqa: BLE001
        tv = None
    return {"at": now(), "pid": os.getpid(), "argv": sys.argv, "python": sys.version, "torch": tv,
            "platform": platform.platform(), "git_head": git_head(), "plan_sha256": P.plan_hash(),
            "files_sha256_lf": files_hashes(), "imported_sha256": imported_hashes(), "unit": unit, **extra}


# ====================================================================== evaluation units
def play_episode(layer: Any, arm: Any, game: str, unit: str, group: int, k: int, seed: int, steps: int,
                 stream_path: Path | None, label: str, guard: Any = None) -> dict[str, Any]:
    """One episode. The stream stores ``layer.last_applied``: the action AFTER the debounce (applied by
    the arm) and AFTER the aim macro and the caps (applied by the layer), audit condition C2."""
    from ..aim import AimMacro
    from .measure import EpisodeMeter, StreamWriter, own_events
    from .obs_guard import ObsKeyViolation
    t0 = time.time()
    arm.reset(seed)
    obs = layer.reset(seed)
    if guard is not None:
        guard.check(obs)
    mc0 = dict(getattr(layer.macro, "counters", {}) or {})
    dc0 = dict(arm.debounce.counters)
    geo = AimMacro(0, sigma_deg=0.0).configure(layer.capabilities())
    meter = EpisodeMeter(geo)
    meter._alive = (obs.get("self") or {}).get("alive")
    views: dict[str, dict[str, int]] = {}
    w = StreamWriter(stream_path, {"label": label, "experiment": P.EXPERIMENT, "unit": unit, "game": game,
                                   "policy": arm.name, "group": group, "episode": k, "seed": seed,
                                   "aim_helper": arm.aim_version, "debounce": arm.debounce.spec.label,
                                   "armed": [], "build": "pristine"}) if stream_path else None
    done_reason = None
    try:
        if w:
            w.row(0, obs, None)
        for t in range(1, steps + 1):
            a = arm(obs)
            meter.before(obs)
            nobs, events = layer.step(a)
            if guard is not None:
                guard.check(nobs)
            applied = layer.last_applied
            meter.after(nobs, events)
            body_info = arm.info.get("body") or {}
            heads = body_info.get("heads")
            if heads is not None:
                vm = "rule_aim" if body_info.get("rule_aim") else {0: "free", 1: "track", 2: "macro"}.get(
                    int(heads[1]), "other")
                v = views.setdefault(vm, {"steps": 0, "hits": 0})
                v["steps"] += 1
                v["hits"] += sum(1 for e in own_events(events) if e.get("type") == "hit")
            if w:
                w.row(t, nobs, applied.to_dict(), {**arm.info, "macro": dict(getattr(layer.macro, "last", {}) or {})})
            obs = nobs
            ep = obs.get("episode") or {}
            if ep.get("done"):
                done_reason = ep.get("reason") or "done"
                break
    except BaseException as e:
        if w:
            w.abort("refused" if isinstance(e, ObsKeyViolation) else "crashed")
        raise
    if w:
        w.close()
    r = meter.result()
    r.update(body=arm.name, group=group, episode=k, seed=seed, done_reason=done_reason,
             wall_s=round(time.time() - t0, 2), view_modes=views or None,
             debounce={kk: v - dc0.get(kk, 0) for kk, v in arm.debounce.counters.items()},
             macro={kk: v - mc0.get(kk, 0) for kk, v in (getattr(layer.macro, "counters", {}) or {}).items()
                    if isinstance(v, (int, float))},
             stream=str(stream_path.name) if stream_path else None,
             stream_sha256=sha256_file(stream_path) if stream_path else None)
    return r


def run_eval_unit(run: Run, unit: str, guard: Callable[[], str | None], log: Callable[[str], None]) -> int:
    from .bodies import BODIES, make_arm
    from .obs_guard import ObsGuard, ObsKeyViolation
    kind, game, body = unit.split(":")
    ud = unit_dir(run.out, unit)
    rec = run.unit(unit) or {"unit": unit, "game": game, "body": body, "status": "todo", "episodes": [],
                             "attempts": [], "launches": [], "label": "STAND-IN, NOT A RESULT" if run.standin else "real"}
    todo = [x for x in run.expected_episodes(unit) if x not in {(e["group"], e["episode"]) for e in rec["episodes"]}]
    if not todo:
        rec["status"] = "complete"
        run.save_unit(unit, rec)
        return EXIT_OK
    record_only = run.ac_record_only(unit)
    if record_only:
        todo = todo[:1]
    try:
        og = ObsGuard(game, record_only=record_only)
    except ObsKeyViolation as e:
        log(f"{unit}: {e}")
        return EXIT_WAIT
    gs = run.groups(game, "part1" if kind == "part1" else "gocheck")
    seed_launch = P.launch_seed(gs[0])
    why = guard()
    if why:
        log(f"{unit}: not started, {why}")
        return EXIT_STOPPED if why == "STOP file" else EXIT_MEMORY
    try:
        layer = make_env(run, game, BODIES[body].aim_version, seed_launch)
    except ObsKeyViolation as e:
        rec["attempts"].append({"at": now(), "error": f"refused: {e}"[:600]})
        rec["status"] = "held"
        run.save_unit(unit, rec)
        return EXIT_REFUSED
    except Exception as e:                                                # noqa: BLE001
        rec["attempts"].append({"at": now(), "error": f"launch: {e!r}"[:600]})
        run.save_unit(unit, rec)
        log(f"{unit}: launch failed {e!r}")
        return EXIT_LAUNCH
    rc = EXIT_OK
    try:
        caps = layer.capabilities()
        needs = BODIES[body].needs_ckpt
        arm = make_arm(body, caps, seed_launch, ckpt=run.ckpt(game) if needs else None)
        rec["launches"].append(provenance(run, game, unit, {"launch_seed": seed_launch,
                                                             "launch_config": run.launch_config(game),
                                                             "aim_helper": arm.aim_version,
                                                             "debounce": arm.debounce.spec.label,
                                                             "ckpt_sha256": sha256_file(run.ckpt(game)) if needs else None}))
        rec["status"] = "running"
        run.save_unit(unit, rec)
        for g, k in todo:
            why = guard()
            if why:
                log(f"{unit}: stopping before g{g} e{k}, {why}")
                rc = EXIT_STOPPED if why == "STOP file" else EXIT_MEMORY
                break
            seed = P.episode_seed(g, k)
            sp = ud / "streams" / f"{body}_g{g}_e{k}.jsonl.gz"
            r = play_episode(layer, arm, game, unit, g, k, seed, P.STEPS_PER_EPISODE, sp, rec["label"], guard=og)
            rec["episodes"].append(r)
            run.save_unit(unit, rec)
            write_json(ud / "heartbeat.json", {"t": time.time(), "at": now(), "episodes": len(rec["episodes"])})
            write_json(ud / "obs-keys.json", og.record())
            log(f"{unit} g{g} e{k}: hits {r['hits']} fast {r['fast_hits']} shots {r['shots']} steps {r['steps']} "
                f"{r['wall_s']} s")
    except ObsKeyViolation as e:
        rec["attempts"].append({"at": now(), "error": f"refused: {e}"[:600]})
        rec["status"] = "held"
        rc = EXIT_REFUSED
        log(f"{unit}: refused, {e}")
    except Exception as e:                                                # noqa: BLE001
        rec["attempts"].append({"at": now(), "error": repr(e)[:600]})
        rc = EXIT_CRASH
        log(f"{unit}: crashed {e!r}")
    finally:
        try:
            layer.close()
        except Exception:                                                 # noqa: BLE001
            pass
    if rec.get("status") == "held":
        run.save_unit(unit, rec)
        return rc
    if record_only and rc == EXIT_OK:
        write_json(run.out / "ac-keys-for-auditor.json",
                   {"written": now(), "unit": unit, "stream": rec["episodes"][-1]["stream"] if rec["episodes"] else None,
                    "key_sets": og.record(),
                    "note": "send to the auditor; AssaultCube units wait for R1-AC-KEYS-ALLOWED.json (audit C1)"})
        rec["status"] = "partial"
        run.save_unit(unit, rec)
        return EXIT_WAIT
    have = {(e["group"], e["episode"]) for e in rec["episodes"]}
    if rc == EXIT_OK and all(x in have for x in run.expected_episodes(unit)):
        rec["status"] = "complete"
    elif rc == EXIT_CRASH and len(rec["attempts"]) >= MAX_ATTEMPTS:
        rec["status"] = "held"
    else:
        rec["status"] = "partial"
    run.save_unit(unit, rec)
    return rc


# ====================================================================== the training unit
def run_train_unit(run: Run, unit: str, guard: Callable[[], str | None], log: Callable[[str], None],
                   steps: int | None = None, save_streams: bool = True) -> int:
    from .debounce import DEBOUNCE, KeyDebounce
    from .measure import StreamWriter
    from .obs_guard import ObsGuard, ObsKeyViolation
    from .track import Runner, StopRequested, TrackBody, budget_steps, train
    from ..pilot.shared import scales_from_caps
    game = unit.split(":")[1]
    ud = unit_dir(run.out, unit)
    td = ud / "train"
    td.mkdir(parents=True, exist_ok=True)
    steps = int(steps or run.train_steps())
    rec = run.unit(unit) or {"unit": unit, "game": game, "status": "todo", "attempts": [], "launches": [],
                             "label": "STAND-IN, NOT A RESULT" if run.standin else "real",
                             "train_seed": P.TRAIN_SEED, "budget_steps": budget_steps(steps)}
    if rec.get("status") == "trained":
        return EXIT_OK
    why = guard()
    if why:
        return EXIT_STOPPED if why == "STOP file" else EXIT_MEMORY
    try:
        og = ObsGuard(game)
    except ObsKeyViolation as e:
        log(f"{unit}: {e}")
        return EXIT_WAIT
    used_path = td / "episodes-used.json"
    used = read_json(used_path, {"next": 0}) or {"next": 0}
    seed_launch = P.launch_seed(run.block(game) + P.TRAIN_OFFSETS[0])
    try:
        layer = make_env(run, game, "1.0", seed_launch)
    except Exception as e:                                                # noqa: BLE001
        rec["attempts"].append({"at": now(), "error": f"launch: {e!r}"[:600]})
        run.save_unit(unit, rec)
        return EXIT_LAUNCH
    rc = EXIT_OK
    try:
        caps = layer.capabilities()
        sc = scales_from_caps(caps)
        deb = KeyDebounce(DEBOUNCE)
        body = TrackBody(caps, deb, sc["pos_scale"], sc["vel_scale"])
        ck = td / "resume.pt"
        start = int(used.get("next", 0))
        if ck.exists():
            import torch
            start = max(start, int(torch.load(ck, weights_only=False).get("next_episode", 0)))

        def seed_of(k: int) -> int:
            s = run.train_seed_of(game, k)
            used["next"] = k + 1
            used.setdefault("seeds", []).append(s)
            write_json(used_path, used)
            return s

        def writer(k: int, s: int):
            if not save_streams:
                return None
            return StreamWriter(ud / "streams" / f"train_e{k:05d}.jsonl.gz",
                                {"label": rec["label"], "experiment": P.EXPERIMENT, "unit": unit, "game": game,
                                 "policy": "track_training", "episode_index": k, "seed": s, "aim_helper": "1.0",
                                 "debounce": deb.spec.label, "armed": [], "build": "pristine"})
        rec["launches"].append(provenance(run, game, unit, {"launch_seed": seed_launch, "scales": sc,
                                                             "launch_config": run.launch_config(game),
                                                             "start_episode": start,
                                                             "resume_sha256": sha256_file(ck) if ck.exists() else None}))
        rec["status"] = "running"
        run.save_unit(unit, rec)
        runner = Runner(GuardedEnv(layer, og), body, deb, seed_of, start_episode=start, writer=writer)
        last_hb = [0.0]

        def should_stop() -> str | None:
            if time.time() - last_hb[0] > 30:
                write_json(ud / "heartbeat.json", {"t": time.time(), "at": now(), "episode": runner.ep})
                last_hb[0] = time.time()
            return guard()
        try:
            st = train(runner, P.TRAIN_SEED, steps, ck, log=log, should_stop=should_stop)
            rec.update(status="trained", finished=now(), steps_done=st["steps"], updates=st["updates"],
                       resume_sha256=sha256_file(ck), episodes_played=runner.ep)
        except StopRequested as e:
            rec["status"] = "partial"
            rc = EXIT_STOPPED if str(e) == "STOP file" else EXIT_MEMORY
            log(f"{unit}: stopped at a rollout boundary, {e}")
        finally:
            runner.close()
    except ObsKeyViolation as e:
        rec["attempts"].append({"at": now(), "error": f"refused: {e}"[:600]})
        rec["status"] = "held"
        rc = EXIT_REFUSED
    except Exception as e:                                                # noqa: BLE001
        rec["attempts"].append({"at": now(), "error": repr(e)[:600]})
        rec["status"] = "held" if len(rec["attempts"]) >= MAX_ATTEMPTS else "partial"
        rc = EXIT_CRASH
        log(f"{unit}: crashed {e!r}")
    finally:
        try:
            layer.close()
        except Exception:                                                 # noqa: BLE001
            pass
    write_json(ud / "obs-keys.json", og.record())
    run.save_unit(unit, rec)
    return rc


# ====================================================================== analysis
def _episodes(run: Run, kind: str, game: str, bodies: tuple[str, ...]) -> list[dict[str, Any]]:
    out = []
    for b in bodies:
        u = f"{kind}:{game}:{b}"
        if not run.complete(u):
            raise SystemExit(f"refused: {u} is not complete; a missing cell is reported, never skipped")
        for e in run.unit(u)["episodes"]:
            if int(e["steps"]) != STEPS_EXACT:
                raise SystemExit(f"refused: {u} g{e['group']} e{e['episode']} has {e['steps']} steps, not {STEPS_EXACT}")
            out.append(dict(e, body=b))
    return out


def _consistency(run: Run, units: list[str], ckpt_unit: str | None) -> None:
    """Review P1-2: the compared units ran the same code (imported module hashes agree where they
    overlap) and every network body used the one checkpoint the training produced."""
    seen: dict[str, str] = {}
    for u in units:
        for L in run.unit(u).get("launches") or []:
            for mod, h in (L.get("imported_sha256") or {}).items():
                if seen.setdefault(mod, h) != h:
                    raise SystemExit(f"refused: module {mod} differs between compared launches ({u})")
    if ckpt_unit is not None:
        want = run.unit(ckpt_unit).get("resume_sha256")
        for u in units:
            for L in run.unit(u).get("launches") or []:
                if L.get("ckpt_sha256") is not None and L["ckpt_sha256"] != want:
                    raise SystemExit(f"refused: {u} used a checkpoint other than the training's final state")


def _test(eps: list[dict[str, Any]], a: str, b: str, key: str, groups: list[int]) -> dict[str, Any]:
    from .measure import exact_perm_one_sided, group_means
    ga = group_means([e for e in eps if e["body"] == a], key, groups)
    gb = group_means([e for e in eps if e["body"] == b], key, groups)
    t = exact_perm_one_sided(ga, gb)
    rev = exact_perm_one_sided(gb, ga)
    return {"a": a, "b": b, "key": key, "group_means_a": ga, "group_means_b": gb, **t,
            "reverse_p": rev["p"], "pass": t["p"] <= P.ALPHA + 1e-15}


def part2_verdict(per_game: dict[str, dict[str, Any]], held: list[str], trained: list[str]) -> str:
    """The hashed outcome key from the per game tests (pure, the tests drive it)."""
    if held:
        return "incomplete"
    if not trained:
        return "not_trained"
    vals = list(per_game.values())
    if sum(1 for v in vals if v["all_three"]) >= P.P2["games_needed"]:
        return "abc_pass"
    if any(v["tests"]["a"]["pass"] and v["c_all"] for v in vals):
        return "ac_pass_b_fail"
    if any(v["tests"]["a"]["pass"] for v in vals):
        return "a_pass_c_fail"
    return "a_fail"


def part2_game(eps: list[dict[str, Any]], gs: list[int]) -> dict[str, Any]:
    from .measure import per_body_table
    ta = _test(eps, **P.P2["a"], groups=gs)
    tb = _test(eps, **P.P2["b"], groups=gs)
    tc = [_test(eps, **c, groups=gs) for c in P.P2["c"]]
    wording = [_test(eps, **c, groups=gs) for c in P.LEARNED_LEAD_WORDING]
    return {"table": per_body_table(eps), "tests": {"a": ta, "b": tb, "c": tc},
            "c_all": all(x["pass"] for x in tc),
            "all_three": ta["pass"] and tb["pass"] and all(x["pass"] for x in tc),
            "learned_lead_wording_tests": wording,
            "learned_lead_wording_allowed": all(x["pass"] for x in wording)}


def analyse(run: Run, part: str) -> dict[str, Any]:
    from .measure import per_body_table
    why = preflight(run, None)
    if why:
        raise SystemExit(f"refused: {why}")
    m = run.manifest()
    res: dict[str, Any] = {"experiment": P.EXPERIMENT, "part": part, "written": now(), "label": m.get("label"),
                           "plan_sha256": P.plan_hash(), "pin_sha256": m.get("pin_sha256"), "ruling": m.get("ruling"),
                           "test": P.TEST, "alpha": P.ALPHA, "alpha_note": P.ALPHA_NOTE, "hit_unit": P.HIT_UNIT,
                           "scope": "pristine games only: aim helper 2.0 and the debounce are NOT cleared for armed "
                                    "use (R1-AUDIT-VERDICT-2026-11-15.md section 2)", "games": {}}
    if part == "1":
        for g in run.games():
            units = [f"part1:{g}:{b}" for b in P.PART1_BODIES]
            eps = _episodes(run, "part1", g, P.PART1_BODIES)
            _consistency(run, units, None)
            gs = run.groups(g, "part1")
            p1a = _test(eps, P.P1A["a"], P.P1A["b"], P.P1A["key"], gs)
            lead = [e["macro"] for e in eps if e["body"] == P.P1A["a"]]
            applied = sum(x.get("lead_applied", 0) for x in lead)
            withtgt = sum(x.get("aim_with_target", 0) for x in lead)
            share = applied / withtgt if withtgt else 0.0
            p1a["lead_applied_share"] = round(share, 4)
            p1a["void"] = share < P.P1A["void_if_lead_share_below"]
            tab = per_body_table(eps)
            rate = tab[P.P1B["body"]]["hits_per_4096_steps"] or 0.0
            ref = tab[P.P1B["reference"]]["hits_per_4096_steps"] or 0.0
            p1b = {"body": P.P1B["body"], "reference": P.P1B["reference"], "hits_per_4096": rate,
                   "reference_hits_per_4096": ref, "ratio": (rate / ref) if ref else None,
                   "hits_counted": int(sum(e["hits"] for e in eps if e["body"] == P.P1B["body"])),
                   "pass": rate >= P.P1B["min_hits_per_4096"] and rate >= P.P1B["min_ratio"] * ref,
                   "note": "rests on a handful of hits (review P2-12)"}
            res["games"][g] = {"table": tab, "P1a": p1a, "P1b": p1b,
                               "printed": {"lead_range_vs_helper": _test(eps, "coach_lead_range", "coach_helper", "hits", gs),
                                           "debounced_pair": _test(eps, "coach_lead3_db", "coach_helper_db", "hits", gs)}}
        vals = list(res["games"].values())
        res["P1a_void"] = any(v["P1a"]["void"] for v in vals)
        res["P1a_pass"] = (not res["P1a_void"]) and all(v["P1a"]["pass"] for v in vals)
        res["P1a_fail_both"] = (not res["P1a_void"]) and not any(v["P1a"]["pass"] for v in vals)
        if res["P1a_void"]:
            res["P1a_outcome_text"] = P.OUTCOMES["p1a_void"]
        elif res["P1a_pass"]:
            res["P1a_outcome_text"] = P.OUTCOMES["p1a_pass"]
        elif res["P1a_fail_both"]:
            res["P1a_outcome_text"] = P.OUTCOMES["p1a_fail_both"]
        else:
            res["P1a_outcome_text"] = "P1-a passed in one game only: not shown in both games, 6 groups"
        res["trained_games"] = [g for g, v in res["games"].items() if v["P1b"]["pass"]]
    else:
        a1 = read_json(run.out / "analysis-part1.json") or {}
        eligible = [g for g in run.games() if (a1.get("games", {}).get(g, {}).get("P1b", {}).get("pass")
                                                or run.force_train())]
        held = [g for g in eligible if run.held(f"train:{g}")]
        trained = [g for g in eligible if run.complete(f"train:{g}")]
        for g in trained:
            units = [f"gocheck:{g}:{b}" for b in P.GOCHECK_BODIES]
            eps = _episodes(run, "gocheck", g, P.GOCHECK_BODIES)
            _consistency(run, units, f"train:{g}")
            res["games"][g] = part2_game(eps, run.groups(g, "gocheck"))
        res["learned_reflex_beyond_rule"] = any(v["all_three"] for v in res["games"].values())
        res["outcome"] = part2_verdict(res["games"], held, trained)
        res["outcome_text"] = P.OUTCOMES[res["outcome"]]
        res["training_held"] = held
        res["untrained_games"] = [g for g in run.games() if g not in trained]
        res["untrained_reason"] = {g: ("training held after repeated failures" if g in held else "failed P1-b")
                                   for g in res["untrained_games"]}
    path = run.out / f"analysis-part{part}.json"
    write_json(path, res)
    path.with_name(path.name + ".sha256").write_text(sha256_file(path) + "  " + path.name + "\n", encoding="utf-8")
    return res


# ====================================================================== the loop
class Loop:
    """Starts one worker at a time, yields to the other two supervisors, writes STOP to pause.
    ``read`` and ``start`` are injectable so the dry run and the tests drive the same code."""

    def __init__(self, run: Run, read: Callable[[set[int]], dict[str, Any]] | None = None,
                 start: Callable[[str], Any] | None = None, period_s: float = M.PERIOD_S,
                 log: Callable[[str], None] | None = None) -> None:
        self.run = run
        self.read = read or M.reading
        self.start = start or self._start_detached
        self.period_s = period_s
        self.state_path = run.out / "loop-state.json"
        self.stop_file = run.out / "STOP"
        self.sup_stop = run.out / "LOOP-STOP"
        self.job: dict[str, Any] | None = None
        t = time.time()
        # review P2-8: the others count as just seen at loop start, so the yields apply at once
        self.s: dict[str, Any] = {"streak": 0, "own_last_end": 0.0, "fleet_last_seen": t, "rounds_last_seen": t,
                                  "fails": {}}
        self._log = log

    def log(self, msg: str, kind: str | None = None) -> None:
        self.run.out.mkdir(parents=True, exist_ok=True)
        line = f"{now()} {msg}"
        with open(self.run.out / "loop.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
        if kind:
            with open(self.run.out / "loop-events.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": now(), "event": kind, "msg": msg}) + "\n")
        if self._log:
            self._log(line)

    def _start_detached(self, unit: str) -> Any:
        log = unit_dir(self.run.out, unit) / "job.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        py = sys.executable
        cmd = [py, "-B", str(M.SLOT_RUN), str(log), "--", py, "-B", "-m", "ufa.reflex.r1", "worker", "--unit", unit,
               "--out", str(self.run.out)]
        procs = M.processes()
        if not M.wsl_holder_running(procs):
            subprocess.Popen(["wsl.exe", "-d", "Ubuntu", "--exec", "tail", "-f", "/dev/null"], creationflags=FLAGS,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
            self.log("WSL session holder started", kind="holder_start")
            time.sleep(10)
        return subprocess.Popen(cmd, cwd=str(REPO), env=M.own_env(), creationflags=FLAGS, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)

    def analyse_when_ready(self) -> None:
        a1 = self.run.out / "analysis-part1.json"
        p1 = [u for u in self.run.units() if u.startswith("part1:")]
        if p1 and not a1.exists() and all(self.run.complete(u) for u in p1):
            analyse(self.run, "1")
            self.log("part 1 analysed", kind="analysed")
        p2 = [u for u in self.run.units() if not u.startswith("part1:")]
        a2 = self.run.out / "analysis-part2.json"
        if p2 and a1.exists() and not a2.exists() and not self.run.todo() and self.job is None:
            trained = [g for g in self.run.games() if self.run.complete(f"train:{g}")]
            if all(self.run.complete(f"gocheck:{g}:{b}") for g in trained for b in P.GOCHECK_BODIES):
                analyse(self.run, "2")
                self.log("part 2 analysed", kind="analysed")

    def poll(self) -> None:
        if self.job is None:
            return
        p = self.job["proc"]
        rc = p.poll() if hasattr(p, "poll") else p
        if rc is None:
            hb = read_json(unit_dir(self.run.out, self.job["unit"]) / "heartbeat.json", {}) or {}
            age = time.time() - max(float(hb.get("t") or 0.0), self.job["started"])
            if age > KILL_S:
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=M.NOWIN)
                self.log(f"KILLED {self.job['unit']} after {int(age)} s without a heartbeat; a game inside WSL may "
                         f"survive taskkill, check it by hand (review P2-9)", kind="kill")
            elif age > STALL_S and not self.job.get("stall"):
                self.job["stall"] = True
                (self.run.out / "STALL.flag").write_text(f"{now()} {self.job['unit']} {int(age)} s\n", encoding="utf-8")
                self.log(f"STALL {self.job['unit']}: no heartbeat for {int(age)} s", kind="stall")
            return
        u = self.job["unit"]
        self.log(f"{u} exited {rc}", kind="exit")
        if rc not in RETRY_EXITS:
            n = self.s["fails"][u] = self.s["fails"].get(u, 0) + 1
            if n >= MAX_ATTEMPTS or rc == EXIT_REFUSED:
                rec = self.run.unit(u)
                rec["status"] = "held"
                self.run.save_unit(u, rec)
                self.log(f"HELD {u}: exit {rc}, {n} failures", kind="held")
        if rc == EXIT_WAIT:
            self.log("AssaultCube waits for the auditor (audit C1): send ac-keys-for-auditor.json", kind="wait_auditor")
        self.job = None
        self.s["own_last_end"] = time.time()

    def reading(self) -> dict[str, Any]:
        own = {self.job["proc"].pid} if self.job and hasattr(self.job["proc"], "pid") else set()
        r = self.read(own)
        t = time.time()
        if r.get("mix_fleet") or not r.get("procs_ok"):
            self.s["fleet_last_seen"] = t
        if r.get("rounds_game") or not r.get("procs_ok"):
            self.s["rounds_last_seen"] = t
        todo = self.run.todo()
        r.update(own_running=self.job is not None, own_long=bool(self.job and self.job["unit"].startswith("train:")),
                 stop_file=self.stop_file.exists(), sup_stop=self.sup_stop.exists(), todo=todo,
                 next_long=bool(todo and todo[0].startswith("train:")),
                 fleet_idle_s=t - self.s["fleet_last_seen"], rounds_idle_s=t - self.s["rounds_last_seen"],
                 since_own_end_s=(t - self.s["own_last_end"]) if self.s["own_last_end"] else 1e9)
        return r

    def once(self) -> str:
        self.poll()
        self.analyse_when_ready()
        r = self.reading()
        a = M.decide(r, self.s)
        if a == "pause":
            self.stop_file.write_text(f"written by the R-1 loop at {now()}\n", encoding="utf-8")
            self.log("PAUSE: STOP file written, the worker stops at its next boundary", kind="pause")
        elif a == "clear_stop":
            self.stop_file.unlink(missing_ok=True)
            self.log("no worker runs, STOP file removed", kind="stop_cleared")
        elif a == "start":
            u = r["todo"][0]
            self.job = {"unit": u, "proc": self.start(u), "started": time.time()}
            self.log(f"START {u}", kind="start")
        write_json(self.state_path, {"at": now(), "action": a, "job": self.job and self.job["unit"],
                                     "todo": r["todo"][:5], "pid": os.getpid(),
                                     "reading": {k: r.get(k) for k in ("commit", "phys", "d_free", "mix_fleet",
                                                                       "mix_supervisor", "rounds_supervisor",
                                                                       "rounds_game", "foreign_slots", "foreign_games")}})
        return a

    def loop(self, max_iter: int | None = None) -> int:
        self.log(f"loop start pid {os.getpid()}, {len(self.run.units())} units", kind="loop_start")
        n = 0
        while True:
            a = self.once()
            if a in ("exit_requested", "done"):
                self.analyse_when_ready()
                self.log(f"EXIT: {a}", kind="exit")
                return 0
            n += 1
            if max_iter is not None and n >= max_iter:
                return 0
            time.sleep(self.period_s)


def detach(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    fh = open(out / "loop.out", "a", encoding="utf-8")
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    p = subprocess.Popen([sys.executable, "-B", "-m", "ufa.reflex.r1", "loop", "--out", str(out)], cwd=str(REPO),
                         env=M.own_env(), stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         creationflags=FLAGS, startupinfo=si, close_fds=True)
    time.sleep(3)
    print(json.dumps({"loop_pid": p.pid, "alive_after_3s": p.poll() is None}))
    return 0


# ====================================================================== worker entry
def busy_after_lock() -> str | None:
    """Review P2-8: after the slot is taken, look once more for another game job and back off."""
    procs = M.processes()
    if procs is None:
        return "the process list is unreadable"
    c = M.classify(procs, {os.getpid()}, M.slot_locks())
    for k in ("mix_fleet", "rounds_game", "foreign_games", "foreign_drivers", "foreign_slots"):
        if c.get(k):
            return f"another game job appeared ({k})"
    return None


def worker(run: Run, unit: str, log: Callable[[str], None] = print, train_steps: int | None = None) -> int:
    kind, game = unit.split(":")[:2]
    why = preflight(run, game)
    if why:
        log(f"refused: {why}")
        return EXIT_REFUSED
    if unit not in run.units():
        log(f"refused: {unit} is not a unit of this run")
        return EXIT_REFUSED
    ok, why = run.eligible(unit)
    if not ok:
        log(f"refused: {why}")
        return EXIT_WAIT if "auditor" in why else EXIT_REFUSED
    if not run.standin:
        why = busy_after_lock()
        if why:
            log(f"backing off: {why}")
            return EXIT_BUSY
    stop_file = run.out / "STOP"
    guard = (lambda: "STOP file" if stop_file.exists() else None) if run.standin else (lambda: M.worker_guard(stop_file))
    if kind == "train":
        return run_train_unit(run, unit, guard, log, steps=train_steps if run.standin else None)
    return run_eval_unit(run, unit, guard, log)


# ====================================================================== seeds
BLIND_PARTS = ("ufa/bugs", "/bugs/", "fps-slr/adapters/work", "coach-v3-auditor", "thesis-env-eval-round0", "/.git")


def verify_seeds(roots: list[Path], out: Path | None = None, *, steward: bool = False) -> dict[str, Any]:
    """Every planned R-1 number AND every smoke number searched as a whole number in every text file
    and file name under ``roots`` by the rounds' own search (``ufa.coach.rounds.seeds.search``), its
    number pattern widened to 366000 to 369999 and 3,660,000 to 3,699,999. Without ``steward`` the
    walk stays OUT of the blinded folders (``BLIND_PARTS``); the build side runs it so. ``steward``
    walks everything and is for the steward or the auditor only (review P1-5, audit C4)."""
    import re
    from ..coach.rounds import seeds as S
    planned = dict(P.planned_numbers())
    for n, w in P.smoke_numbers().items():
        planned.setdefault(n, []).extend(w)

    def walk(rs):
        for root in rs:
            for dp, dn, fn in os.walk(root):
                low = dp.replace("\\", "/").lower() + "/"
                if not steward:
                    dn[:] = [d for d in dn if d.lower() not in S.SKIP_DIRS and d.lower() != "bugs"
                             and not any(b in (low + d.lower() + "/") for b in BLIND_PARTS)]
                    if any(b in low for b in BLIND_PARTS):
                        continue
                else:
                    dn[:] = [d for d in dn if d.lower() not in S.SKIP_DIRS]
                for f in fn:
                    yield Path(dp) / f
    old_num, old_iter = S.NUM, S._iter_files
    S.NUM = re.compile(rb"(?<![0-9.])(36[6-9][0-9]{3,4})(?![0-9])")
    S._iter_files = walk
    try:
        allowed = [REPO / "ufa" / "reflex", REPO / "ufa" / "tests", REPO / "docs" / "fps-expansion" / "reflex-explore"]
        res = S.search(planned, [r for r in roots if r.exists()], allowed)
    finally:
        S.NUM, S._iter_files = old_num, old_iter
    cls = S.classify(res["hits"])
    out_d = {"written": now(), "roots": [str(r) for r in roots], "steward_walk": steward, "planned": len(planned),
             "band": [P.BAND_BASE, P.BAND_TOP], "smoke_base": P.SMOKE_BASE, "stats": res["stats"],
             "allowed_files_with_hits": res["allowed_files_with_hits"],
             "structured_hits": cls["structured"], "seed_word_hits": cls["seed_word"],
             "wide_spans": len(cls["wide_spans"]), "other_text_hits": cls["other_total"],
             "clean": not cls["structured"] and not cls["seed_word"],
             "not_searched": None if steward else "the blinded folders " + ", ".join(BLIND_PARTS),
             "adapter_seed_reductions": {g: S.adapter_reductions(g, REPO / "ufa" / "adapters") for g in P.GAMES}}
    if out:
        write_json(out, out_d)
    return out_d


# ====================================================================== smoke
class _SmokeRun:
    """Just what ``make_env`` needs."""

    def __init__(self, standin: bool) -> None:
        self.standin = standin

    def launch_config(self, game: str) -> dict[str, Any]:
        return {} if self.standin else dict(P.GAMES[game]["launch_config"])


def smoke(game: str, out: Path, *, standin: bool = False, log: Callable[[str], None] = print) -> dict[str, Any]:
    """Review P1-6: no training run, a few hundred steps per body, on the SMOKE band, never analysed
    and never reported as a result. Proves the launch, that helper 2.0 applies a non zero lead in the
    live observation shape, that the debounce is active where the plan says and absent where it says,
    that observation keys pass the audit C1 guard, two training rollouts with a stop and a resume,
    and a clean shutdown. Writes ``smoke-report.json`` with every check; passes only if all do."""
    import tempfile

    import torch

    from .bodies import BODIES, make_arm
    from .debounce import DEBOUNCE, OFF, KeyDebounce
    from .obs_guard import ObsGuard, load_ac_allowlist
    from .track import HP, RECIPE_ID, SIZES, Net, Runner, StopRequested, TrackBody, initial_logit_bias, train
    from ..pilot.shared import scales_from_caps
    out = Path(out)
    why = root_problem(out, True)
    if why:
        raise SystemExit(f"refused: {why}")
    if _norm(out) == _norm(P.RUN_ROOT):
        raise SystemExit("refused: smoke never writes into the R-1 run root")
    if not standin and game not in P.GAMES:
        raise SystemExit(f"refused: {game} is not an R-1 game")
    g = "_r1_standin" if standin else game
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: Any, detail: Any = None, warn: bool = False) -> None:
        checks.append({"check": name, "ok": bool(ok), "warning_only": warn, "detail": detail})
        log(f"{'PASS' if ok else ('WARN' if warn else 'FAIL')} {name} {'' if detail is None else detail}")
    if not standin:
        r = M.reading(set())
        others = {k: r.get(k) for k in ("mix_fleet", "rounds_game", "foreign_games", "foreign_drivers", "foreign_slots")}
        check("no other game job runs", r.get("procs_ok") and not any(others.values()), others)
        check("commit headroom at least 13 GiB", (r.get("commit") or 0) >= M.START_COMMIT, r.get("commit"))
        check("WSL session holder runs", M.wsl_holder_running(M.processes()))
        check("slot folder exists", M.LOCKS.exists(), str(M.LOCKS))
        check("supervisors' state", True, {k: r.get(k) for k in ("mix_supervisor", "rounds_supervisor", "mix_flag")},
              warn=True)
        if not all(c["ok"] or c["warning_only"] for c in checks):
            rep = {"game": game, "checks": checks, "passed": False, "written": now()}
            write_json(out / "smoke-report.json", rep)
            return rep
    base = P.smoke_base(game) if not standin else P.SMOKE_BASE + 90
    run = _SmokeRun(standin)
    ck = Path(tempfile.mkdtemp(prefix="r1-smoke-ckpt-")) / "throwaway.pt"
    net = Net(208, SIZES, initial_logit_bias())
    sd = {k: v.clone() for k, v in net.state_dict().items()}
    torch.save({"seed": 0, "sizes": SIZES, "steps": 0, "updates": 0, "net": sd, "opt": {}, "hist": [], "init": sd,
                "recipe": RECIPE_ID, "hp": HP, "target_steps": 0, "next_episode": 0}, ck)
    plan = {"1.0": ("holdaim", "h8blind", "h8blind_raw", "track_untrained"), "2.0": ("coach_lead3",)}
    ac_record = (not standin) and game == "assaultcube" and load_ac_allowlist() is None
    for ver, bodies in plan.items():
        layer = make_env(run, g, ver, P.launch_seed(base))
        og = ObsGuard(g, record_only=ac_record)
        caps = layer.capabilities()
        check(f"[{ver}] layer active", caps["humanlike_layer"]["active"])
        check(f"[{ver}] fire_release as the adapter declares",
              layer.macro.fire_release == bool(caps.get("fire_release")), caps.get("fire_release"))
        for i, b in enumerate(bodies):
            arm = make_arm(b, caps, base, ckpt=ck if BODIES[b].needs_ckpt else None)
            want = BODIES[b].debounce
            check(f"[{ver}] {b} carries the planned debounce", arm.debounce.spec is want, want.label)
            sp = out / "streams" / f"{ver}_{b}.jsonl.gz"
            eps = []
            for k in range(P.SMOKE_EPISODES):
                spk = sp.with_name(f"{ver}_{b}_e{k}.jsonl.gz")
                eps.append(play_episode(layer, arm, g, "smoke", base + i, k, P.episode_seed(base + i, k),
                                        P.SMOKE_STEPS, spk, "SMOKE, NOT A RESULT", guard=og))
            dc = {kk: sum(e["debounce"][kk] for e in eps) for kk in eps[0]["debounce"]}
            if want is OFF:
                check(f"[{ver}] {b}: debounce counters all zero", all(v == 0 for v in dc.values()), dc)
            elif b == "h8blind":
                check(f"[{ver}] {b}: debounce suppresses presses", dc.get("switch_suppressed", 0) > 0, dc)
            else:
                check(f"[{ver}] {b}: debounce counting", dc.get("steps", 0) > 0, dc)
            with gzip.open(sp.with_name(f"{ver}_{b}_e0.jsonl.gz"), "rt", encoding="utf-8") as fh:
                rows = [json.loads(x) for x in fh][1:]
            obs = [rr["obs"] for rr in rows]
            check(f"[{ver}] {b}: perceived is a list", all(isinstance(o.get("perceived"), list) for o in obs))
            ts = [o.get("game_time_s") for o in obs if isinstance(o.get("game_time_s"), (int, float))]
            d = sorted(b2 - a2 for a2, b2 in zip(ts, ts[1:]))
            med = d[len(d) // 2] if d else None
            check(f"[{ver}] {b}: game_time_s rises one control step per step",
                  med is not None and abs(med - 1 / 7.5) < 0.02, med)
            ev = [e for o in obs for e in (o.get("events") or [])]
            for t in ("hit", "weapon_fired"):
                have = [e for e in ev if e.get("type") == t]
                check(f"[{ver}] {b}: {t} events seen, each with an amount",
                      bool(have) and all("amount" in e for e in have), len(have), warn=True)
            if b == "coach_lead3":
                la = sum(e["macro"].get("lead_applied", 0) for e in eps)
                at = sum(e["macro"].get("aim_with_target", 0) for e in eps)
                check("[2.0] coach_lead3 applied a non zero lead on a moving target", la > 0,
                      {"lead_applied": la, "aim_with_target": at})
        cnt = layer.counters
        check(f"[{ver}] no yaw or look violations",
              cnt.get("yaw_violations", 0) == 0 and cnt.get("look_violations", 0) == 0,
              {k: cnt.get(k) for k in ("yaw_violations", "look_violations", "max_realised_look_deg")})
        check(f"[{ver}] largest realised look at or under 53.83 deg", cnt.get("max_realised_look_deg", 0) <= 53.83,
              cnt.get("max_realised_look_deg"))
        try:
            layer.close()
            check(f"[{ver}] clean shutdown", True)
        except Exception as e:                                            # noqa: BLE001
            check(f"[{ver}] clean shutdown", False, repr(e))
        write_json(out / f"obs-keys-{ver}.json", og.record())
    # two training rollouts: one, a stop request, then the resume to the second
    layer = make_env(run, g, "1.0", P.launch_seed(base + 20))
    caps = layer.capabilities()
    sc = scales_from_caps(caps)
    seeds: list[int] = []
    nxt = [0]

    def seed_of(k: int) -> int:                 # the worker's rule: the next index is persisted, never reused
        s = P.episode_seed(base + 20 + k // 9, k % 9)
        seeds.append(s)
        nxt[0] = k + 1
        return s
    ckt = out / "smoke-train.pt"
    ckt.unlink(missing_ok=True)
    t0 = time.time()
    deb = KeyDebounce(DEBOUNCE)

    def runner(start: int) -> Any:
        return Runner(layer, TrackBody(caps, deb, sc["pos_scale"], sc["vel_scale"]), deb, seed_of, start)
    st = train(runner(0), P.TRAIN_SEED, HP["rollout"], ckt, log=log)
    try:
        train(runner(max(st["next_episode"], nxt[0])), P.TRAIN_SEED, 2 * HP["rollout"], ckt, log=log,
              should_stop=lambda: "STOP file")
        check("a stop request stops training at a rollout boundary", False)
    except StopRequested:
        check("a stop request stops training at a rollout boundary", True)
    st2 = train(runner(max(st["next_episode"], nxt[0])), P.TRAIN_SEED, 2 * HP["rollout"], ckt, log=log)
    rate = 2 * HP["rollout"] / max(time.time() - t0, 1e-6)
    check("training resumed to two rollouts", st2["steps"] == 2 * HP["rollout"], st2["steps"])
    check("no training episode seed repeats", len(seeds) == len(set(seeds)), len(seeds))
    check("training steps per second (compare with R1-READY section 5)", True, round(rate, 1), warn=True)
    layer.close()
    passed = all(c["ok"] or c["warning_only"] for c in checks)
    rep = {"game": game, "standin": standin, "label": "SMOKE, NOT A RESULT", "band_base": base, "checks": checks,
           "passed": passed, "written": now(), "files_sha256_lf": files_hashes()}
    write_json(out / "smoke-report.json", rep)
    return rep


# ====================================================================== dry run
def dry_run(out: Path, train_steps: int = 8192, log: Callable[[str], None] = print) -> dict[str, Any]:
    """The whole harness, end to end, against the stand in. Everything written is labelled
    STAND-IN, NOT A RESULT."""
    from .standin import LABEL
    run = Run(out, standin=True)
    init_run(out, "DRY-RUN (no student ruling needed: no game)", "all", standin=True, force_train=True, note=LABEL)
    m = read_json(run.manifest_path)
    m["train_steps"] = int(train_steps)
    write_json(run.manifest_path, m)

    def free(_own: set[int]) -> dict[str, Any]:
        return {"commit": 64 * M.GiB, "phys": 32 * M.GiB, "d_free": 500 * M.GiB, "procs_ok": True, "mix_flag": True,
                "mix_fleet": [], "mix_supervisor": False, "rounds_supervisor": False, "rounds_game": [],
                "foreign_games": [], "foreign_drivers": [], "foreign_slots": []}

    def start_inline(unit: str) -> int:
        return worker(run, unit, log=lambda s: None, train_steps=train_steps)
    lp = Loop(run, read=free, start=start_inline, period_s=0.0, log=log)
    lp.loop(max_iter=600)
    return {"part1": read_json(out / "analysis-part1.json"), "part2": read_json(out / "analysis-part2.json"),
            "label": LABEL}


# ====================================================================== status
def status(run: Run) -> dict[str, Any]:
    out = {"manifest": bool(read_json(run.manifest_path)), "units": {}, "todo": run.todo()[:8],
           "loop": read_json(run.out / "loop-state.json")}
    for u in run.units():
        rec = run.unit(u)
        out["units"][u] = {"status": rec.get("status", "todo"), "episodes": len(rec.get("episodes") or []),
                           "expected": len(run.expected_episodes(u)), "eligible": run.eligible(u)[1] or "yes"}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.reflex.r1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    sub.add_parser("pin")
    v = sub.add_parser("verify-seeds")
    v.add_argument("--roots", nargs="+", default=[str(REPO), "D:/fps-slr"])
    v.add_argument("--write", default=None)
    v.add_argument("--steward", action="store_true", help="walk the blinded folders too (steward or auditor only)")
    for name in ("init", "extend", "launch", "loop", "worker", "analyse", "status"):
        sp = sub.add_parser(name)
        sp.add_argument("--out", default=str(DEFAULT_OUT))
        if name in ("init", "extend"):
            sp.add_argument("--ruling", required=True)
        if name == "init":
            sp.add_argument("--part", choices=("1", "2", "all"), default="all")
            sp.add_argument("--note", default="")
        if name == "extend":
            sp.add_argument("--part", choices=("1", "2"), required=True)
        if name == "launch":
            sp.add_argument("--detach", action="store_true")
        if name == "worker":
            sp.add_argument("--unit", required=True)
        if name == "analyse":
            sp.add_argument("--part", choices=("1", "2"), required=True)
    sm = sub.add_parser("smoke")
    sm.add_argument("--game", required=True)
    sm.add_argument("--out", required=True)
    sm.add_argument("--standin", action="store_true")
    d = sub.add_parser("dry-run")
    d.add_argument("--out", required=True)
    d.add_argument("--train-steps", type=int, default=8192)
    a = ap.parse_args(argv)
    if a.cmd == "plan":
        print(json.dumps(P.plan_dict(), indent=1, default=str)[:20000])
        return 0
    if a.cmd == "pin":
        print(json.dumps(write_pin(), indent=1))
        return 0
    if a.cmd == "verify-seeds":
        r = verify_seeds([Path(x) for x in a.roots], Path(a.write) if a.write else None, steward=a.steward)
        print(json.dumps({k: r[k] for k in ("clean", "planned", "stats", "wide_spans", "other_text_hits")}, indent=1))
        print(f"structured {len(r['structured_hits'])}, seed word {len(r['seed_word_hits'])}")
        return 0 if r["clean"] else 2
    if a.cmd == "smoke":
        return 0 if smoke(a.game, Path(a.out), standin=a.standin)["passed"] else 2
    if a.cmd == "dry-run":
        r = dry_run(Path(a.out), a.train_steps)
        print(json.dumps({"label": r["label"], "part1_P1a_pass": (r["part1"] or {}).get("P1a_pass"),
                          "part2_outcome": (r["part2"] or {}).get("outcome")}, indent=1))
        return 0
    out = Path(a.out)
    run = Run(out, standin=bool((read_json(out / "manifest.json", {}) or {}).get("standin")))
    if a.cmd == "init":
        print(json.dumps({k: v for k, v in init_run(out, a.ruling, a.part, note=a.note).items() if k != "plan"},
                         indent=1, default=str))
        return 0
    if a.cmd == "extend":
        print(json.dumps({k: v for k, v in extend_run(out, a.ruling, a.part).items() if k != "plan"}, indent=1,
                         default=str))
        return 0
    if a.cmd == "launch":
        if read_json(run.manifest_path) is None:
            raise SystemExit("refused: run init --ruling ROW first")
        return detach(out) if a.detach else Loop(run).loop()
    if a.cmd == "loop":
        return Loop(run).loop()
    if a.cmd == "worker":
        def lg(s: str) -> None:
            print(f"{now()} {s}", flush=True)
        return worker(run, a.unit, log=lg)
    if a.cmd == "analyse":
        print(json.dumps(analyse(run, a.part), indent=1, default=str)[:20000])
        return 0
    if a.cmd == "status":
        print(json.dumps(status(run), indent=1, default=str))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
