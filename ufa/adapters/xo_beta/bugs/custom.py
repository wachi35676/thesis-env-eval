"""Per-game gates, oracles and build helper for the Xo Beta armed set (rollout 2026-11-08,
ROLLOUT-RULES-2026-11-08.md).

Registered with ``ufa.bugs`` (API.md section 6). Every gate and oracle reads the canonical
observation only, never reads the armed list, and names the trigger body from the game's own
data. Sabotage routes are ``SAB-`` selftest blocks (route ``patch``) on the sabotage copy,
because the bridge runs the game's own Match in Node with no admin channel reachable from a
step. The agent is the only actor without a bot personality in a solo match
(``roster.ts`` personalityForRosterEntry returns null for a non-bot entry), which is how the
guarded blocks name it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, get_path, num

NOT_GUNS = (None, "fists")


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


# ====================================================================== gates

def gate_headshot_hit(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a head hit with a gun (the game's own headshot flag) on a live
    opponent."""
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "hit", source=AGENT):
            a = s.actor(t - 1, e.get("target"))
            if (get_path(e, "detail.headshot") is True and get_path(e, "detail.weapon") not in NOT_GUNS
                    and (a is None or a.get("alive") is not False)):
                out.append(t)
                break
    return out


def gate_chest_open(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent opens a chest (the game's chestOpened event for the agent)."""
    return [t for t in range(1, len(s))
            if any(get_path(e, "detail.kind") == "chest_opened" for e in s.events(t, "objective", source=AGENT))]


def gate_armed(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent holds a gun during step t: a gun selected at observation t-1, or an own
    pickup in step t (the agent starts unarmed and every gun is looted)."""
    return [t for t in range(1, len(s))
            if s.alive(t - 1) and (s.me(t - 1).get("weapon") not in NOT_GUNS or s.events(t, "pickup", source=AGENT))]


def gate_gun_hit(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a gun hit (hit event whose weapon is a gun) on a live opponent."""
    out = []
    for t in range(1, len(s)):
        if any(get_path(e, "detail.weapon") not in NOT_GUNS for e in s.events(t, "hit", source=AGENT)):
            out.append(t)
    return out


# ====================================================================== oracles

def oracle_dmg_zero(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """DMG symptom: an agent hit removes nothing from an opponent who is still alive at the end
    of the step. Actor.applyDamage deals min(shield, d) plus min(health, rest), above 0 for any
    live target and a damage above 0 (distance falloff keeps it above 0)."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        for e in s.events(t, "damage_dealt", source=AGENT):
            a = num(e.get("amount"))
            tgt = s.actor(t, e.get("target"))
            if a is not None and a <= 0 and tgt is not None and tgt.get("alive"):
                out.append(_f(s, t, AGENT, "no_damage", target=e.get("target"), amount=a))
    return out


def oracle_chest_reopen(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """OBJ symptom: a chest the agent opened opens again (Match.tryInteract marks a chest
    opened and nearestInteractableChest never offers an opened chest)."""
    seen: set = set()
    out: list[Firing] = []
    for t in range(1, len(s)):
        for e in s.events(t, "objective"):
            if get_path(e, "detail.kind") != "chest_opened":
                continue
            cid = e.get("target")
            if cid in seen:
                out.append(_f(s, t, e.get("source"), "chest_reopened", chest=cid))
            seen.add(cid)
    return out


def oracle_damage_stat(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """RP symptom: the agent's damage statistic does not follow its hits. The game adds each
    hit's dealt amount to ``stats.damageDealt`` (combat.ts, gun and melee paths), the bridge
    reports both, so ``extra.stats.dmg`` at t equals its value at t-1 plus the step's own
    damage_dealt amounts added in event order, exactly."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        d0, d1 = num(s.get(t - 1, "extra.stats.dmg")), num(s.get(t, "extra.stats.dmg"))
        if d0 is None or d1 is None:
            continue
        d = d0
        for e in s.events(t, "damage_dealt", source=AGENT):
            a = num(e.get("amount"))
            if a is not None:
                d = d + a
        if d1 != d:
            out.append(_f(s, t, AGENT, "damage_stat", before=d0, after=d1, expected=d))
    return out


def oracle_no_regen(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """HAZ symptom: the agent's health plus shield rises with no item. The only rise in the
    shipped simulation is a medkit or shield cell use (Match, healing), and item use is not an
    action the contract has, so between two alive steps a rise needs an own pickup event."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)) or s.events(t, ("round_start", "respawn")):
            continue
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is not None and h1 is not None and h1 > h0 and not s.events(t, "pickup", source=AGENT):
            out.append(_f(s, t, AGENT, "unexplained_gain", hp_before=h0, hp_after=h1))
    return out


for _n, _fn in (("XO_HEADSHOT_HIT", gate_headshot_hit), ("XO_CHEST_OPEN", gate_chest_open),
                ("XO_ARMED", gate_armed), ("XO_GUN_HIT", gate_gun_hit)):
    register_gate(_n, _fn, replace=True)
for _n, _fn in (("XO_DMG_ZERO", oracle_dmg_zero), ("XO_CHEST_REOPEN", oracle_chest_reopen),
                ("XO_DAMAGE_STAT", oracle_damage_stat), ("XO_NO_REGEN", oracle_no_regen)):
    register_oracle(_n, _fn, replace=True)


def memguard() -> None:
    """Launch preflight; the shared runner already checks memory. The bridge is one Node process."""
    return None


def prepare(spec_path: str) -> dict:
    """Copy the hook-only game tree (src, tests, package.json, tsconfig.json) into the patched
    and sabotage copies, link node_modules to the same pristine folder the adapter links
    (directory junction, no download), and write the blocks. The bridge runs TypeScript
    through tsx, so no build step exists."""
    import os
    import shutil
    import subprocess

    from ufa.bugs import patchctl
    from ufa.bugs.spec import load_armed_set
    aset = load_armed_set(spec_path)
    cps = patchctl.copies(aset)
    src = Path(cps["hook_only"])
    nm_target = os.path.realpath(src / "node_modules")
    out: dict[str, Any] = {"node_modules": nm_target}
    for tgt in ("patched", "sabotage"):
        root = Path(cps[tgt])
        root.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            if item.name == "node_modules":
                continue
            dst = root / item.name
            if item.is_dir():
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(item, dst)
            else:
                shutil.copy2(item, dst)
        nm = root / "node_modules"
        if not nm.exists():
            subprocess.run(["cmd", "/c", "mklink", "/J", str(nm), nm_target], check=True, capture_output=True)
        out[tgt] = patchctl.apply(aset, target=tgt)
    return json.loads(json.dumps(out, default=str))
