"""Track mode: the action interface in which a network chooses the lead and owns the trigger.

Source: explorer D, ``ufa/reflex_explore/D/recipe.py`` (``ReflexAction``, ``ReflexFeatures``,
``ReflexReturn`` variant A) and ``toy_train.py`` (network, sampler, PPO), copied here so that R-1
is pinned by the hashes of this package and not by exploration code that may change. Two
deliberate differences from D, both required by the judgement:

1. The key debounce is NOT inside this interface. It is the one shared ``ufa.reflex.debounce``
   object that every arm acts through (JUDGEMENT 1.4). The features that read "steps since the
   body's own last switch and reload press" read that shared debounce's counters.
2. Settings are those of D's DESIGN.md section 3.4 ("as H9 except network 128, 128, learning
   rate 3e-4 annealed to a tenth and not to zero, rollout 4,096"), with H8's minibatch 512 and
   4 epochs (PILOT-H8-RECIPE.md rows 50 to 54). D's toy code used rollout 2,048 and minibatch
   256; the written recipe is followed, not the toy's settings.

The heads (H8's ten, with ``aim`` widened to a three way view mode, plus two track offset heads):

  view 0  free    the H8 yaw and pitch bins turn the view from where it is (H8's look control)
  view 1  track   the TRACK offset heads give an OFFSET from the bearing of the nearest perceived
                  enemy: the network chooses the lead and presses fire itself.

Track offset grid, amended 2026-11-15 by the R-1 review (P1-3), before any data. D's track view
reused the H8 look bins clamped to 9 degrees, so a network could lead by 0, 1, 3 or 9 degrees only,
while helper 2.0 leads by any amount up to 20 (``aim_v2.LEAD_MAX_DEG``) and the judgement measured
a median crossing of 5.5 and an upper quartile of 10.2 degrees per step. The grid is now 1 degree
apart from 0 to 10 and 2 degrees apart from 10 to 20 in yaw (31 values), 1 degree apart to 5 and
then 7 and 9 in pitch (15 values). The largest rounding error is 0.5 degree up to 10 and 1.0 degree
beyond, at or under the 1.0 degree aim noise both bodies carry and well inside the 3 degree window,
so the network can express every lead the rule applies to within less than the noise. The same 1.0 degree noise per axis as the helper is added, and the
                  layer's own 53.33 degree cap applies (the layer caps every look)
  view 2  macro   ``aim`` 1: the layer's aim helper, whichever version the run names (R-1
                  part 2 trains with the pinned 1.0, D's recipe as written)

Every output is an ordinary contract ``Action`` that goes through the REAL human-like layer, so
field of view, the two step delay, occlusion and the turn cap apply to it as to any body. It
reads ``obs["perceived"]`` only, never ``actors``.
"""
from __future__ import annotations

import json
import math
import random
import time
from pathlib import Path
from typing import Any, Callable, Mapping

import numpy as np
import torch
import torch.nn as nn

from ..aim import AIM_FIRE_TOL_DEG, AIM_MAX_TURN_DEG_S, AIM_SIGMA_DEG, AimMacro, cap_look, perceivable_targets
from ..contract import STEP_S, Action, wrap_deg
from ..env import agent_credit_excluded, vectorise
from .debounce import SWITCH_STEPS, RELOAD_STEPS, KeyDebounce

RECIPE_ID = "R1-track-v2 (from D1-draft; track offset grid to 20 deg, review P1-3)"

YAW_BINS: tuple[float, ...] = (0.0, 1.0, -1.0, 3.0, -3.0, 9.0, -9.0, 27.0, -27.0, 53.0, -53.0)   # H8
PITCH_BINS: tuple[float, ...] = (0.0, 1.0, -1.0, 3.0, -3.0, 9.0, -9.0)                           # H8
_TY = tuple(range(1, 11)) + (12, 14, 16, 18, 20)
TRACK_YAW_BINS: tuple[float, ...] = (0.0,) + tuple(float(x * s) for x in _TY for s in (1, -1))       # 31
_TP = (1, 2, 3, 4, 5, 7, 9)
TRACK_PITCH_BINS: tuple[float, ...] = (0.0,) + tuple(float(x * s) for x in _TP for s in (1, -1))     # 15
TRACK_OFFSET_MAX_DEG: float = 20.0         # aim_v2.LEAD_MAX_DEG: the rule's largest lead
VIEW_FREE, VIEW_TRACK, VIEW_MACRO = 0, 1, 2
FIELDS: list[str] = ["move", "view", "look_yaw", "look_pitch", "fire", "jump", "crouch", "reload", "use",
                     "next_weapon", "track_yaw", "track_pitch"]
SIZES: list[int] = [5, 3, len(YAW_BINS), len(PITCH_BINS), 2, 2, 2, 2, 2, 2, len(TRACK_YAW_BINS),
                    len(TRACK_PITCH_BINS)]
RARE_P: dict[str, float] = {"reload": 0.02, "use": 0.02, "next_weapon": 0.02, "jump": 0.05}     # D 3.1
VIEW_PRIOR: tuple[float, float, float] = (0.25, 0.50, 0.25)                                      # D recipe.py
TURN_CAP_DEG: float = AIM_MAX_TURN_DEG_S * STEP_S

HP: dict[str, Any] = {"rollout": 4096, "minibatch": 512, "epochs": 4, "lr": 3e-4, "lr_floor_frac": 0.1,
                      "gamma": 0.99, "lam": 0.95, "clip": 0.2, "ent": 0.01, "vf": 0.5, "grad": 0.5, "hidden": 128,
                      "ep_len": 1000}
R_HIT, R_DMG, R_KILL, R_STEP = 0.20, 0.02, 5.0, -0.001      # H9 no_death return (D 3.3 variant A)
FEATURE_DIM = 16


def initial_logit_bias() -> dict[int, list[float]]:
    out: dict[int, list[float]] = {}
    for name, p in RARE_P.items():
        out[FIELDS.index(name)] = [0.0, math.log(p / (1.0 - p))]
    out[FIELDS.index("view")] = [math.log(p) for p in VIEW_PRIOR]
    return out


# ====================================================================== action
class TrackAction:
    """Head indices -> contract ``Action``. One per body and episode; ``reset(seed)`` each episode."""

    def __init__(self, caps: Mapping[str, Any] | None = None, *, seed: int = 0, sigma_deg: float = AIM_SIGMA_DEG) -> None:
        self.sigma_deg = float(sigma_deg)
        self.geom = AimMacro(0, sigma_deg=0.0).configure(caps)       # eye, point, target choice only
        self.fire_release = bool((caps or {}).get("fire_release"))
        self.counters = {"steps": 0, "track_steps": 0, "track_with_target": 0, "macro_steps": 0, "fire_released": 0}
        self.reset(seed)

    def reset(self, seed: int) -> None:
        self.rng = random.Random(f"r1-track-{int(seed)}")
        self.fired_last = False
        self.last: dict[str, Any] = {}

    def target(self, obs: Mapping[str, Any] | None) -> dict[str, Any] | None:
        """The nearest perceived enemy as the aim macro chooses it, with the view error. Never
        falls back to ``actors``: without ``perceived`` there is no target."""
        if not obs or obs.get("perceived") is None:
            return None
        t = self.geom.select(obs)
        if t is None:
            return None
        s = obs["self"]
        t["yaw_err"] = wrap_deg(t["yaw_deg"] - float(s["yaw_deg"]))
        t["pitch_err"] = t["pitch_deg"] - float(s["pitch_deg"])
        return t

    def __call__(self, heads: list[int] | tuple[int, ...], obs: Mapping[str, Any] | None) -> Action:
        d = dict(zip(FIELDS, (int(x) for x in heads)))
        self.counters["steps"] += 1
        view = d["view"]
        dy, dp = YAW_BINS[d["look_yaw"]], PITCH_BINS[d["look_pitch"]]
        fire, aim = d["fire"], 0
        look: tuple[float, float] | None = None if (dy == 0.0 and dp == 0.0) else (dy, dp)
        self.last = {"view": view, "target": None}
        if view == VIEW_MACRO:
            aim = 1
            self.counters["macro_steps"] += 1
        elif view == VIEW_TRACK:
            self.counters["track_steps"] += 1
            t = self.target(obs)
            if t is not None:
                self.counters["track_with_target"] += 1
                oy = TRACK_YAW_BINS[d["track_yaw"]]
                op = TRACK_PITCH_BINS[d["track_pitch"]]
                gy = self.rng.gauss(0.0, self.sigma_deg) if self.sigma_deg > 0 else 0.0
                gp = self.rng.gauss(0.0, self.sigma_deg) if self.sigma_deg > 0 else 0.0
                look, capped = cap_look((t["yaw_err"] + oy + gy, t["pitch_err"] + op + gp), TURN_CAP_DEG)
                self.last = {"view": view, "target": t["actor"].get("id"), "offset": [oy, op],
                             "look": [round(look[0], 4), round(look[1], 4)], "capped": capped}
        needs = ((obs or {}).get("extra") or {}).get("fire_needs_release")
        click = bool(needs) if isinstance(needs, bool) else self.fire_release
        if aim == 0 and click and fire and self.fired_last:
            fire = 0
            self.counters["fire_released"] += 1
        self.fired_last = bool(fire) and aim == 0
        return Action(move=d["move"], turn=0, pitch=0, fire=fire, jump=d["jump"], crouch=d["crouch"],
                      reload=d["reload"], use=d["use"], next_weapon=d["next_weapon"], aim=aim, look=look)


# ====================================================================== observation
_NO_TARGET = (0.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0)


class TrackFeatures:
    """D's sixteen floats (recipe.py ``ReflexFeatures``), with 11 and 12 read from the shared
    debounce. Every value comes from ``perceived``, ``self`` or the body's own presses."""

    def __init__(self, pos_scale: float = 50.0) -> None:
        self.pos_scale = float(pos_scale)
        self.reset()

    def reset(self) -> None:
        self._prev: tuple[Any, float, float] | None = None
        self._last_seen: tuple[float, float, float] | None = None
        self._since_seen = 10 ** 6

    def __call__(self, obs: Mapping[str, Any], act: TrackAction, deb: KeyDebounce) -> list[float]:
        t = act.target(obs)
        s = obs.get("self") or {}
        v = [0.0] * FEATURE_DIM
        if t is None:
            v[0:8] = _NO_TARGET
            self._prev = None
            self._since_seen += 1
        else:
            ye, pe = math.radians(t["yaw_err"]), t["pitch_err"]
            my = mp = 0.0
            tid = t["actor"].get("id")
            if self._prev is not None and self._prev[0] == tid:
                my = wrap_deg(t["yaw_deg"] - self._prev[1])
                mp = t["pitch_deg"] - self._prev[2]
            self._prev = (tid, t["yaw_deg"], t["pitch_deg"])
            n = len(perceivable_targets({"perceived": obs.get("perceived") or []}))
            v[0:8] = [1.0, math.sin(ye), math.cos(ye), max(-1.0, min(1.0, pe / 90.0)),
                      min(1.0, t["dist"] / self.pos_scale), max(-1.0, min(1.0, my / 10.0)),
                      max(-1.0, min(1.0, mp / 10.0)), min(1.0, n / 4.0)]
            self._last_seen = tuple(act.geom.point(t["actor"]))          # type: ignore[assignment]
            self._since_seen = 0
            v[15] = 1.0 if math.hypot(t["yaw_err"], pe) <= AIM_FIRE_TOL_DEG else 0.0
        if self._last_seen is not None and s.get("pos") is not None:
            b = math.degrees(math.atan2(self._last_seen[1] - s["pos"][1], self._last_seen[0] - s["pos"][0]))
            e = math.radians(wrap_deg(b - float(s.get("yaw_deg") or 0.0)))
            v[8] = math.exp(-self._since_seen / 8.0)
            v[9], v[10] = math.sin(e), math.cos(e)
        else:
            v[9], v[10] = 0.0, 1.0
        v[11] = min(1.0, deb.since_switch / float(SWITCH_STEPS))
        v[12] = min(1.0, deb.since_reload / float(RELOAD_STEPS))
        needs = (obs.get("extra") or {}).get("fire_needs_release")
        v[13] = 1.0 if (needs is True or (needs is None and act.fire_release)) else 0.0
        v[14] = 1.0 if act.fired_last else 0.0
        return v


def event_return(obs: Mapping[str, Any]) -> float:
    """H9's ``no_death`` return on the contract's own events (D 3.3 variant A). No aim term."""
    r = R_STEP
    for e in obs.get("events", []) or []:
        t = e.get("type")
        if t == "death" or e.get("source") != "self" or agent_credit_excluded(e):
            continue
        if t == "hit":
            r += R_HIT
        elif t == "damage_dealt":
            try:
                amt = float(e.get("amount") or 0.0)
            except (TypeError, ValueError):
                amt = 0.0
            r += R_DMG * (amt if math.isfinite(amt) else 0.0)
        elif t == "kill":
            r += R_KILL
    return r


class TrackBody:
    """Observation vector (88 of ``vectorise`` plus 16, two frames: 208), head sizes, heads -> Action."""

    sizes = list(SIZES)

    def __init__(self, caps: Mapping[str, Any] | None, deb: KeyDebounce, pos_scale: float = 50.0,
                 vel_scale: float = 10.0) -> None:
        self.pos_scale, self.vel_scale = float(pos_scale), float(vel_scale)
        self.action = TrackAction(caps)
        self.feat = TrackFeatures(pos_scale)
        self.deb = deb
        self.prev: np.ndarray | None = None
        self.bias = initial_logit_bias()

    def reset(self, seed: int) -> None:
        self.action.reset(seed)
        self.feat.reset()
        self.prev = None

    def vec(self, obs: Mapping[str, Any]) -> np.ndarray:
        f = np.concatenate([vectorise(obs, pos_scale=self.pos_scale, vel_scale=self.vel_scale, use_perceived=True),
                            np.asarray(self.feat(obs, self.action, self.deb), dtype=np.float32)])
        p = f if self.prev is None else self.prev
        self.prev = f
        return np.concatenate([f, p]).astype(np.float32)

    def act(self, heads: list[int], obs: Mapping[str, Any]) -> Action:
        return self.action(heads, obs)


# ====================================================================== network
class Net(nn.Module):
    def __init__(self, obs_dim: int, sizes: list[int], bias: Mapping[int, list[float]], hidden: int = HP["hidden"]) -> None:
        super().__init__()
        self.sizes = list(sizes)
        self.body = nn.Sequential(nn.Linear(obs_dim, hidden), nn.Tanh(), nn.Linear(hidden, hidden), nn.Tanh())
        self.pi = nn.Linear(hidden, sum(sizes))
        self.v = nn.Linear(hidden, 1)
        nn.init.orthogonal_(self.pi.weight, 0.01)
        nn.init.zeros_(self.pi.bias)
        with torch.no_grad():
            off = 0
            for i, n in enumerate(sizes):
                if i in bias:
                    self.pi.bias[off:off + n] = torch.tensor(bias[i], dtype=torch.float32)
                off += n

    def dists(self, x: torch.Tensor):
        z = self.body(x)
        logits = torch.split(self.pi(z), self.sizes, dim=-1)
        return [torch.distributions.Categorical(logits=l) for l in logits], self.v(z).squeeze(-1)


def sample(net: Net, x: np.ndarray, rng: np.random.Generator) -> tuple[list[int], float, float]:
    """One draw from the factored heads: (indices, log probability, value)."""
    with torch.no_grad():
        z = net.body(torch.as_tensor(x, dtype=torch.float32).unsqueeze(0))
        logits = net.pi(z)[0].numpy()
        v = float(net.v(z))
    out, lp, off = [], 0.0, 0
    for n in net.sizes:
        l = logits[off:off + n].astype(np.float64)
        l -= l.max()
        p = np.exp(l)
        p /= p.sum()
        i = min(int(np.searchsorted(np.cumsum(p), rng.random(), side="right")), n - 1)
        out.append(i)
        lp += math.log(p[i])
        off += n
    return out, lp, v


def budget_steps(steps: int) -> int:
    """Whole rollouts, rounded down as H8 rounded 5,000,000 to 4,997,120 (1,000,000 -> 999,424)."""
    return (int(steps) // HP["rollout"]) * HP["rollout"]


# ====================================================================== training
class StopRequested(Exception):
    """Raised at a rollout boundary when the run must stop (STOP file, memory, machine)."""


class Runner:
    """One environment (a launched layer), one body, the shared debounce, episode seeds from a plan.

    ``env`` resolves ``aim`` itself (a human-like layer). ``episode_seed(k)`` gives the seed of the
    k-th training episode; ``writer(k, seed)`` opens a stream writer or returns None."""

    def __init__(self, env: Any, body: TrackBody, deb: KeyDebounce, episode_seed: Callable[[int], int],
                 start_episode: int = 0, writer: Callable[[int, int], Any] | None = None) -> None:
        self.env, self.body, self.deb = env, body, deb
        self.episode_seed, self.ep = episode_seed, int(start_episode)
        self.writer_factory = writer
        self.writer = None
        self.terminal = False
        self.stats = {"hits": 0, "kills": 0, "shots": 0, "damage": 0.0, "episodes": 0}
        self._reset()

    def _reset(self) -> None:
        if self.writer is not None:
            self.writer.close()
        s = self.episode_seed(self.ep)
        self.seed = s
        self.deb.reset()
        self.body.reset(s)
        self.obs = self.env.reset(s)
        self.writer = self.writer_factory(self.ep, s) if self.writer_factory else None
        if self.writer is not None:
            self.writer.row(0, self.obs, None)
        self.x = self.body.vec(self.obs)
        self.t = 0
        self.ep += 1
        self.stats["episodes"] += 1

    def step(self, heads: list[int]) -> tuple[float, bool]:
        a = self.deb.filter(self.body.act(heads, self.obs), self.obs)
        self.obs, ev = self.env.step(a)
        applied = getattr(self.env, "last_applied", None) or a
        self.t += 1
        if self.writer is not None:
            self.writer.row(self.t, self.obs, applied.to_dict(), extra={"heads": list(heads),
                                                                         "debounce": dict(self.deb.last)})
        for e in ev or []:
            if e.get("source") != "self" or agent_credit_excluded(e):
                continue
            k = {"hit": "hits", "kill": "kills", "weapon_fired": "shots"}.get(e.get("type"))
            if k:
                self.stats[k] += 1
            elif e.get("type") == "damage_dealt":
                self.stats["damage"] += float(e.get("amount") or 0.0)
        r = event_return(self.obs)
        self.x = self.body.vec(self.obs)
        self.terminal = bool((self.obs.get("episode") or {}).get("done"))
        return r, (self.terminal or self.t >= HP["ep_len"])

    def close(self) -> None:
        if self.writer is not None:
            self.writer.close()
            self.writer = None


def train(runner: Runner, seed: int, steps: int, ckpt: Path, log: Callable[[str], None] = print,
          should_stop: Callable[[], str | None] = lambda: None) -> dict[str, Any]:
    """PPO, resumable from ``ckpt`` (written after EVERY update, atomically). ``should_stop`` is read
    at every rollout boundary; a reason stops the run with the state of the last whole update saved
    and raises ``StopRequested``. Returns the final state dict."""
    target = budget_steps(steps)
    torch.manual_seed(seed)
    net = Net(runner.x.size, runner.body.sizes, runner.body.bias)
    opt = torch.optim.Adam(net.parameters(), lr=HP["lr"], eps=1e-5)
    init_state = {k: v.clone() for k, v in net.state_dict().items()}
    hist: list[dict[str, Any]] = []
    done_steps, updates = 0, 0
    if ckpt.exists():
        st = torch.load(ckpt, weights_only=False)
        if st["seed"] != seed or st["sizes"] != runner.body.sizes or st["recipe"] != RECIPE_ID:
            raise ValueError(f"{ckpt} belongs to another run")
        net.load_state_dict(st["net"])
        opt.load_state_dict(st["opt"])
        hist, done_steps, updates, init_state = st["hist"], st["steps"], st["updates"], st["init"]
        log(f"resumed {ckpt} at {done_steps} steps, episode {st['next_episode']}")
    rng = np.random.default_rng([seed, done_steps])

    def save() -> dict[str, Any]:
        st = {"seed": seed, "sizes": runner.body.sizes, "steps": done_steps, "updates": updates,
              "net": net.state_dict(), "opt": opt.state_dict(), "hist": hist, "init": init_state,
              "recipe": RECIPE_ID, "hp": HP, "target_steps": target, "next_episode": runner.ep,
              "saved": time.strftime("%Y-%m-%d %H:%M:%S")}
        tmp = Path(str(ckpt) + ".tmp")
        torch.save(st, tmp)
        tmp.replace(ckpt)
        return st

    n = HP["rollout"]
    st: dict[str, Any] = {}
    while done_steps < target:
        why = should_stop()
        if why:
            save()
            raise StopRequested(why)
        X = np.zeros((n, runner.x.size), dtype=np.float32)
        A = np.zeros((n, len(runner.body.sizes)), dtype=np.int64)
        LP, V, Rw, NV, CUT = (np.zeros(n, dtype=np.float32) for _ in range(5))
        s0 = dict(runner.stats)
        for i in range(n):
            heads, lp, v = sample(net, runner.x, rng)
            X[i], A[i], LP[i], V[i] = runner.x, heads, lp, v
            r, trunc = runner.step(heads)
            Rw[i] = r
            if trunc or i == n - 1:
                if not (trunc and runner.terminal):      # a time limit is not an end: bootstrap (H9 A1)
                    with torch.no_grad():
                        NV[i] = float(net.dists(torch.as_tensor(runner.x).unsqueeze(0))[1])
                CUT[i] = 1.0
                if trunc:
                    runner._reset()
        adv = np.zeros(n, dtype=np.float32)
        last = 0.0
        for i in reversed(range(n)):
            nv = NV[i] if CUT[i] else V[i + 1]
            delta = Rw[i] + HP["gamma"] * nv - V[i]
            last = delta + (0.0 if CUT[i] else HP["gamma"] * HP["lam"] * last)
            adv[i] = last
        ret = adv + V
        tx, ta = torch.as_tensor(X), torch.as_tensor(A)
        tlp, tadv, tret = torch.as_tensor(LP), torch.as_tensor(adv), torch.as_tensor(ret)
        tadv = (tadv - tadv.mean()) / (tadv.std() + 1e-8)
        frac = 1.0 - done_steps / target
        for g in opt.param_groups:
            g["lr"] = HP["lr"] * max(HP["lr_floor_frac"], frac)
        for _ in range(HP["epochs"]):
            perm = torch.randperm(n)
            for s in range(0, n, HP["minibatch"]):
                idx = perm[s:s + HP["minibatch"]]
                ds, v = net.dists(tx[idx])
                lp = sum(d.log_prob(ta[idx, j]) for j, d in enumerate(ds))
                ent = sum(d.entropy() for d in ds) / len(ds)
                ratio = torch.exp(lp - tlp[idx])
                pl = -torch.min(ratio * tadv[idx], torch.clamp(ratio, 1 - HP["clip"], 1 + HP["clip"]) * tadv[idx]).mean()
                loss = pl + HP["vf"] * (tret[idx] - v).pow(2).mean() - HP["ent"] * ent.mean()
                opt.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(net.parameters(), HP["grad"])
                opt.step()
        done_steps += n
        updates += 1
        row = {"steps": done_steps, "updates": updates, "reward_sum": round(float(Rw.sum()), 4),
               **{k: round(runner.stats[k] - s0[k], 3) for k in ("hits", "kills", "shots", "damage", "episodes")}}
        hist.append(row)
        st = save()
        if updates % 10 == 0 or done_steps >= target:
            log(json.dumps(row))
    if not st:
        st = save()
    return st


def load_net(ckpt: Path, untrained: bool = False) -> tuple[Net, dict[str, Any]]:
    """The trained network of a checkpoint, or with ``untrained`` the SAME network before its first
    update (its own untrained self, the noise control)."""
    st = torch.load(Path(ckpt), weights_only=False)
    net = Net(st["net"]["body.0.weight"].shape[1], st["sizes"], {})
    net.load_state_dict(st["init"] if untrained else st["net"])
    net.eval()
    return net, st
