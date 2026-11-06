"""Option D (TRAINING-PLAN.md sections 4 and 5): ONE PPO policy trained across several games in
turn through the UFA contract, then fine tuned briefly on each game.

    python -m ufa.pilot.shared train    --root R --games a b c --seed S --steps N --turn-steps T --max-wall-s W
    python -m ufa.pilot.shared finetune --root R --parent CKPT --game g --seed S --steps N --max-wall-s W
    python -m ufa.pilot.shared launch   train|finetune ...same arguments...   (detaches, prints the pid)
    python -m ufa.pilot.shared status   --root R

Every budget (steps, steps per turn, seeds, wall guard) is a REQUIRED argument with no
default: they are the student's choices (docs/fps-expansion/OPTION-D-PRETEST-PROPOSAL.md),
not this module's. Nothing here launches a game on import.

WHAT IS SHARED.  The network, optimiser and PPO hyperparameters of ``ufa.pilot.ppo`` (the
Stage 3 pilot settings), unchanged. The action head is the contract's own factored
Discrete(9600), identical for every game, and the observation is ``ufa.env.vectorise``.

REWARD (``shared_reward``).  The study defined reward of TRAINING-PLAN section 4 option B,
built only from contract events and the same in every game: +0.01 per point of
``damage_dealt`` whose source is the agent, +1 per ``kill`` whose source is the agent, -1 per
``death`` of the agent. A target that is the agent itself, or an event the adapter marks as
friendly, team or self damage, earns nothing. Unlike ``ufa.env.default_reward`` (the per-game
pilot's reward) it has no damage taken term and it checks the source of ``damage_dealt``.

POSITION SCALING (``scales_from_caps``).  Positions are divided by 50 metres and velocities
by 10 metres per second, the existing env defaults read as metres. A game that reports
``units`` = "m" uses them as they are. A game that reports ``units`` = "game_units" multiplies
both by its ``units_per_m``. A game in game units with no ``units_per_m`` is REFUSED unless an
explicit override is given and recorded; no scale is guessed.

TURNS.  Games are trained one at a time (one game process per agent, brief rule 6), in the
given order, ``turn_steps`` steps per turn, cycling until the total. A turn is a whole number
of rollouts, so no rollout mixes two games. The env is closed at the end of each turn, and
the episode in progress at that moment is cut (its partial return is not counted).

RESUMABLE.  ``resume.pt`` carries everything ``ufa.pilot.ppo.Trainer`` carries plus the turn
index, the counters at the start of the turn and the per game totals, so a restart continues
the same game's turn. The game itself is relaunched, not restored (as in the pilot). A lost
host gets the pilot's relaunch retry (waits 30, 60, 120 s), and so does a failed first launch
of a turn.

FINE TUNE (``FineTuner``, ``fine_tune``).  Loads the weights of a shared checkpoint, starts a
fresh optimiser, and trains on one game with the same reward and that game's scale. Its step
counter starts at 0, and the parent checkpoint's path, sha256 and step count are stored in
every state and checkpoint it writes. A resume refuses a different parent. Only the
``neural`` fine tune (weight 0) is built here. The learned weight head fine tune of option D's
``arbitrated`` arm needs the coach in the loop and is NOT built.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .ppo import Trainer

REF_POS_M = 50.0               # ufa.env.vectorise default pos_scale, read as metres
REF_VEL_M_S = 10.0             # ufa.env.vectorise default vel_scale, read as metres per second
REWARD_NAME = "ufa.pilot.shared.shared_reward"
SCALING_RULE = ("pos / (50 m x f), vel / (10 m/s x f), f = 1 when capabilities()['units'] is 'm', "
                "f = capabilities()['units_per_m'] when it is 'game_units'")
KIND_SHARED, KIND_FINETUNE = "option_d_shared", "option_d_finetune"
REPO = Path(__file__).resolve().parents[2]
PY = REPO / "bridges" / "piqueserver" / ".venv" / "Scripts" / "python.exe"
FROZEN_ROOTS = (Path(r"D:\fps-slr\pilot"),)     # the per-game pilot's root; never written here


# =================================================================== scaling and reward

def scales_from_caps(caps: Mapping[str, Any], units_per_m_override: float | None = None) -> dict[str, Any]:
    """Position and velocity scales for ``vectorise`` from a game's capabilities."""
    units, upm = caps.get("units"), caps.get("units_per_m")
    if units == "m":
        if units_per_m_override is not None:
            raise ValueError("units are metres; an override has nothing to replace")
        f, basis = 1.0, "units 'm'"
    elif units == "game_units":
        if upm is not None and units_per_m_override is not None:
            raise ValueError(f"the game reports units_per_m {upm}; an override would replace a reported value")
        if upm is None:
            if units_per_m_override is None:
                raise ValueError("game units with no units_per_m: give an explicit override (a choice to record)")
            upm, basis = units_per_m_override, "game units, units_per_m OVERRIDE"
        else:
            basis = "game units, reported units_per_m"
        f = float(upm)
        if not f > 0:
            raise ValueError(f"units_per_m must be positive, got {upm}")
    else:
        raise ValueError(f"unknown units {units!r}")
    return {"pos_scale": REF_POS_M * f, "vel_scale": REF_VEL_M_S * f, "units": units,
            "units_per_m": None if units == "m" else f, "basis": basis, "rule": SCALING_RULE}


def _excluded(e: Mapping[str, Any]) -> bool:
    """Friendly, team or self credit, as the adapters mark it."""
    if e.get("target") == "self":
        return True
    d = e.get("detail")
    if not isinstance(d, dict):
        return False
    if d.get("friendly") or d.get("team_hit") or d.get("team_kill") or d.get("self") is True:
        return True
    return d.get("kind") not in (None, "enemy")


def shared_reward(prev: Mapping[str, Any] | None, obs: Mapping[str, Any]) -> float:
    """+0.01 per agent damage point dealt, +1 per agent kill, -1 per agent death."""
    r = 0.0
    for e in obs.get("events", []):
        t = e.get("type")
        if t == "damage_dealt" and e.get("source") == "self" and not _excluded(e):
            try:
                r += 0.01 * float(e.get("amount") or 0.0)
            except (TypeError, ValueError):
                pass
        elif t == "kill" and e.get("source") == "self" and not _excluded(e):
            r += 1.0
        elif t == "death" and e.get("target") in ("self", None):
            r -= 1.0
    return r


# =================================================================== env

def _scaled_env_class():
    from ..env import UfaEnv, vectorise

    class ScaledUfaEnv(UfaEnv):
        """``UfaEnv`` with a velocity scale as well (the base env fixes it at 10)."""

        def __init__(self, adapter: Any, *, vel_scale: float = REF_VEL_M_S, **kw: Any) -> None:
            super().__init__(adapter, **kw)
            self.vel_scale = float(vel_scale)

        def _vec(self, obs: Mapping[str, Any]):
            up = self.use_perceived if self.use_perceived is not None else obs.get("perceived") is not None
            return vectorise(obs, pos_scale=self.pos_scale, vel_scale=self.vel_scale, use_perceived=bool(up))
    return ScaledUfaEnv


def make_shared_env_factory(game: str, *, max_steps: int, launch_config: Mapping[str, Any] | None = None,
                            units_per_m_override: float | None = None,
                            adapter_cls: Any = None) -> Callable[[int], Any]:
    """``launch_seed -> env`` for one game, human-like layer on, shared reward, the game's own
    scale. The adapter is constructed once (not launched) to read its capabilities; the
    factory carries them as ``.scales``."""
    from ..humanlike import HumanLikeLayer
    if adapter_cls is None:
        from ..registry import load_adapter_class
        adapter_cls = load_adapter_class(str(REPO / "ufa" / "adapters" / game / "adapter.py"))
    scales = scales_from_caps(adapter_cls().capabilities(), units_per_m_override)
    Env = _scaled_env_class()

    def make(launch_seed: int) -> Any:
        return Env(HumanLikeLayer(adapter_cls(), aim_seed=launch_seed), config=dict(launch_config or {}),
                   max_steps=max_steps, launch_seed=launch_seed, reward_fn=shared_reward,
                   pos_scale=scales["pos_scale"], vel_scale=scales["vel_scale"])
    make.scales = scales            # type: ignore[attr-defined]
    make.game = game                # type: ignore[attr-defined]
    return make


# =================================================================== trainers

def _counters(tr: Any) -> dict[str, int]:
    return {"steps": tr.steps, "episodes": tr.episodes, "relaunches": tr.relaunches}


class SharedTrainer(Trainer):
    """PPO on several games in turn with one network. ``factories`` maps game -> factory."""

    def __init__(self, factories: Mapping[str, Callable[[int], Any]], order: Sequence[str], out_dir: Path,
                 seed: int, *, turn_steps: int, hparams: Mapping[str, Any] | None = None,
                 log: Callable[[str], None] = print,
                 memory_gate: Callable[[], dict[str, Any]] | None = None) -> None:
        order = list(order)
        if not order or len(set(order)) != len(order):
            raise ValueError(f"order must name each game once: {order}")
        missing = [g for g in order if g not in factories]
        if missing:
            raise ValueError(f"no factory for {missing}")
        super().__init__(factories[order[0]], out_dir, seed, dict(hparams or {}), log)
        if int(turn_steps) <= 0 or int(turn_steps) % self.hp["rollout"]:
            raise ValueError(f"turn_steps {turn_steps} must be a positive whole number of rollouts "
                             f"({self.hp['rollout']})")
        self.factories, self.order, self.turn_steps = dict(factories), order, int(turn_steps)
        self.reward_name = REWARD_NAME
        self.retry_first_launch = True
        self.memory_gate = memory_gate
        self.turn = 0
        self.turn_start = _counters(self)
        self.per_game = {g: {"steps": 0, "episodes": 0, "relaunches": 0, "turns": 0} for g in order}
        self.turns: list[dict[str, Any]] = []
        self.scales = {g: getattr(f, "scales", None) for g, f in self.factories.items()}

    def game_of_turn(self, turn: int | None = None) -> str:
        return self.order[(self.turn if turn is None else turn) % len(self.order)]

    def _launch_seed(self) -> int:
        return self.seed + 100_000 + self.turn

    def _shared_meta(self) -> dict[str, Any]:
        return {"order": self.order, "turn_steps": self.turn_steps, "turn": self.turn,
                "turn_start": dict(self.turn_start), "per_game": self.per_game, "turns": self.turns,
                "reward": REWARD_NAME, "scaling": SCALING_RULE, "scales": self.scales}

    def state(self) -> dict[str, Any]:
        st = super().state()
        st["shared"] = self._shared_meta()
        return st

    def ckpt_extra(self) -> dict[str, Any]:
        return {"shared": self._shared_meta()}

    def load(self, path: Path) -> None:
        import torch
        st = torch.load(path, weights_only=False)
        sh = st.get("shared")
        if not sh:
            raise ValueError(f"{path} is not a shared trainer state")
        if sh["order"] != self.order or sh["turn_steps"] != self.turn_steps:
            raise ValueError(f"{path}: order or turn_steps differ from this run "
                             f"({sh['order']}, {sh['turn_steps']} against {self.order}, {self.turn_steps})")
        super().load(path)
        self.turn, self.turn_start = int(sh["turn"]), dict(sh["turn_start"])
        self.per_game, self.turns = sh["per_game"], list(sh["turns"])

    def per_game_totals(self) -> dict[str, dict[str, int]]:
        """Per game counters including the unfinished part of the current turn."""
        out = {g: dict(v) for g, v in self.per_game.items()}
        cur = out[self.game_of_turn()]
        for k in ("steps", "episodes", "relaunches"):
            cur[k] += getattr(self, k) - self.turn_start[k]
        return out

    def train(self, total_steps: int, max_wall_s: float,
              progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        from .ppo import file_sha256
        t0 = time.time()
        stop = "budget reached"
        while self.steps < total_steps:
            if time.time() - t0 >= max_wall_s:
                stop = "wall clock guard"
                break
            if self.memory_gate is not None:
                mem = self.memory_gate()
                if not mem.get("passed"):
                    stop = f"memory gate failed: {mem}"
                    break
            g = self.game_of_turn()
            target = min(total_steps, self.turn_start["steps"] + self.turn_steps)
            self.make_env, self.env = self.factories[g], None
            self.log(f"turn {self.turn} {g}: steps {self.steps} -> {target}, launch seed {self._launch_seed()}")

            def prog(rec: dict[str, Any], g: str = g) -> None:
                rec["game"], rec["turn"] = g, self.turn
                if progress:
                    progress(rec)
            reason = self._run(target, max_wall_s, prog, t0)
            if self.steps >= self.turn_start["steps"] + self.turn_steps:      # the turn is complete
                pg = self.per_game[g]
                for k in ("steps", "episodes", "relaunches"):
                    pg[k] += getattr(self, k) - self.turn_start[k]
                pg["turns"] += 1
                self.turns.append({"turn": self.turn, "game": g, "launch_seed": self._launch_seed(),
                                   "start_steps": self.turn_start["steps"], "end_steps": self.steps,
                                   "ended": time.strftime("%Y-%m-%d %H:%M:%S")})
                self.turn += 1
                self.turn_start = _counters(self)
                self.save()
            if reason != "budget reached":
                stop = reason
                break
        ck = self.save(final=True)
        return {"stop_reason": stop, "steps": self.steps, "updates": self.updates, "episodes": self.episodes,
                "relaunches": self.relaunches, "turns_completed": self.turn, "per_game": self.per_game_totals(),
                "wall_s": round(time.time() - t0, 1), "final_checkpoint": str(ck),
                "final_checkpoint_sha256": file_sha256(ck), "reward": self.reward_name}


class FineTuner(Trainer):
    """PPO on one game starting from a shared checkpoint's weights (fresh optimiser)."""

    def __init__(self, parent_ckpt: Path, make_env: Callable[[int], Any], out_dir: Path, seed: int, *,
                 game: str, hparams: Mapping[str, Any] | None = None,
                 log: Callable[[str], None] = print) -> None:
        import torch
        from .ppo import FIELDS, SIZES, file_sha256
        from ..env import OBS_DIM
        parent = torch.load(Path(parent_ckpt), weights_only=False)
        if list(parent.get("fields", [])) != FIELDS or list(parent.get("sizes", [])) != SIZES \
                or parent.get("obs_dim") != OBS_DIM:
            raise ValueError(f"{parent_ckpt}: layout differs from this contract")
        hp = {**parent["hparams"], **dict(hparams or {})}
        if hp["hidden"] != parent["hparams"]["hidden"]:
            raise ValueError("hidden width must match the parent")
        super().__init__(make_env, out_dir, seed, hp, log)
        self.net.load_state_dict(parent["net"])
        self.reward_name = REWARD_NAME
        self.retry_first_launch = True
        self.game = game
        self.scales = getattr(make_env, "scales", None)
        self.parent = {"path": str(parent_ckpt), "sha256": file_sha256(Path(parent_ckpt)),
                       "steps": parent.get("steps"), "seed": parent.get("seed"),
                       "shared": bool(parent.get("shared"))}

    def _meta(self) -> dict[str, Any]:
        return {"game": self.game, "parent": self.parent, "reward": REWARD_NAME, "scales": self.scales,
                "optimiser": "fresh Adam at fine tune start"}

    def state(self) -> dict[str, Any]:
        st = super().state()
        st["fine_tune"] = self._meta()
        return st

    def ckpt_extra(self) -> dict[str, Any]:
        return {"fine_tune": self._meta()}

    def load(self, path: Path) -> None:
        import torch
        st = torch.load(path, weights_only=False)
        ft = st.get("fine_tune") or {}
        if (ft.get("parent") or {}).get("sha256") != self.parent["sha256"] or ft.get("game") != self.game:
            raise ValueError(f"{path} belongs to another parent or game")
        super().load(path)


# =================================================================== runner and CLI

def _write(p: Path, obj: Any) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, p)


def _check_root(root: Path, kind: str, args: dict[str, Any]) -> dict[str, Any]:
    """Refuse the per-game pilot's root, another kind's manifest, or changed arguments."""
    r = root.resolve()
    for fr in FROZEN_ROOTS:
        try:
            if r == fr.resolve():
                raise SystemExit(f"refused: {root} is the per-game pilot root and is not written by option D")
        except OSError:
            pass
    p = root / "manifest.json"
    if p.exists():
        m = json.loads(p.read_text(encoding="utf-8"))
        if m.get("kind") != kind:
            raise SystemExit(f"refused: {p} is not a {kind} manifest")
        if m.get("args") != args:
            raise SystemExit(f"refused: arguments differ from the recorded run ({m.get('args')}); "
                             "a budget is never re-chosen after training began")
        return m
    return {"kind": kind, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "args": args, "runner": {}}


def _parse_overrides(items: Sequence[str] | None) -> dict[str, float]:
    out: dict[str, float] = {}
    for it in items or []:
        g, _, v = it.partition("=")
        out[g] = float(v)
    return out


def _runner(root: Path, kind: str, args: dict[str, Any], body: Callable[[dict[str, Any], Callable[[str], None]], dict]) -> int:
    import torch
    torch.set_num_threads(2)
    root.mkdir(parents=True, exist_ok=True)
    m = _check_root(root, kind, args)
    logf = open(root / "run.log", "a", encoding="utf-8")

    def log(msg: str) -> None:
        logf.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
        logf.flush()
    m["runner"] = {"pid": os.getpid(), "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "python": sys.executable, "status": "running"}
    _write(root / "manifest.json", m)
    try:
        res = body(m, log)
        m["result"] = res
        m["runner"]["status"] = "finished"
        log(f"done {json.dumps(res, default=str)}")
    except BaseException as e:
        import traceback
        m["runner"]["status"] = f"stopped: {type(e).__name__}: {e}"
        (root / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        log(f"STOPPED {type(e).__name__}: {e}")
        raise
    finally:
        m["runner"]["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _write(root / "manifest.json", m)
        logf.close()
    return 0


def run_shared(a: argparse.Namespace) -> int:
    from .memcheck import wait_for_memory
    from .ppo import HPARAMS
    root = Path(a.root)
    ov = _parse_overrides(a.units_per_m_override)
    args = {"games": list(a.games), "seed": a.seed, "steps": a.steps, "turn_steps": a.turn_steps,
            "max_wall_s": a.max_wall_s, "units_per_m_override": ov}

    def body(m: dict[str, Any], log: Callable[[str], None]) -> dict[str, Any]:
        facs = {g: make_shared_env_factory(g, max_steps=HPARAMS["ep_len"], units_per_m_override=ov.get(g))
                for g in a.games}
        m["scales"] = {g: f.scales for g, f in facs.items()}           # type: ignore[attr-defined]

        def gate() -> dict[str, Any]:
            r = wait_for_memory(log=log)
            m.setdefault("memory_checks", []).append(r)
            return r
        tr = SharedTrainer(facs, a.games, root, a.seed, turn_steps=a.turn_steps, log=log, memory_gate=gate)
        if (root / "resume.pt").exists():
            tr.load(root / "resume.pt")
            m.setdefault("resumed_at_steps", []).append(tr.steps)
            log(f"resumed at {tr.steps} steps, turn {tr.turn}")

        def progress(rec: dict[str, Any]) -> None:
            m["progress"] = rec
            if rec["updates"] % 10 == 0:
                _write(root / "manifest.json", m)
                log(json.dumps(rec))
        return tr.train(a.steps, a.max_wall_s, progress)
    return _runner(root, KIND_SHARED, args, body)


def run_finetune(a: argparse.Namespace) -> int:
    from .memcheck import wait_for_memory
    from .ppo import HPARAMS, file_sha256
    root = Path(a.root)
    ov = _parse_overrides(a.units_per_m_override)
    args = {"parent": str(a.parent), "parent_sha256": file_sha256(Path(a.parent)), "game": a.game,
            "seed": a.seed, "steps": a.steps, "max_wall_s": a.max_wall_s, "units_per_m_override": ov}

    def body(m: dict[str, Any], log: Callable[[str], None]) -> dict[str, Any]:
        mem = wait_for_memory(log=log)
        m.setdefault("memory_checks", []).append(mem)
        if not mem["passed"]:
            raise RuntimeError(f"memory gate failed: {mem}")
        fac = make_shared_env_factory(a.game, max_steps=HPARAMS["ep_len"], units_per_m_override=ov.get(a.game))
        m["scales"] = fac.scales                                        # type: ignore[attr-defined]
        tr = FineTuner(Path(a.parent), fac, root, a.seed, game=a.game, log=log)
        if (root / "resume.pt").exists():
            tr.load(root / "resume.pt")
            m.setdefault("resumed_at_steps", []).append(tr.steps)

        def progress(rec: dict[str, Any]) -> None:
            m["progress"] = rec
            if rec["updates"] % 10 == 0:
                _write(root / "manifest.json", m)
                log(json.dumps(rec))
        return tr.train(a.steps, a.max_wall_s, progress)
    return _runner(root, KIND_FINETUNE, args, body)


def launch(argv: list[str], root: Path) -> int:
    """Start ``argv`` (a train or finetune command line) as a detached hidden process."""
    root.mkdir(parents=True, exist_ok=True)
    base = 0
    if sys.platform == "win32":
        base = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    out = open(root / "stdout.log", "ab")
    cmd = [str(PY), "-m", "ufa.pilot.shared", *argv]
    try:
        p = subprocess.Popen(cmd, cwd=str(REPO), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=base | (0x01000000 if sys.platform == "win32" else 0), close_fds=True)
    except OSError:
        p = subprocess.Popen(cmd, cwd=str(REPO), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=base, close_fds=True)
    print(json.dumps({"pid": p.pid, "root": str(root), "argv": argv}))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m ufa.pilot.shared")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("train")
    t.add_argument("--root", required=True)
    t.add_argument("--games", nargs="+", required=True)
    t.add_argument("--seed", type=int, required=True)
    t.add_argument("--steps", type=int, required=True)
    t.add_argument("--turn-steps", type=int, required=True)
    t.add_argument("--max-wall-s", type=float, required=True)
    t.add_argument("--units-per-m-override", nargs="*", default=None, metavar="GAME=VALUE")
    f = sub.add_parser("finetune")
    f.add_argument("--root", required=True)
    f.add_argument("--parent", required=True)
    f.add_argument("--game", required=True)
    f.add_argument("--seed", type=int, required=True)
    f.add_argument("--steps", type=int, required=True)
    f.add_argument("--max-wall-s", type=float, required=True)
    f.add_argument("--units-per-m-override", nargs="*", default=None, metavar="GAME=VALUE")
    s = sub.add_parser("status")
    s.add_argument("--root", required=True)
    sub.add_parser("launch", add_help=False)
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["launch"]:
        rest = argv[1:]
        a = build_parser().parse_args(rest)          # validate before detaching
        if a.cmd not in ("train", "finetune"):
            raise SystemExit("launch takes a train or finetune command")
        return launch(rest, Path(a.root))
    a = build_parser().parse_args(argv)
    if a.cmd == "train":
        return run_shared(a)
    if a.cmd == "finetune":
        return run_finetune(a)
    p = Path(a.root) / "manifest.json"
    if not p.exists():
        print("no manifest")
        return 1
    m = json.loads(p.read_text(encoding="utf-8"))
    print(json.dumps({k: m.get(k) for k in ("kind", "args", "runner", "progress", "result")}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
