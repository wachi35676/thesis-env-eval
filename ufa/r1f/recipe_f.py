"""The R-1e training machinery (design section 5): R-1d's PPO (``recipe.train``, R-1c's hyperparameters) with
ALIVE steps only.

* A rollout is 4,096 STORED steps. A dead step (``self.alive`` exactly False) is taken by the harness alone, is
  never stored, and the network is never called on it. Events reported on a dead step pay nothing and are counted.
* The alive steps of one episode are JOINED across a death: the last alive step before a death is followed in the
  buffer by the first alive step after the return, with one ordinary discount between them, and the value is
  bootstrapped through that join (survival neutral: a death is not a terminal with value 0).
* The episode is cut at 1,000 control steps counting dead ones. A cut bootstraps from the value of the state
  (when it is alive) and a terminal (``episode.done``) bootstraps 0. When an episode ends inside a dead stretch
  there is no alive state to value: a cut then bootstraps with the last stored step's own value (a zero TD
  bootstrap term, neutral), a terminal with 0. This is disclosed in the build report.
* One training UNIT is (seed, game, block of 25 rollouts). The seed's checkpoint holds the one shared network, its
  optimiser, its ``init`` weights (the untrained arm) and per game the stored steps done and the next training
  episode. It is created at the very first unit with ``torch.manual_seed(seed)``, saved after every rollout, and the
  unit stops at its block end. A unit stopped mid block resumes from the checkpoint; the reward state is cleared
  at every resume (a new runner clears it at its first episode reset).
* Logs carry steps and updates ONLY (sealed). Hit counts stay in the checkpoint history.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any, Callable, Mapping

import numpy as np
import torch
import torch.nn as nn

from ..env import agent_credit_excluded
from ..reflex import track as T
from . import plan_f as P
from .harness import is_dead
from .reward_f import RewardE
from .view_f import HEAD_SIZES, OBS_DIM, RECIPE_ID, ViewE

HP = dict(T.HP)
HP["gamma"] = P.GAMMA
HP["rollout"] = P.ROLLOUT
HP["ep_len"] = P.EP_LEN


class StopRequested(T.StopRequested):
    pass


# ====================================================================== the runner
class Runner:
    """One environment (a launched game behind ``RecordingEnv``), the view, the harness, the reward. ``episode_seed(k)``
    gives the seed of the k-th training episode of this seed and game."""

    def __init__(self, env: Any, view: ViewE, harness: Any, reward: RewardE, episode_seed: Callable[[int], int],
                 start_episode: int = 0) -> None:
        self.env, self.view, self.harness, self.reward = env, view, harness, reward
        self.episode_seed, self.ep = episode_seed, int(start_episode)
        self.stats = {"hits": 0, "kills": 0, "shots": 0, "damage": 0.0, "episodes": 0, "dead_steps": 0, "deaths": 0}
        self.resets = 0
        self._reset()

    def _reset(self) -> None:
        s = self.episode_seed(self.ep)
        self.seed = s
        self.view.reset(s)
        self.harness.reset(s)
        self.reward.clear()
        self.obs = self.env.reset(s)
        self.t = 0
        self.ep += 1
        self.resets += 1
        self.stats["episodes"] += 1

    @property
    def terminal(self) -> bool:
        return bool((self.obs.get("episode") or {}).get("done"))

    def _count(self, events: Any) -> None:
        for e in events or []:
            if e.get("source") != "self" or agent_credit_excluded(e):
                continue
            k = {"weapon_fired": "shots"}.get(e.get("type"))
            if k:
                self.stats[k] += 1

    def advance(self) -> str:
        """Take dead steps (harness alone) until the observation is alive. Returns "alive", "terminal" or "cut"
        (the episode ended inside a dead stretch; nothing is reset here)."""
        while True:
            if self.terminal:
                return "terminal"
            if self.t >= HP["ep_len"]:
                return "cut"
            if not is_dead(self.obs):
                return "alive"
            a = self.harness.act(self.obs, lambda o: (_ for _ in ()).throw(AssertionError("network called on a dead step")))
            nobs, ev = self.env.step(a)
            self.t += 1
            self.stats["dead_steps"] += 1
            self.view.dead_step()
            self.reward.dead_step(ev)
            self._count(ev)
            self.obs = nobs

    def value_of(self, net: T.Net, obs: Mapping[str, Any]) -> float | None:
        if (obs.get("self") or {}).get("alive") is not True:
            return None
        x = self.view.vec(obs, commit=False)
        with torch.no_grad():
            return float(net.dists(torch.as_tensor(x).unsqueeze(0))[1])

    def collect(self, net: T.Net, n: int, rng: np.random.Generator) -> dict[str, np.ndarray]:
        X = np.zeros((n, OBS_DIM), dtype=np.float32)
        A = np.zeros((n, len(HEAD_SIZES)), dtype=np.int64)
        LP, V, Rw, NV, CUT = (np.zeros(n, dtype=np.float32) for _ in range(5))
        for i in range(n):
            st = self.advance()
            if st != "alive":                                   # the episode ended inside a dead stretch
                if i > 0:
                    CUT[i - 1] = 1.0
                    NV[i - 1] = 0.0 if st == "terminal" else V[i - 1]
                self._reset()
                st = self.advance()
                while st != "alive":                            # a reset onto a dead body, never seen; keep it safe
                    self._reset()
                    st = self.advance()
            obs = self.obs
            x = self.view.vec(obs)
            heads, lp, v = T.sample(net, x, rng)
            X[i], A[i], LP[i], V[i] = x, heads, lp, v
            a = self.harness.act(obs, lambda o: self.view.act(heads, o))
            nobs, ev = self.env.step(a)
            self.t += 1
            Rw[i] = self.reward.step(obs, nobs, ev)
            self._count(ev)
            if (nobs.get("self") or {}).get("alive") is False and (obs.get("self") or {}).get("alive") is True:
                self.stats["deaths"] += 1
            self.obs = nobs
            end = self.terminal or self.t >= HP["ep_len"]
            if end:
                CUT[i] = 1.0
                if self.terminal:
                    NV[i] = 0.0
                else:
                    nv = self.value_of(net, nobs)
                    NV[i] = V[i] if nv is None else nv
                self._reset()
            elif i == n - 1:
                st = self.advance()
                CUT[i] = 1.0
                if st == "alive":
                    NV[i] = self.value_of(net, self.obs)
                else:
                    NV[i] = 0.0 if st == "terminal" else V[i]
                    self._reset()
        return {"X": X, "A": A, "LP": LP, "V": V, "R": Rw, "NV": NV, "CUT": CUT}

    def close(self) -> None:
        pass


def sidecar_path(ckpt: Path) -> Path:
    """The JSON sidecar of a checkpoint: per game stored steps and blocks done. The LOOP reads only this, never the
    checkpoint (round 2 P1): ``torch.load`` of a file a worker is replacing can fail or stall the loop."""
    return Path(str(ckpt) + ".json")


def replace_retry(src: Path, dst: Path, tries: int = 10, wait_s: float = 0.5) -> None:
    """``Path.replace`` that retries on PermissionError (a reader holds the file on Windows): 10 tries over 5 s."""
    for i in range(tries):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait_s)


# ====================================================================== the trainer
def initial_state(seed: int) -> tuple[T.Net, torch.optim.Optimizer, dict[str, Any]]:
    torch.manual_seed(int(seed))
    net = T.Net(OBS_DIM, HEAD_SIZES, {})
    opt = torch.optim.Adam(net.parameters(), lr=HP["lr"], eps=1e-5)
    init = {k: v.clone() for k, v in net.state_dict().items()}
    st = {"seed": int(seed), "sizes": list(HEAD_SIZES), "recipe": RECIPE_ID, "steps": 0, "updates": 0, "hist": [],
          "init": init, "game_steps": {}, "game_next_episode": {}, "hp": dict(HP), "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    return net, opt, st


class Trainer:
    """The seed's shared network. ``Trainer.open(ckpt, seed)`` loads or creates it."""

    def __init__(self, ckpt: Path, seed: int, net: T.Net, opt: torch.optim.Optimizer, st: dict[str, Any]) -> None:
        self.ckpt, self.seed, self.net, self.opt, self.st = Path(ckpt), int(seed), net, opt, st

    @classmethod
    def open(cls, ckpt: Path, seed: int) -> "Trainer":
        ckpt = Path(ckpt)
        if ckpt.exists():
            st = torch.load(ckpt, weights_only=False)
            if st["seed"] != int(seed) or st["sizes"] != list(HEAD_SIZES) or st["recipe"] != RECIPE_ID:
                raise ValueError(f"{ckpt} belongs to another run")
            net = T.Net(OBS_DIM, HEAD_SIZES, {})
            net.load_state_dict(st["net"])
            opt = torch.optim.Adam(net.parameters(), lr=HP["lr"], eps=1e-5)
            opt.load_state_dict(st["opt"])
            return cls(ckpt, seed, net, opt, st)
        net, opt, st = initial_state(seed)
        t = cls(ckpt, seed, net, opt, st)
        t.save()
        return t

    def save(self) -> None:
        st = dict(self.st, net=self.net.state_dict(), opt=self.opt.state_dict(),
                  saved=time.strftime("%Y-%m-%d %H:%M:%S"))
        self.ckpt.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(self.ckpt) + ".tmp")
        torch.save(st, tmp)
        replace_retry(tmp, self.ckpt)
        side = {"seed": self.seed, "updates": self.st["updates"], "saved": st["saved"],
                "game_steps": {g: int(v) for g, v in self.st["game_steps"].items()},
                "blocks_done": {g: int(v) // P.BLOCK_STEPS for g, v in self.st["game_steps"].items()}}
        stmp = Path(str(sidecar_path(self.ckpt)) + ".tmp")
        stmp.write_text(json.dumps(side), encoding="utf-8")
        replace_retry(stmp, sidecar_path(self.ckpt))

    def steps(self, game: str) -> int:
        return int(self.st["game_steps"].get(game, 0))

    def next_episode(self, game: str) -> int:
        return int(self.st["game_next_episode"].get(game, 0))

    def block_done(self, game: str, block: int) -> bool:
        return self.steps(game) >= (block + 1) * P.BLOCK_STEPS

    def update(self, d: dict[str, np.ndarray]) -> None:
        n = len(d["V"])
        gamma = HP["gamma"]
        adv = np.zeros(n, dtype=np.float32)
        last = 0.0
        for i in reversed(range(n)):
            nv = d["NV"][i] if d["CUT"][i] else d["V"][i + 1]
            delta = d["R"][i] + gamma * nv - d["V"][i]
            last = delta + (0.0 if d["CUT"][i] else gamma * HP["lam"] * last)
            adv[i] = last
        ret = adv + d["V"]
        tx, ta = torch.as_tensor(d["X"]), torch.as_tensor(d["A"])
        tlp, tadv, tret = torch.as_tensor(d["LP"]), torch.as_tensor(adv), torch.as_tensor(ret)
        tadv = (tadv - tadv.mean()) / (tadv.std() + 1e-8)
        frac = 1.0 - self.st["steps"] / float(P.STEPS_PER_GAME)
        for g in self.opt.param_groups:
            g["lr"] = HP["lr"] * max(HP["lr_floor_frac"], frac)
        torch.manual_seed(self.seed * 100003 + int(self.st["updates"]))
        for _ in range(HP["epochs"]):
            perm = torch.randperm(n)
            for s in range(0, n, HP["minibatch"]):
                idx = perm[s:s + HP["minibatch"]]
                ds, v = self.net.dists(tx[idx])
                lp = sum(dd.log_prob(ta[idx, j]) for j, dd in enumerate(ds))
                ent = sum(dd.entropy() for dd in ds) / len(ds)
                ratio = torch.exp(lp - tlp[idx])
                pl = -torch.min(ratio * tadv[idx], torch.clamp(ratio, 1 - HP["clip"], 1 + HP["clip"]) * tadv[idx]).mean()
                loss = pl + HP["vf"] * (tret[idx] - v).pow(2).mean() - HP["ent"] * ent.mean()
                self.opt.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(self.net.parameters(), HP["grad"])
                self.opt.step()

    def run_block(self, runner: Runner, game: str, block: int, log: Callable[[str], None] = print,
                  should_stop: Callable[[], str | None] = lambda: None, *, rollout: int | None = None,
                  target: int | None = None) -> dict[str, Any]:
        """Play rollouts of ``game`` until its stored steps reach the end of ``block``. Saved after every rollout.
        ``rollout`` and ``target`` exist for the smoke only (512 step rollouts, a two rollout block)."""
        target = (block + 1) * P.BLOCK_STEPS if target is None else int(target)
        n = int(rollout or HP["rollout"])
        while self.steps(game) < target:
            why = should_stop()
            if why:
                self.save()
                raise StopRequested(why)
            rng = np.random.default_rng([self.seed, self.st["steps"], 1])
            s0 = dict(runner.stats)
            c0 = dict(runner.reward.counters)
            data = self.collect_rollout(runner, rng, n)
            self.update(data)
            self.st["steps"] += n
            self.st["updates"] += 1
            self.st["game_steps"][game] = self.steps(game) + n
            self.st["game_next_episode"][game] = runner.ep
            self.st["hist"].append({
                "game": game, "steps": self.st["steps"], "game_steps": self.steps(game), "updates": self.st["updates"],
                "reward_sum": round(float(data["R"].sum()), 4),
                **{k: round(runner.stats[k] - s0[k], 3) for k in s0},
                **{f"r_{k}": round(runner.reward.counters[k] - c0[k], 3) for k in c0}})
            self.save()
            if self.st["updates"] % 10 == 0 or self.steps(game) >= target:
                log(json.dumps({"game": game, "steps": self.st["steps"], "updates": self.st["updates"]}))
        return self.st

    def collect_rollout(self, runner: Runner, rng: np.random.Generator, n: int) -> dict[str, np.ndarray]:
        return runner.collect(self.net, n, rng)


# ====================================================================== bodies' use of a checkpoint
def load_net(ckpt: Path, untrained: bool = False) -> tuple[T.Net, dict[str, Any]]:
    st = torch.load(Path(ckpt), weights_only=False)
    if st.get("recipe") != RECIPE_ID:
        raise ValueError(f"{ckpt} is not an R-1e recipe checkpoint")
    net = T.Net(OBS_DIM, st["sizes"], {})
    net.load_state_dict(st["init"] if untrained else st["net"])
    net.eval()
    return net, st


def greedy(net: T.Net, x: np.ndarray) -> list[int]:
    """The most likely value of every head (design answer 6: in tests every network part takes its most likely action)."""
    with torch.no_grad():
        z = net.body(torch.as_tensor(x, dtype=torch.float32).unsqueeze(0))
        logits = net.pi(z)[0].numpy()
    out, off = [], 0
    for n in net.sizes:
        out.append(int(np.argmax(logits[off:off + n])))
        off += n
    return out
