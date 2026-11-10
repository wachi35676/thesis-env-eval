"""The H8 per-game neural pilot (ruling H8 of 2026-11-09, draft PILOT-AMENDMENT-H1-DRAFT.md).

NEW code beside the P1b pilot. ``ufa/pilot/ppo.py``, ``policy.py``, ``sequence.py`` and
``ufa/env.py`` are NOT changed, so P1b stays reproducible. Every number below carries its
source: H8 (the student's ruling, DECISION-LOG last row) or the draft's recommended column.

WHAT IT IS.  The third body of the three body confirmation (Stage 3 Addendum M), a
reachability instrument and never a confirmatory arm. Trained on ONE PRISTINE game with the
human-like layer on. No gate, oracle, armed set, cause or coach enters the reward, the
observation or the training log.

REWARD.  ``ufa.pilot.reward_h8.stage3_return`` (H8 item 1, draft 1b), Stage 3's standard
return on UFA events. No aim shaping.

OBSERVATION (H8 item 3, draft 3b).  ``ufa.env.vectorise`` (88 floats, actor block from
``perceived`` because the layer is active) with per game scales from
``ufa.pilot.shared.scales_from_caps`` (50 m and 10 m/s, times ``units_per_m`` for a game in
game units), and the PREVIOUS step's 88 float vector stacked after it: 176 floats, current
frame first. At an episode start the previous frame is a copy of the current one (no motion
yet), the usual frame stack convention. Both frames come from ``perceived``, so the layer
still decides what the pilot sees and with what delay.

ACTION (H8 item 3, draft 3b).  The P1b head's ``turn`` (5) and ``pitch`` (3) heads are
replaced by two FINE VIEW heads sent through the contract's existing ``Action.look`` field:
  yaw   0, +-1, +-3, +-9, +-27, +-53 degrees per step   (11 values, draft 3b)
  pitch 0, +-1, +-3, +-9 degrees per step               (7 values, draft 3b)
``turn`` and ``pitch`` are always 0 (the contract forbids them beside a look). A (0, 0)
look is sent as no look. The human-like layer caps a look's angular size at 53.33 degrees a
step exactly as for every body (so 53 yaw with 9 pitch is scaled down by the layer, which
counts it in ``looks_capped``). ``aim`` stays available and the aim macro is identical for
every arm (H8 item 3). The other heads are unchanged: move 5, fire, jump, crouch, reload,
use, next_weapon, aim 2 each. Ten heads in all.

NETWORK AND PPO (H8 item 4, draft choice 4 column 4b).
  MLP 256, 256, tanh                       draft 4b ("a common PPO width, not tuned here")
  rollout 4,096 per update                 draft 4b
  minibatch 512, 4 epochs                  draft 4b (8 minibatches per epoch)
  Adam lr 3e-4 annealed linearly to 0      draft 4b (Schulman et al. 2017); lr at an update
                                           is 3e-4 x (1 - steps_done / budget), steps_done
                                           counted at the update's start
  entropy 0.01 on the MEAN of the 10 head  draft 4b (removes the ten fold bonus of P1b)
  entropies
  gamma 0.99, lambda 0.95, clip 0.2,       draft 4b "unchanged", copied from ufa/pilot/ppo.py
  value 0.5, grad clip 0.5                 HPARAMS (the Stage 3 pilot settings)
  episode cap 1,000 steps                  draft 4b, copied (the evaluation cap)
  Adam eps 1e-5, orthogonal 0.01 policy    copied from ufa/pilot/ppo.py (implementation
  init, advantages normalised per rollout  details of P1b, unchanged)
Budget 5,000,000 steps (H8 item 2), rounded DOWN to whole rollouts of 4,096 as P1b rounded
its budget to whole rollouts of 1,024: 4,997,120 steps. The final checkpoint is used (H8
item 7, draft 7a); no intermediate checkpoint is evaluated against anything.

RESUMABLE.  As ``ufa.pilot.ppo.Trainer``: full state to ``resume.pt`` after every update,
an immutable ``ckpt_<steps>.pt`` every ``ckpt_every`` steps and at the end, the relaunch
retry (waits 30, 60, 120 s) for a lost host. The game itself is relaunched, not restored,
as in P1b (disclosed). The learning rate is a function of the step count, so a resume
continues the same schedule.
"""
from __future__ import annotations

import math
import random
import time
from pathlib import Path
from typing import Any, Callable, Mapping

import numpy as np
import torch
import torch.nn as nn

from ..contract import Action
from ..env import OBS_DIM as FRAME_DIM, UfaEnv, vectorise
from .ppo import _atomic_save, file_sha256
from .reward_h8 import REWARD_NAME, stage3_return
from .shared import scales_from_caps

RECIPE_ID = "H8"

#: draft 3b, fixed before training
YAW_BINS: tuple[float, ...] = (0.0, 1.0, -1.0, 3.0, -3.0, 9.0, -9.0, 27.0, -27.0, 53.0, -53.0)
PITCH_BINS: tuple[float, ...] = (0.0, 1.0, -1.0, 3.0, -3.0, 9.0, -9.0)

#: head order; "look_yaw" and "look_pitch" replace P1b's "turn" and "pitch"
FIELDS: list[str] = ["move", "look_yaw", "look_pitch", "fire", "jump", "crouch", "reload", "use",
                     "next_weapon", "aim"]
SIZES: list[int] = [5, len(YAW_BINS), len(PITCH_BINS), 2, 2, 2, 2, 2, 2, 2]
N_STACK = 2                                  # draft 3b: current frame plus the previous one
OBS_DIM = FRAME_DIM * N_STACK                # 176

HPARAMS: dict[str, Any] = {
    "hidden": 256,          # draft 4b
    "rollout": 4096,        # draft 4b
    "minibatch": 512,       # draft 4b
    "epochs": 4,            # draft 4b
    "lr": 3e-4,             # draft 4b, start of the linear anneal
    "lr_anneal": "linear_to_0_over_budget",   # draft 4b
    "gamma": 0.99,          # draft 4b, copied from ufa/pilot/ppo.py
    "lam": 0.95,            # draft 4b, copied
    "clip": 0.2,            # draft 4b, copied
    "ent_coef": 0.01,       # draft 4b, applied to the MEAN of the head entropies
    "ent_reduce": "mean",   # draft 4b
    "vf_coef": 0.5,         # draft 4b, copied
    "max_grad_norm": 0.5,   # draft 4b, copied
    "ep_len": 1000,         # draft 4b, copied (the evaluation cap)
    "ckpt_every": 250_000,  # engineering only: immutable checkpoints for the record, never evaluated
}
BUDGET_STEPS = 5_000_000    # H8 item 2


def round_budget(n: int, rollout: int = HPARAMS["rollout"]) -> int:
    """Whole rollouts, rounded down (the P1b convention): 5,000,000 -> 4,997,120."""
    return (int(n) // rollout) * rollout


def max_entropy() -> float:
    """Entropy of the uniform factored head, summed over heads (nats)."""
    return float(sum(math.log(s) for s in SIZES))


# =================================================================== action

def to_action(a: np.ndarray | list[int]) -> Action:
    """Head indices -> contract Action. turn and pitch stay 0; the view change is a look."""
    a = [int(x) for x in a]
    d = dict(zip(FIELDS, a))
    dy, dp = YAW_BINS[d["look_yaw"]], PITCH_BINS[d["look_pitch"]]
    look = None if (dy == 0.0 and dp == 0.0) else (dy, dp)
    return Action(move=d["move"], turn=0, pitch=0, fire=d["fire"], jump=d["jump"], crouch=d["crouch"],
                  reload=d["reload"], use=d["use"], next_weapon=d["next_weapon"], aim=d["aim"], look=look)


# =================================================================== observation

class FrameStack:
    """Two frame stack of ``vectorise`` vectors at fixed per game scales."""

    def __init__(self, pos_scale: float, vel_scale: float) -> None:
        self.pos_scale, self.vel_scale = float(pos_scale), float(vel_scale)
        self.prev: np.ndarray | None = None

    def reset(self) -> None:
        self.prev = None

    def frame(self, obs: Mapping[str, Any]) -> np.ndarray:
        return vectorise(obs, pos_scale=self.pos_scale, vel_scale=self.vel_scale,
                         use_perceived=obs.get("perceived") is not None)

    def __call__(self, obs: Mapping[str, Any]) -> np.ndarray:
        cur = self.frame(obs)
        prev = cur if self.prev is None else self.prev
        self.prev = cur
        return np.concatenate([cur, prev]).astype(np.float32)


class H8Env(UfaEnv):
    """``UfaEnv`` whose observation is the H8 two frame stack at the game's own scales."""

    def __init__(self, adapter: Any, *, pos_scale: float, vel_scale: float, **kw: Any) -> None:
        super().__init__(adapter, pos_scale=pos_scale, **kw)
        import gymnasium as gym
        self.stack = FrameStack(pos_scale, vel_scale)
        self.observation_space = gym.spaces.Box(-10.0, 10.0, shape=(OBS_DIM,), dtype=np.float32)

    def _vec(self, obs: Mapping[str, Any]) -> np.ndarray:
        return self.stack(obs)

    def reset(self, *, seed: int | None = None, options: dict[str, Any] | None = None):
        self.stack.reset()
        return super().reset(seed=seed, options=options)


def make_env_factory(game: str, *, launch_config: Mapping[str, Any] | None = None,
                     max_steps: int = HPARAMS["ep_len"], adapter_cls: Any = None,
                     units_per_m_override: float | None = None) -> Callable[[int], H8Env]:
    """``launch_seed -> H8Env`` for one PRISTINE game under the human-like layer with the H8
    return. ``launch_config`` may carry only engineering keys (ports); the build is the
    adapter's default pristine one. The factory carries ``.reward_name``, ``.scales`` and
    ``.game``."""
    from ..humanlike import HumanLikeLayer
    if adapter_cls is None:
        from ..registry import load_adapter_class
        repo = Path(__file__).resolve().parents[2]
        adapter_cls = load_adapter_class(str(repo / "ufa" / "adapters" / game / "adapter.py"))
    scales = scales_from_caps(adapter_cls().capabilities(), units_per_m_override)
    cfg = dict(launch_config or {})

    def make(launch_seed: int) -> H8Env:
        return H8Env(HumanLikeLayer(adapter_cls(), aim_seed=launch_seed), config=cfg, max_steps=max_steps,
                     launch_seed=launch_seed, reward_fn=stage3_return,
                     pos_scale=scales["pos_scale"], vel_scale=scales["vel_scale"])
    make.reward_name = REWARD_NAME     # type: ignore[attr-defined]
    make.scales = scales               # type: ignore[attr-defined]
    make.game = game                   # type: ignore[attr-defined]
    return make


# =================================================================== network

class FactoredPolicyH8(nn.Module):
    def __init__(self, obs_dim: int = OBS_DIM, hidden: int = HPARAMS["hidden"]) -> None:
        super().__init__()
        self.trunk = nn.Sequential(nn.Linear(obs_dim, hidden), nn.Tanh(), nn.Linear(hidden, hidden), nn.Tanh())
        self.pi = nn.Linear(hidden, sum(SIZES))
        self.v = nn.Linear(hidden, 1)
        nn.init.orthogonal_(self.pi.weight, 0.01)        # copied from ufa/pilot/ppo.py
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
        """Joint log prob, MEAN of the head entropies (draft 4b), value."""
        ds, v = self.dist(X)
        lp = sum(d.log_prob(A[:, i]) for i, d in enumerate(ds))
        ent = torch.stack([d.entropy() for d in ds], dim=0).mean(dim=0)
        return lp, ent, v


def lr_at(steps_done: int, total_steps: int, lr0: float = HPARAMS["lr"]) -> float:
    """Linear anneal to 0 over the budget (draft 4b)."""
    if total_steps <= 0:
        return lr0
    return lr0 * max(0.0, 1.0 - float(steps_done) / float(total_steps))


# =================================================================== trainer

class H8Trainer:
    """PPO on one H8Env. ``make_env`` returns a fresh env (used again after a lost host)."""

    def __init__(self, make_env: Callable[[int], Any], out_dir: Path, seed: int,
                 hparams: dict[str, Any] | None = None, log: Callable[[str], None] = print,
                 recipe_sha256: str | None = None) -> None:
        self.hp = {**HPARAMS, **(hparams or {})}
        self.make_env, self.out, self.seed, self.log = make_env, Path(out_dir), int(seed), log
        self.out.mkdir(parents=True, exist_ok=True)
        torch.manual_seed(self.seed)
        random.seed(self.seed)
        np.random.seed(self.seed % (2 ** 32))
        self.net = FactoredPolicyH8(hidden=self.hp["hidden"])
        self.opt = torch.optim.Adam(self.net.parameters(), lr=self.hp["lr"], eps=1e-5)
        self.steps = self.updates = self.episodes = self.relaunches = 0
        self.ep_returns: list[float] = []
        self.ep_stats: list[dict[str, float]] = []
        self.relaunch_waits: tuple[float, ...] = (30.0, 60.0, 120.0)
        self.relaunch_sleep: Callable[[float], None] = time.sleep
        self.next_ep_seed = self.seed * 1000
        self.history: list[dict[str, Any]] = []
        self.reward_name = getattr(make_env, "reward_name", REWARD_NAME)
        self.scales = getattr(make_env, "scales", None)
        self.recipe_sha256 = recipe_sha256
        self.env: Any = None
        self.gen = torch.Generator().manual_seed(self.seed)
        self._ep = self._new_ep()

    @staticmethod
    def _new_ep() -> dict[str, float]:
        return {"ret": 0.0, "len": 0, "hits": 0.0, "dmg": 0.0, "kills": 0.0, "deaths": 0.0, "shots": 0.0}

    # ------------------------------------------------------------ state
    def state(self) -> dict[str, Any]:
        return {"net": self.net.state_dict(), "opt": self.opt.state_dict(), "steps": self.steps,
                "updates": self.updates, "episodes": self.episodes, "ep_returns": self.ep_returns[-200:],
                "ep_stats": self.ep_stats[-200:], "relaunches": self.relaunches, "next_ep_seed": self.next_ep_seed,
                "history": self.history, "torch_rng": torch.get_rng_state(), "py_rng": random.getstate(),
                "np_rng": np.random.get_state(), "gen": self.gen.get_state(), "hparams": self.hp,
                "seed": self.seed, "reward_name": self.reward_name, "recipe": RECIPE_ID,
                "recipe_sha256": self.recipe_sha256, "fields": FIELDS, "sizes": SIZES,
                "yaw_bins": YAW_BINS, "pitch_bins": PITCH_BINS, "obs_dim": OBS_DIM, "scales": self.scales}

    def load(self, path: Path) -> None:
        st = torch.load(path, weights_only=False)
        for k, mine in (("reward_name", self.reward_name), ("recipe", RECIPE_ID), ("seed", self.seed),
                        ("obs_dim", OBS_DIM)):
            if st.get(k) != mine:
                raise ValueError(f"{path}: {k} is {st.get(k)!r}, this trainer uses {mine!r}")
        if list(st.get("sizes", [])) != SIZES:
            raise ValueError(f"{path}: action head differs from the H8 head")
        if self.recipe_sha256 and st.get("recipe_sha256") and st["recipe_sha256"] != self.recipe_sha256:
            raise ValueError(f"{path}: recipe {st['recipe_sha256']} differs from {self.recipe_sha256}")
        self.net.load_state_dict(st["net"])
        self.opt.load_state_dict(st["opt"])
        for k in ("steps", "updates", "episodes", "ep_returns", "ep_stats", "relaunches", "next_ep_seed",
                  "history"):
            setattr(self, k, st[k])
        torch.set_rng_state(st["torch_rng"])
        random.setstate(st["py_rng"])
        np.random.set_state(st["np_rng"])
        self.gen.set_state(st["gen"])

    def save(self, final: bool = False) -> Path:
        _atomic_save(self.state(), self.out / "resume.pt")
        ce, ro = self.hp["ckpt_every"], self.hp["rollout"]
        if final or (self.steps // ce) > ((self.steps - ro) // ce):
            p = self.out / f"ckpt_{self.steps}.pt"
            _atomic_save({"net": self.net.state_dict(), "hparams": self.hp, "steps": self.steps,
                          "seed": self.seed, "fields": FIELDS, "sizes": SIZES, "yaw_bins": YAW_BINS,
                          "pitch_bins": PITCH_BINS, "obs_dim": OBS_DIM, "n_stack": N_STACK,
                          "reward_name": self.reward_name, "recipe": RECIPE_ID,
                          "recipe_sha256": self.recipe_sha256, "scales": self.scales}, p)
            return p
        return self.out / "resume.pt"

    # ------------------------------------------------------------ env
    def _env_reset(self) -> np.ndarray:
        x, _ = self.env.reset(seed=self.next_ep_seed)
        self.next_ep_seed += 1
        self._ep = self._new_ep()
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

    def _count(self, info: Mapping[str, Any], r: float) -> None:
        """Training log counters of the game's own outcomes (agent hits, damage, kills,
        deaths, shots). Read from contract events only; never a gate."""
        ep = self._ep
        ep["ret"] += r
        ep["len"] += 1
        from ..env import agent_credit_excluded
        for e in (info.get("obs") or {}).get("events", []) or []:
            t = e.get("type")
            if t == "death" and e.get("target") in ("self", None):
                ep["deaths"] += 1
            if e.get("source") != "self":
                continue
            if t == "weapon_fired":
                try:
                    ep["shots"] += float(e.get("amount") or 1.0)
                except (TypeError, ValueError):
                    ep["shots"] += 1
                continue
            if agent_credit_excluded(e):
                continue
            if t == "hit":
                ep["hits"] += 1
            elif t == "damage_dealt":
                try:
                    ep["dmg"] += float(e.get("amount") or 0.0)
                except (TypeError, ValueError):
                    pass
            elif t == "kill":
                ep["kills"] += 1

    # ------------------------------------------------------------ training
    def train(self, total_steps: int, max_wall_s: float,
              progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        t0 = time.time()
        stop_reason = self._run(total_steps, max_wall_s, progress, t0)
        ck = self.save(final=True)
        return {"stop_reason": stop_reason, "steps": self.steps, "updates": self.updates,
                "episodes": self.episodes, "relaunches": self.relaunches, "wall_s": round(time.time() - t0, 1),
                "final_checkpoint": str(ck), "final_checkpoint_sha256": file_sha256(ck),
                "reward": self.reward_name, "recipe": RECIPE_ID, "recipe_sha256": self.recipe_sha256}

    def _run(self, total_steps: int, max_wall_s: float, progress: Callable[[dict[str, Any]], None] | None,
             t0: float) -> str:
        hp = self.hp
        if self.env is None:
            try:
                self.env = self.make_env(self.seed)
                x = self._env_reset()
            except Exception as e:                      # noqa: BLE001  a failed first launch gets the retry
                x = self._relaunch(f"launch {type(e).__name__}: {e}")
        else:
            x = self._env_reset()
        stop_reason = "budget reached"
        try:
            while self.steps < total_steps:
                if time.time() - t0 >= max_wall_s:
                    stop_reason = "wall clock guard"
                    break
                lr = lr_at(self.steps, total_steps, hp["lr"])
                for g in self.opt.param_groups:
                    g["lr"] = lr
                n = hp["rollout"]
                X = np.zeros((n, OBS_DIM), np.float32)
                A = np.zeros((n, len(SIZES)), np.int64)
                LP, R, D, V = (np.zeros(n, np.float32) for _ in range(4))
                for i in range(n):
                    a, lp, v = self.net.sample(x)
                    X[i], A[i], LP[i], V[i] = x, a, lp, v
                    try:
                        x2, r, term, trunc, info = self.env.step(to_action(a))
                    except Exception as e:                       # a dropped host, not a lost run
                        x = self._relaunch(f"{type(e).__name__}: {e}")
                        R[i], D[i] = 0.0, 1.0
                        continue
                    R[i] = r
                    self._count(info, float(r))
                    self.steps += 1
                    done = term or trunc or self._ep["len"] >= hp["ep_len"]
                    D[i] = 1.0 if done else 0.0
                    if done:
                        self.episodes += 1
                        self.ep_returns.append(self._ep["ret"])
                        self.ep_stats.append({k: round(float(v_), 4) for k, v_ in self._ep.items()})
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
                last = self.ep_stats[-20:]

                def m(k: str) -> float | None:
                    return round(float(np.mean([s[k] for s in last])), 4) if last else None
                rec = {"steps": self.steps, "updates": self.updates, "wall_s": round(time.time() - t0, 1),
                       "episodes": self.episodes, "lr": round(lr, 8),
                       "ep_return_mean20": m("ret"), "hits_per_ep20": m("hits"), "dmg_per_ep20": m("dmg"),
                       "kills_per_ep20": m("kills"), "deaths_per_ep20": m("deaths"), "shots_per_ep20": m("shots"),
                       "rollout_reward_sum": round(float(R.sum()), 3),
                       "policy_loss": round(float(np.mean([s[0] for s in stats])), 4),
                       "value_loss": round(float(np.mean([s[1] for s in stats])), 4),
                       "entropy_mean_head": round(float(np.mean([s[2] for s in stats])), 4),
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


def measure_rate(make_env: Callable[[int], Any], seed: int, out_dir: Path, updates: int = 1,
                 log: Callable[[str], None] = print) -> dict[str, Any]:
    """Calibration for the WALL GUARD only (it never sets the budget): a throwaway H8 trainer
    (seed + 777, as P1b) runs ``updates`` updates; its weights are deleted."""
    tmp = Path(out_dir) / "calibration"
    tr = H8Trainer(make_env, tmp, seed=seed + 777, log=log)
    t0 = time.time()
    res = tr.train(total_steps=updates * tr.hp["rollout"], max_wall_s=1800.0)
    wall = time.time() - t0
    for p in tmp.glob("*.pt"):
        p.unlink()
    return {"steps": res["steps"], "wall_s_including_launch": round(wall, 1),
            "steps_per_s": round(res["steps"] / wall, 2) if wall > 0 else None, "relaunches": res["relaunches"]}


# =================================================================== evaluation body

class H8PilotPolicy:
    """An H8 checkpoint as a policy body for the bug tools (``reset(seed)`` and
    ``obs -> Action``), with the same two frame stack and the game's own scale from its
    capabilities. Reference: ``ufa.pilot.ppo_h8:H8PilotPolicy@ckpt=D:/x/ckpt.pt``."""

    name = "pilot_h8"

    def __init__(self, ckpt: str | Path, caps: Mapping[str, Any] | None = None, seed: int = 0,
                 greedy: bool = False, units_per_m_override: float | None = None) -> None:
        st = torch.load(Path(ckpt), weights_only=False)
        if st.get("recipe") != RECIPE_ID or list(st.get("sizes", [])) != SIZES:
            raise ValueError(f"{ckpt}: not an H8 checkpoint")
        if caps is not None:
            sc = scales_from_caps(caps, units_per_m_override)
        elif st.get("scales"):
            sc = st["scales"]
        else:
            raise ValueError("H8PilotPolicy needs the game's capabilities for its scale")
        if st.get("scales") and (abs(st["scales"]["pos_scale"] - sc["pos_scale"]) > 1e-9):
            raise ValueError(f"{ckpt}: trained at pos_scale {st['scales']['pos_scale']}, given {sc['pos_scale']}")
        self.scales = sc
        self.net = FactoredPolicyH8(hidden=st["hparams"]["hidden"])
        self.net.load_state_dict(st["net"])
        self.net.eval()
        self.ckpt, self.sha256 = str(ckpt), file_sha256(Path(ckpt))
        self.greedy = greedy
        self.stack = FrameStack(sc["pos_scale"], sc["vel_scale"])
        self.reset(seed)

    def reset(self, seed: int | None = None) -> None:
        if seed is not None:
            self.seed = int(seed)
        self.gen = torch.Generator().manual_seed(self.seed)
        self.stack.reset()

    @torch.no_grad()
    def __call__(self, obs: Mapping[str, Any]) -> Action:
        x = self.stack(obs)
        ds, _ = self.net.dist(torch.as_tensor(x, dtype=torch.float32)[None])
        if self.greedy:
            a = [int(d.probs.argmax(-1)) for d in ds]
        else:
            a = [int(torch.multinomial(d.probs[0], 1, generator=self.gen)) for d in ds]
        return to_action(a)
