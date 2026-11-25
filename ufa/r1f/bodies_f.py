"""R-1e's evaluation bodies (design section 6). Each is a policy ``obs -> Action`` with ``reset(seed)``, played
through the harness (wander, reload, respawn, restart) like every other body. The harness never calls a body on a
dead step.

  random           uniform random look and fire heads, through the same view (so the same aim noise)
  net_untrained    seed 4401's network before any training ("untrained"), most likely action per head
  net              a trained shared network, most likely action per head
  rule             the trained network with the rule aiming and firing whenever an enemy is perceived
  rule_untrained   the untrained network with the rule (the fixed arm)

The networks never send ``aim`` and never turn by code toward an enemy (H324, H348): their action set is plain look
and fire (``view_e``). A rule copy is R-1d's ``RuleAim`` pattern: on every alive step on which an enemy is
perceived, aim helper 2.0 (``plan.RULE_VERSION``) takes the view and trigger (``rule_aim_override``); otherwise the
network's own turn and fire are sent. ``aim_version(kind)`` says which helper the layer must carry.

``greedy`` False samples (training); evaluation takes the most likely value of every head (answer 6).
"""
from __future__ import annotations

import random
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from ..contract import Action
from ..reflex import bodies as R
from . import plan_f as P
from .view_f import HEAD_SIZES, ViewE

KINDS = ("random", "net_untrained", "net", "rule", "rule_untrained")


class BodyE:
    """A body: a ``ViewE`` plus a head chooser. ``reset(seed)`` then ``__call__(obs) -> Action``."""

    def __init__(self, name: str, kind: str, view: ViewE, choose: Any, aim_ver: str) -> None:
        self.name, self.kind, self.view, self.choose, self.aim_version = name, kind, view, choose, aim_ver
        self.info: dict[str, Any] = {}
        self.reset(0)

    def reset(self, seed: int) -> None:
        self.view.reset(seed)
        self.rng = np.random.default_rng([int(seed), 77])
        self.rrng = random.Random(f"r1e-random-{int(seed)}")

    def __call__(self, obs: Mapping[str, Any]) -> Action:
        x = self.view.vec(obs) if self.kind != "random" else None
        if self.kind == "random":
            heads = [self.rrng.randrange(n) for n in HEAD_SIZES]
            self.view.vec(obs)                       # keeps the frame memory and the shot memory comparable
        else:
            heads = self.choose(x, self.rng)
        self.info = {"heads": list(heads)}
        a = self.view.act(heads, obs)
        if self.kind in ("rule", "rule_untrained"):
            a, used = R.rule_aim_override(a, obs)
            if used:
                self.info["rule_aim"] = True
        return a

    def dead_step(self) -> None:
        self.view.dead_step()


def aim_version(kind: str) -> str:
    return P.RULE_VERSION if kind in ("rule", "rule_untrained") else "1.0"


def make_body(name: str, kind: str, caps: Mapping[str, Any], seed: int = 0, *, ckpt: str | Path | None = None,
              greedy: bool = True) -> BodyE:
    from ..pilot.shared import scales_from_caps
    from .recipe_f import greedy as _greedy, load_net
    if kind not in KINDS:
        raise ValueError(kind)
    if kind != "random" and ckpt is None:
        raise ValueError(f"{name} needs a checkpoint")
    sc = scales_from_caps(caps)
    view = ViewE(caps, sc["pos_scale"])
    if kind == "random":
        return BodyE(name, kind, view, None, aim_version(kind))
    net, _ = load_net(Path(ckpt), untrained=kind in ("net_untrained", "rule_untrained"))
    if greedy:
        def choose(x: np.ndarray, rng: Any) -> list[int]:
            return _greedy(net, x)
    else:
        from ..reflex.track import sample

        def choose(x: np.ndarray, rng: Any) -> list[int]:
            return sample(net, x, rng)[0]
    return BodyE(name, kind, view, choose, aim_version(kind))
