"""The per-game neural pilot: a short PPO policy on ``ufa.env.UfaEnv`` (Stage 3 Addendum M).

WHAT IT IS.  The third body of the three body class confirmation: a PPO policy trained on
one PRISTINE game, under the human-like layer, on the env's standard return only
(``ufa.env.default_reward``: +1 per kill by the agent, -1 per death, +0.01 per damage dealt,
-0.01 per damage taken, all from the contract's authoritative events). No gate, oracle,
armed set or coach enters it, as with ``bridges/openfire/arcade/pilot_ppo.py``. It is a
reachability instrument, not a confirmatory arm.

POLICY.  An MLP (two tanh layers of 64, Stage 3's width) over ``ufa.env.vectorise`` (88
floats; the actor block is built from ``perceived`` because the layer is active), with a
FACTORED action head: one categorical per contract field (move 5, turn 5, pitch 3, fire,
jump, crouch, reload, use, next_weapon, aim 2 each). The joint is exactly the contract's
Discrete(9600) (``Action``), so nothing is added to or removed from the action space; the
factoring only makes the 9600 way choice learnable at this budget. ``aim`` = 1 hands turn
and trigger to the core aim macro, as for every other body.

PPO.  Stage 3 pilot hyperparameters: rollout 1024, minibatch 256, 4 epochs, Adam lr 3e-4,
gamma 0.99, lambda 0.95, clip 0.2, entropy 0.01, value 0.5. Episodes are capped at 1,000
steps (the evaluation cap of TRAINING-PLAN.md section 3).

RESUMABLE.  After every update the full state (weights, optimiser, step and episode
counters, torch and Python random states, the next episode seed) is written atomically to
``resume.pt``; an immutable ``ckpt_<steps>.pt`` is kept every ``ckpt_every`` steps and at
the end. A restart continues from ``resume.pt``. The environment's own state is not
restored (the game is relaunched), which is disclosed. A dropped game host is relaunched
and the run continues; relaunches are counted.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np
import torch
import torch.nn as nn

from ..contract import ACTION_FIELDS, Action
from ..env import OBS_DIM, UfaEnv, default_reward, reward_by_name

FIELDS = [k for k in ACTION_FIELDS]
SIZES = [ACTION_FIELDS[k] for k in FIELDS]

HPARAMS: dict[str, Any] = {"hidden": 64, "rollout": 1024, "minibatch": 256, "epochs": 4, "lr": 3e-4,
                           "gamma": 0.99, "lam": 0.95, "clip": 0.2, "ent_coef": 0.01, "vf_coef": 0.5,
                           "max_grad_norm": 0.5, "ep_len": 1000, "ckpt_every": 50_000}


class FactoredPolicy(nn.Module):
    def __init__(self, obs_dim: int = OBS_DIM, hidden: int = 64) -> None:
        super().__init__()
        self.trunk = nn.Sequential(nn.Linear(obs_dim, hidden), nn.Tanh(), nn.Linear(hidden, hidden), nn.Tanh())
        self.pi = nn.Linear(hidden, sum(SIZES))
        self.v = nn.Linear(hidden, 1)
        nn.init.orthogonal_(self.pi.weight, 0.01)
        nn.init.zeros_(self.pi.bias)

    def forward(self, x: torch.Tensor) -> tuple[list[torch.Tensor], torch.Tensor]:
        h = self.trunk(x)
        return list(torch.split(self.pi(h), SIZES, dim=-1)), self.v(h).squeeze(-1)

    def dist(self, x: torch.Tensor) -> tuple[list[torch.distributions.Categorical], torch.Tensor]:
        logits, v = self(x)
        return [torch.distributions.Categorical(logits=l) for l in logits], v

    @torch.no_grad()
    def sample(self, x: np.ndarray, greedy: bool = False) -> tuple[np.ndarray, float, float]:
        ds, v = self.dist(torch.as_tensor(x, dtype=torch.float32)[None])
        a = [int(d.probs.argmax(-1)) if greedy else int(d.sample()) for d in ds]
        lp = float(sum(d.log_prob(torch.tensor([ai])) for d, ai in zip(ds, a)))
        return np.array(a, dtype=np.int64), lp, float(v[0])

    def evaluate(self, X: torch.Tensor, A: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        ds, v = self.dist(X)
        lp = sum(d.log_prob(A[:, i]) for i, d in enumerate(ds))
        ent = sum(d.entropy() for d in ds)
        return lp, ent, v


def to_action(a: np.ndarray) -> Action:
    return Action(**{k: int(v) for k, v in zip(FIELDS, a)})


def file_sha256(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _atomic_save(obj: Any, path: Path) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    torch.save(obj, tmp)
    os.replace(tmp, path)


class Trainer:
    """PPO on one env. ``make_env`` returns a fresh UfaEnv (used again after a lost host)."""

    def __init__(self, make_env: Callable[[int], UfaEnv], out_dir: Path, seed: int,
                 hparams: dict[str, Any] | None = None, log: Callable[[str], None] = print) -> None:
        self.hp = {**HPARAMS, **(hparams or {})}
        self.make_env, self.out, self.seed, self.log = make_env, Path(out_dir), int(seed), log
        self.out.mkdir(parents=True, exist_ok=True)
        torch.manual_seed(self.seed)
        random.seed(self.seed)
        self.net = FactoredPolicy(hidden=self.hp["hidden"])
        self.opt = torch.optim.Adam(self.net.parameters(), lr=self.hp["lr"], eps=1e-5)
        self.steps = 0
        self.updates = 0
        self.episodes = 0
        self.ep_returns: list[float] = []
        self.relaunches = 0
        self.relaunch_waits: tuple[float, ...] = (30.0, 60.0, 120.0)   # waits before attempts 2, 3, 4
        self.relaunch_sleep: Callable[[float], None] = time.sleep
        self.next_ep_seed = self.seed * 1000
        self.history: list[dict[str, Any]] = []
        # recorded in the result and in resume.pt; the factory carries it when built by
        # make_env_factory(reward=...); subclasses set their own
        self.reward_name = getattr(make_env, "reward_name", "ufa.env.default_reward")
        self.retry_first_launch = False                  # True: a failed first launch gets the relaunch retry
        self.env: UfaEnv | None = None
        self.gen = torch.Generator().manual_seed(self.seed)

    # ------------------------------------------------------------ state
    def state(self) -> dict[str, Any]:
        return {"net": self.net.state_dict(), "opt": self.opt.state_dict(), "steps": self.steps,
                "updates": self.updates, "episodes": self.episodes, "ep_returns": self.ep_returns[-200:],
                "relaunches": self.relaunches, "next_ep_seed": self.next_ep_seed, "history": self.history,
                "torch_rng": torch.get_rng_state(), "py_rng": random.getstate(),
                "gen": self.gen.get_state(), "hparams": self.hp, "seed": self.seed,
                "reward_name": self.reward_name}

    def load(self, path: Path) -> None:
        st = torch.load(path, weights_only=False)
        # a state written before 2026-11-06 carries no reward name and is not checked here
        # (ufa.pilot.sequence checks the manifest instead); a recorded one must match
        saved = st.get("reward_name")
        if saved is not None and saved != self.reward_name:
            raise ValueError(f"{path} was trained with reward {saved}, this trainer uses {self.reward_name}")
        self.net.load_state_dict(st["net"])
        self.opt.load_state_dict(st["opt"])
        for k in ("steps", "updates", "episodes", "ep_returns", "relaunches", "next_ep_seed", "history"):
            setattr(self, k, st[k])
        torch.set_rng_state(st["torch_rng"])
        random.setstate(st["py_rng"])
        self.gen.set_state(st["gen"])

    def ckpt_extra(self) -> dict[str, Any]:
        """Extra keys for an immutable checkpoint (none here; the shared trainer adds its own)."""
        return {}

    def save(self, final: bool = False) -> Path:
        _atomic_save(self.state(), self.out / "resume.pt")
        if final or (self.steps // self.hp["ckpt_every"]) > ((self.steps - self.hp["rollout"]) // self.hp["ckpt_every"]):
            p = self.out / f"ckpt_{self.steps}.pt"
            _atomic_save({"net": self.net.state_dict(), "hparams": self.hp, "steps": self.steps,
                          "seed": self.seed, "fields": FIELDS, "sizes": SIZES, "obs_dim": OBS_DIM,
                          "reward_name": self.reward_name, **self.ckpt_extra()}, p)
            return p
        return self.out / "resume.pt"

    # ------------------------------------------------------------ env
    def _launch_seed(self) -> int:
        """Launch seed of the first env of a run (subclasses vary it per turn)."""
        return self.seed

    def _env_reset(self) -> np.ndarray:
        assert self.env is not None
        x, _ = self.env.reset(seed=self.next_ep_seed)
        self.next_ep_seed += 1
        return x

    def _relaunch(self, why: str) -> np.ndarray:
        self.log(f"host lost ({why}); relaunching")
        try:
            if self.env is not None:
                self.env.close()
        except Exception:
            pass
        self.env = None
        waits = tuple(self.relaunch_waits)
        last: Exception | None = None
        for attempt in range(len(waits) + 1):
            if attempt:
                self.log(f"relaunch attempt {attempt + 1} of {len(waits) + 1} after {waits[attempt - 1]} s")
                self.relaunch_sleep(waits[attempt - 1])
            self.relaunches += 1
            try:
                self.env = self.make_env(self.seed + 1000 + self.relaunches)
                return self._env_reset()
            except Exception as e:                      # noqa: BLE001
                last = e
                self.log(f"relaunch attempt {attempt + 1} failed: {type(e).__name__}: {e}")
                try:
                    if self.env is not None:
                        self.env.close()
                except Exception:
                    pass
                self.env = None
        assert last is not None
        raise last

    # ------------------------------------------------------------ training
    def train(self, total_steps: int, max_wall_s: float, progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        t0 = time.time()
        stop_reason = self._run(total_steps, max_wall_s, progress, t0)
        ck = self.save(final=True)
        return {"stop_reason": stop_reason, "steps": self.steps, "updates": self.updates,
                "episodes": self.episodes, "relaunches": self.relaunches, "wall_s": round(time.time() - t0, 1),
                "final_checkpoint": str(ck), "final_checkpoint_sha256": file_sha256(ck),
                "reward": self.reward_name}

    def _run(self, total_steps: int, max_wall_s: float, progress: Callable[[dict[str, Any]], None] | None,
             t0: float) -> str:
        """Rollouts and PPO updates on the current env until ``total_steps`` or the wall clock
        guard (measured from ``t0``); closes the env at the end and returns the stop reason.
        No final checkpoint is written here (``train`` does that)."""
        hp = self.hp
        if self.env is None and self.retry_first_launch:
            try:
                self.env = self.make_env(self._launch_seed())
                x = self._env_reset()
            except Exception as e:                      # noqa: BLE001  the same retry as a lost host
                x = self._relaunch(f"launch {type(e).__name__}: {e}")
        else:
            if self.env is None:
                self.env = self.make_env(self.seed)
            x = self._env_reset()
        ep_r, ep_len = 0.0, 0
        stop_reason = "budget reached"
        try:
            while self.steps < total_steps:
                if time.time() - t0 >= max_wall_s:
                    stop_reason = "wall clock guard"
                    break
                n = hp["rollout"]
                X = np.zeros((n, OBS_DIM), np.float32)
                A = np.zeros((n, len(SIZES)), np.int64)
                LP, R, D, V = (np.zeros(n, np.float32) for _ in range(4))
                for i in range(n):
                    a, lp, v = self.net.sample(x)
                    X[i], A[i], LP[i], V[i] = x, a, lp, v
                    try:
                        x2, r, term, trunc, _ = self.env.step(to_action(a))
                    except Exception as e:                       # a dropped host, not a lost run
                        x = self._relaunch(f"{type(e).__name__}: {e}")
                        R[i], D[i] = 0.0, 1.0
                        ep_r, ep_len = 0.0, 0
                        continue
                    R[i] = r
                    ep_r += r
                    ep_len += 1
                    self.steps += 1
                    done = term or trunc or ep_len >= hp["ep_len"]
                    D[i] = 1.0 if done else 0.0
                    if done:
                        self.episodes += 1
                        self.ep_returns.append(ep_r)
                        ep_r, ep_len = 0.0, 0
                        try:
                            x = self._env_reset()
                        except Exception as e:
                            x = self._relaunch(f"reset {type(e).__name__}: {e}")
                    else:
                        x = x2
                with torch.no_grad():
                    _, last_v = self.net(torch.as_tensor(x, dtype=torch.float32)[None])
                adv = np.zeros(n, np.float32)
                gae, nextv = 0.0, float(last_v[0])
                for i in reversed(range(n)):
                    nonterm = 1.0 - D[i]
                    delta = R[i] + hp["gamma"] * nextv * nonterm - V[i]
                    gae = delta + hp["gamma"] * hp["lam"] * nonterm * gae
                    adv[i] = gae
                    nextv = V[i]
                ret = adv + V
                advn = (adv - adv.mean()) / (adv.std() + 1e-8)
                Xt, At = torch.as_tensor(X), torch.as_tensor(A)
                LPt, ADt, RTt = torch.as_tensor(LP), torch.as_tensor(advn), torch.as_tensor(ret)
                stats = []
                for _ in range(hp["epochs"]):
                    perm = torch.randperm(n, generator=self.gen)
                    for j in range(0, n, hp["minibatch"]):
                        b = perm[j:j + hp["minibatch"]]
                        lp, ent, v = self.net.evaluate(Xt[b], At[b])
                        ratio = torch.exp(lp - LPt[b])
                        s1 = ratio * ADt[b]
                        s2 = torch.clamp(ratio, 1 - hp["clip"], 1 + hp["clip"]) * ADt[b]
                        pl = -torch.min(s1, s2).mean()
                        vl = ((v - RTt[b]) ** 2).mean()
                        el = ent.mean()
                        loss = pl + hp["vf_coef"] * vl - hp["ent_coef"] * el
                        self.opt.zero_grad()
                        loss.backward()
                        nn.utils.clip_grad_norm_(self.net.parameters(), hp["max_grad_norm"])
                        self.opt.step()
                        stats.append((pl.item(), vl.item(), el.item()))
                self.updates += 1
                rec = {"steps": self.steps, "updates": self.updates, "wall_s": round(time.time() - t0, 1),
                       "episodes": self.episodes,
                       "ep_return_mean10": round(float(np.mean(self.ep_returns[-10:])), 3) if self.ep_returns else None,
                       "rollout_reward_sum": round(float(R.sum()), 3),
                       "policy_loss": round(float(np.mean([s[0] for s in stats])), 4),
                       "value_loss": round(float(np.mean([s[1] for s in stats])), 4),
                       "entropy": round(float(np.mean([s[2] for s in stats])), 3),
                       "relaunches": self.relaunches}
                self.history.append(rec)
                self.save()
                if progress:
                    progress(rec)
        finally:
            try:
                if self.env is not None:
                    self.env.close()
            except Exception:
                pass
            self.env = None
        return stop_reason


def measure_rate(make_env: Callable[[int], UfaEnv], seed: int, updates: int, out_dir: Path,
                 log: Callable[[str], None] = print) -> dict[str, Any]:
    """Calibration: a throwaway trainer (discarded) runs ``updates`` PPO updates; the
    steps per wall second, PPO updates included, set the budget. Its weights are deleted."""
    tmp = Path(out_dir) / "calibration"
    tr = Trainer(make_env, tmp, seed=seed + 777, log=log)
    t0 = time.time()
    res = tr.train(total_steps=updates * tr.hp["rollout"], max_wall_s=1800.0)
    wall = time.time() - t0
    for p in tmp.glob("*.pt"):
        p.unlink()
    return {"steps": res["steps"], "wall_s_including_launch": round(wall, 1),
            "steps_per_s": round(res["steps"] / wall, 2) if wall > 0 else None,
            "relaunches": res["relaunches"]}


def make_env_factory(game: str, launch_config: dict[str, Any] | None = None,
                     max_steps: int = 1000, reward: str = "ufa.env.default_reward") -> Callable[[int], UfaEnv]:
    """``launch_seed -> UfaEnv`` for one game under the human-like layer. ``reward`` names
    the return (``ufa.env.REWARDS`` or an alias of ``ufa.env.REWARD_ALIASES``); the default
    is the frozen pilots' ``ufa.env.default_reward``. The factory carries the full name as
    ``.reward_name``, which ``Trainer`` records."""
    from ..humanlike import HumanLikeLayer
    from ..registry import load_adapter_class
    reward_name, reward_fn = reward_by_name(reward)
    repo = Path(__file__).resolve().parents[2]
    cls = load_adapter_class(str(repo / "ufa" / "adapters" / game / "adapter.py"))

    def make(launch_seed: int) -> UfaEnv:
        return UfaEnv(HumanLikeLayer(cls(), aim_seed=launch_seed), config=launch_config or {},
                      max_steps=max_steps, launch_seed=launch_seed, reward_fn=reward_fn)
    make.reward_name = reward_name      # type: ignore[attr-defined]
    return make


def budget_from_rate(steps_per_s: float, *, target_s: float = 6600.0, cap: int = 1_000_000,
                     rollout: int = 1024) -> int:
    """Steps that fit ``target_s`` seconds (110 minutes, leaving room inside 2 hours for
    resets and relaunches) at the measured rate, at most ``cap`` (Stage 3's full per run
    budget), rounded down to whole rollouts, at least one rollout."""
    b = min(cap, int(steps_per_s * target_s))
    return max(rollout, (b // rollout) * rollout)
