"""Per-game gates, oracles and build helper for the Survive The Night armed set (rollout
2026-11-08, ROLLOUT-RULES-2026-11-08.md).

Registered with ``ufa.bugs`` (API.md section 6). Every gate and oracle reads the canonical
observation only, never reads the armed list, and names the trigger body from the game's own
data. Sabotage routes are ``SAB-`` selftest blocks (route ``patch``) on the sabotage copy: the
hook joins the game's own Node server through its shipped protocol and has no admin channel
a step could use. The sabotage build alone also launches with the hook's own diagnostic
``start_weapon`` "pistol", so the gun selftest can show; no evaluation run uses it.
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


def gate_headshot_hit(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a head hit (the game's own headshot option on the hit) on one of the
    dead."""
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "hit", source=AGENT):
            if get_path(e, "detail.headshot") is True and get_path(e, "detail.hostile") is True:
                out.append(t)
                break
    return out


def oracle_dmg_zero(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """DMG symptom: an agent hit on one of the dead removes no health while the target is
    still there at the end of the step. Combat.damageZombie always takes a positive amount off
    (the modifiers are products of positive factors). Fire hits are not judged (a fireproof
    type ignores fire by the game's own rule)."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        for e in s.events(t, "damage_dealt", source=AGENT):
            a = num(e.get("amount"))
            if a is None or a > 0 or get_path(e, "detail.fire") is True or get_path(e, "detail.hostile") is not True:
                continue
            if s.actor(t, e.get("target")) is not None:
                out.append(_f(s, t, AGENT, "no_damage", target=e.get("target"), amount=a))
    return out


def oracle_armor(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """LAT symptom: armour does not absorb. On a step where one of the dead hurts the agent
    while it is up (not downed at t-1 and t) with armour above 0 at t-1, and no own pickup in
    the step, the armour must fall (harm.js damagePlayer soaks min(armour, amount x absorb))."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        hits = [e for e in s.events(t, "damage_taken", target=AGENT) if e.get("source") == "zombie"]
        if not hits or not (s.alive(t - 1) and s.alive(t)) or s.events(t, "pickup", target=AGENT):
            continue
        if s.extra(t - 1, "downed") is not False or s.extra(t, "downed") is not False:
            continue
        a0, a1 = num(s.me(t - 1).get("armor")), num(s.me(t).get("armor"))
        if a0 is None or a1 is None or a0 <= 0:
            continue
        if a1 >= a0:
            out.append(_f(s, t, AGENT, "armor_not_absorbed", armor_before=a0, armor_after=a1))
    return out


register_gate("STN_HEADSHOT_HIT", gate_headshot_hit, replace=True)
register_oracle("STN_DMG_ZERO", oracle_dmg_zero, replace=True)
register_oracle("STN_ARMOR", oracle_armor, replace=True)


def memguard() -> None:
    """Launch preflight; the shared runner and the adapter's own guard already check memory."""
    return None


def prepare(spec_path: str) -> dict:
    """Copy the hook-only working copy (the server, shared and remaining files apply_work.py
    copies, no node_modules exist there) into the patched and sabotage copies and write the
    blocks. The hook imports the JavaScript directly, so no build step exists."""
    import shutil

    from ufa.bugs import patchctl
    from ufa.bugs.spec import load_armed_set
    aset = load_armed_set(spec_path)
    cps = patchctl.copies(aset)
    src = Path(cps["hook_only"])
    out: dict[str, Any] = {}
    for tgt in ("patched", "sabotage"):
        root = Path(cps[tgt])
        if root.exists():
            shutil.rmtree(root)
        shutil.copytree(src, root, ignore=shutil.ignore_patterns("node_modules", ".git"))
        out[tgt] = patchctl.apply(aset, target=tgt)
    return json.loads(json.dumps(out, default=str))
