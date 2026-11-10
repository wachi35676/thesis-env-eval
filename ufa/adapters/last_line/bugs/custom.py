"""Per-game gates, oracles and sabotage routes for the Last Line armed set (rollout
2026-11-08, ROLLOUT-RULES-2026-11-08.md).

Registered with ``ufa.bugs`` (API.md section 6). Every gate and oracle reads the canonical
observation only, uses game time or the game's own tick arithmetic only, never reads the
armed list, and names the trigger body from the game's own data. Rule values come from
``params.json`` (each with its source line in the shipped TypeScript). Where an oracle
reproduces the game's arithmetic it does the same IEEE double operations in the same order,
so every tolerance stays at the strictest default (0).

Sabotage routes are ``callable`` hooks ``fn(adapter, obs, step)``. The game runs inside the
Node harness, which has no admin channel, so each route is a ``SAB-`` selftest block (route
``patch``) on the sabotage build instead, armed only there. See the spec.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, get_path, num


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _enemy_hits(s: Stream, t: int) -> list:
    """damage_taken events on the agent from another actor (not the safe zone)."""
    return [e for e in s.events(t, "damage_taken", target=AGENT)
            if e.get("source") not in (None, AGENT) and get_path(e, "detail.zone") is not True]


def _own_pickup(s: Stream, t: int) -> bool:
    return bool(s.events(t, "pickup", source=AGENT))


# ====================================================================== gates

def gate_armored(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent holds armour during step t: armour above 0 at observation t-1, or an own
    pickup in step t (armour only rises by a pickup, InventorySystem.pickArmor)."""
    out = []
    for t in range(1, len(s)):
        a0 = num(s.me(t - 1).get("armor"))
        if s.alive(t - 1) and ((a0 is not None and a0 > 0) or _own_pickup(s, t)):
            out.append(t)
    return out


def gate_armor_hit(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent holds armour (as ``LL_ARMORED``) and takes a hit from another actor in the
    same step."""
    arm = set(gate_armored(s, P, cfg))
    return [t for t in range(1, len(s)) if t in arm and _enemy_hits(s, t)]


def gate_last_round(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent holds fire on its last round: fire held in step t, alive, the same weapon at
    t-1 and t, and the magazine reading 1 at observation t-1."""
    out = []
    for t in range(1, len(s)):
        m0, m1 = s.me(t - 1), s.me(t)
        if (int(s.action(t).get("fire", 0)) == 1 and m0.get("alive") and m0.get("ammo_mag") == 1
                and m0.get("weapon") is not None and m0.get("weapon") == m1.get("weapon")):
            out.append(t)
    return out


# ====================================================================== oracles

def oracle_dmg_zero(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """DMG symptom: an agent hit on a live actor removes no health. The game only applies
    damage above 0 (DamageSystem.canApplyDamage) and its health damage after armour and
    helmet is at least 0.8 x 0.45 of the raw damage, so every own damage_dealt amount is
    above 0 in the shipped rule."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        for e in s.events(t, "damage_dealt", source=AGENT):
            a = num(e.get("amount"))
            if a is not None and a <= 0:
                out.append(_f(s, t, AGENT, "no_health_damage", target=e.get("target"), amount=a))
    return out


def oracle_armor(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """LAT symptom: armour does not absorb. On a step where another actor's hit lands on the
    agent while its armour is above 0 at observation t-1, with no own pickup in the step,
    the armour must fall (rules/damage.ts calculateProtectedDamage takes min(armour,
    reduced x rate) from it, and that share is above 0 for every weapon). Safe zone damage
    bypasses armour by the game's rule and is not judged."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not _enemy_hits(s, t) or not (s.alive(t - 1) and s.alive(t)) or _own_pickup(s, t):
            continue
        a0, a1 = num(s.me(t - 1).get("armor")), num(s.me(t).get("armor"))
        if a0 is None or a1 is None or a0 <= 0:
            continue
        if a1 >= a0:
            out.append(_f(s, t, AGENT, "armor_not_absorbed", armor_before=a0, armor_after=a1))
    return out


def oracle_gravity(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """COL symptom: the agent's vertical velocity falls faster than gravity allows. The
    lowest vertical velocity the shipped rule allows after one control step is
    min(v0, 0) - GRAVITY x dt, applied once per tick (MovementSystem.moveVertically; a
    landing, a jump or a ceiling only raise it), in the game's order of operations."""
    g = float(P.need("gravity"))
    dt = float(P.need("sim.dt"))
    n = int(P.need("sim.ticks_per_step"))
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)):
            continue
        v0, v1 = s.me(t - 1).get("vel"), s.me(t).get("vel")
        if not isinstance(v0, list) or not isinstance(v1, list) or len(v0) != 3 or len(v1) != 3:
            continue
        lo = min(float(v0[2]), 0.0)
        for _ in range(n):
            lo -= g * dt
        if float(v1[2]) < lo:
            out.append(_f(s, t, AGENT, "fall_faster", vz_before=v0[2], vz_after=v1[2], lower_bound=lo))
    return out


def oracle_bounds(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """COL symptom: the agent stands outside the map's own clamp, |x| or |z| (game frame)
    above MAP_HALF_SIZE - ACTOR_RADIUS (MovementSystem.moveAxis). Rising edge only."""
    lim = float(P.need("map.half_size")) - float(P.need("map.actor_radius"))
    out: list[Firing] = []
    was = False
    for t in range(len(s)):
        p = s.me(t).get("pos")
        if not s.alive(t) or not isinstance(p, list) or len(p) != 3:
            was = False
            continue
        on = abs(float(p[0])) > lim or abs(float(p[1])) > lim
        if on and not was:
            out.append(_f(s, t, AGENT, "out_of_bounds", pos=p, limit=lim))
        was = on
    return out


for _n, _fn in (("LL_ARMORED", gate_armored), ("LL_ARMOR_HIT", gate_armor_hit), ("LL_LAST_ROUND", gate_last_round)):
    register_gate(_n, _fn, replace=True)
for _n, _fn in (("LL_DMG_ZERO", oracle_dmg_zero), ("LL_ARMOR", oracle_armor), ("LL_GRAVITY", oracle_gravity),
                ("LL_BOUNDS", oracle_bounds)):
    register_oracle(_n, _fn, replace=True)


def memguard() -> None:
    """Launch preflight. The shared runner already refuses below 4 GB available and 10 GB
    commit; the harness is one Node process."""
    return None


# ====================================================================== build copies

def prepare(spec_path: str, build: bool = True) -> dict:
    """Copy the hook-only working copy's ``src`` into the patched and sabotage copies, write
    the blocks, then bundle each copy with the same esbuild command and binary the adapter's
    hook uses (``hook/apply_hook.py``), into ``<copy>/harness.mjs``."""
    import shutil
    import subprocess

    from ufa.adapters.last_line.hook import apply_hook
    from ufa.bugs import patchctl
    from ufa.bugs.spec import load_armed_set
    aset = load_armed_set(spec_path)
    cps = patchctl.copies(aset)
    src = Path(cps["hook_only"])
    out: dict[str, Any] = {}
    for tgt in ("patched", "sabotage"):
        root = Path(cps[tgt])
        root.mkdir(parents=True, exist_ok=True)
        if (root / "src").exists():
            shutil.rmtree(root / "src")
        shutil.copytree(src / "src", root / "src")
        out[tgt] = patchctl.apply(aset, target=tgt)
        if build:
            r = subprocess.run([str(apply_hook.ESBUILD), str(root / "src" / "ufa" / "harness.ts"), "--bundle",
                                "--platform=node", "--format=esm", "--target=node22",
                                f"--outfile={root / 'harness.mjs'}", "--log-level=warning"],
                               capture_output=True, text=True, cwd=str(root))
            out[tgt + "_build"] = {"returncode": r.returncode, "stderr_tail": r.stderr[-1500:]}
    return json.loads(json.dumps(out, default=str))


# ====================================================================== sabotage policy

class HoldFire:
    """Sabotage-leg body that only holds the trigger (never used in an evaluation leg)."""
    name = "hold_fire"

    def __init__(self, caps: Any = None, **kw: Any) -> None:
        self.caps = caps

    def reset(self, seed: int) -> None:
        return None

    def __call__(self, obs: Any) -> Any:
        from ufa.contract import Action
        return Action(fire=1)
