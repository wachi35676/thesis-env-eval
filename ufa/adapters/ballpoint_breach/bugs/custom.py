"""Per-game gates, oracles and sabotage routes for the BALLPOINT BREACH armed set (rollout
2026-11-08, ROLLOUT-RULES-2026-11-08.md).

Registered with ``ufa.bugs`` (API.md section 6). Every gate and oracle reads the canonical
observation only, uses game time or the game's own arithmetic only, never reads the armed
list, and names the trigger body from the game's own data. Rule values come from
``params.json``. Where an oracle reproduces the game's arithmetic it does the same IEEE double
operations in the same order, so every tolerance stays at the strictest default (0).

Facts some oracles need are read with the adapter's ``bug_obs`` option (the spec's launch
config): ``extra.reload_active`` (the weapon phase the hook reports), ``extra.grapple_active``
and ``extra.supplies`` (the supply points, read from the game object without writing).

Sabotage routes are ``callable`` hooks ``fn(adapter, obs, step)``: admin calls through the bug
tools' driver (``eval``), made between steps. The hook keeps an event list that is emptied
only when the next state is read, so events an admin call produces are reported with the
next step.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, get_path, num


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _supplies(s: Stream, t: int) -> dict:
    rows = s.extra(t, "supplies")
    return {r.get("id"): r for r in rows if isinstance(r, dict)} if isinstance(rows, list) else {}


def _within(P: Params, s: Stream, t: int, row: Mapping[str, Any]) -> bool:
    """The game's own pickup test (SupplySystem.update): the player's body position within
    the pickup radius of the point, as a squared 3D distance, in the game frame. The
    canonical position converts back exactly (x3 = x, y3 = z, z3 = -y)."""
    p, g = s.me(t).get("pos"), row.get("game_pos")
    if not isinstance(p, list) or not isinstance(g, list):
        return False
    r = float(P.need("supply.reach"))
    dx, dy, dz = float(p[0]) - float(g[0]), float(p[2]) - float(g[1]), -float(p[1]) - float(g[2])
    return dx * dx + dy * dy + dz * dz <= r * r


def supply_takes(s: Stream) -> list[tuple[int, Any]]:
    """(step, supply id) for each take: an own pickup event at a step where a supply point
    turns unavailable (only the player collects supplies)."""
    out = []
    for t in range(1, len(s)):
        if not s.events(t, "pickup", source=AGENT):
            continue
        a, b = _supplies(s, t - 1), _supplies(s, t)
        for sid, r in b.items():
            if r.get("available") is False and (a.get(sid) or {}).get("available") is True:
                out.append((t, sid))
    return out


# ====================================================================== gates

def gate_supply_return(s: Stream, P: Params, cfg: dict) -> list[int]:
    """PKR: the agent takes a supply point, stays alive until the point's own respawn time
    has passed (``respawn_s`` from the game's level data), and is then within the game's
    pickup reach of it."""
    out = []
    for t0, sid in supply_takes(s):
        row0 = _supplies(s, t0).get(sid) or {}
        rs = num(row0.get("respawn_s"))
        if rs is None:
            continue
        for u in range(t0 + 1, len(s)):
            if not s.alive(u):
                break
            row = _supplies(s, u).get(sid)
            if row and s.time(u) - s.time(t0) >= rs and _within(P, s, u, row):
                out.append(u)
                break
    return out


def gate_heal_pickup(s: Stream, P: Params, cfg: dict) -> list[int]:
    """LAT: the agent collects a supply that heals (pickup event with health above 0)."""
    return [t for t in range(1, len(s))
            if any((num(get_path(e, "detail.health")) or 0) > 0 for e in s.events(t, "pickup", source=AGENT))]


def gate_headshot_hit(s: Stream, P: Params, cfg: dict) -> list[int]:
    """DMG: the agent lands a head hit (the game's own headshot flag on the hit event) on a
    live enemy."""
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "hit", source=AGENT):
            a = s.actor(t - 1, e.get("target"))
            if get_path(e, "detail.headshot") is True and (a is None or a.get("alive") is not False):
                out.append(t)
                break
    return out


def gate_wave_live(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent is alive after a wave has started (a level_change wave start seen)."""
    out, started = [], False
    for t in range(len(s)):
        if s.events(t, "level_change"):
            started = True
        if started and s.alive(t):
            out.append(t)
    return out


def gate_wave_clear(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent clears a wave (the game's wave-clear objective event)."""
    return [t for t in range(1, len(s))
            if any(get_path(e, "detail.wave_clear") is not None for e in s.events(t, "objective"))]


# ====================================================================== oracles

def oracle_hp_chain(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """DMG symptom: an enemy's health after a step differs from the game's own damage rule.
    For every enemy named by hit events (any source) in step t, alive at t-1 and t, start
    from its health at t-1 and apply each hit's applied amount as the game does
    (DoodleEnemy.applyDamage: health = max(0, health - x), applied = min(health, x), so
    health = max(0, health - applied) exactly). The result must equal its health at t."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        per: dict[Any, list] = {}
        for e in s.events(t, "hit"):
            per.setdefault(e.get("target"), []).append(e)
        for tid, es in per.items():
            a0, a1 = s.actor(t - 1, tid), s.actor(t, tid)
            if a0 is None or a1 is None or not a0.get("alive") or not a1.get("alive"):
                continue
            h, h1 = num(a0.get("hp")), num(a1.get("hp"))
            if h is None or h1 is None or any(num(e.get("amount")) is None for e in es):
                continue
            for e in es:
                h = max(0.0, h - float(e["amount"]))
            if h1 != h:
                srcs = {e.get("source") for e in es}
                body = AGENT if srcs == {AGENT} else None
                out.append(_f(s, t, body, "hp_vs_rule", target=tid, hp_after=h1, expected=h, hits=len(es)))
    return out


def oracle_score(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """KIL symptom: an agent kill adds no score. Every kill the game credits calls
    GameState.awardKill, which adds at least the enemy's base score (above 0), so the score
    must rise on every step with an own kill."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not s.events(t, "kill", source=AGENT):
            continue
        a, b = num(s.get(t - 1, "extra.score")), num(s.get(t, "extra.score"))
        if a is not None and b is not None and b <= a:
            out.append(_f(s, t, AGENT, "kill_not_scored", before=a, after=b))
    return out


def oracle_supply(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """PKR symptom: a supply point the agent took is still unavailable when the agent is
    back within its pickup reach later than the point's respawn time plus one control step
    (the frame granularity), with no take in between. Once per take."""
    out: list[Firing] = []
    for t0, sid in supply_takes(s):
        rs = num((_supplies(s, t0).get(sid) or {}).get("respawn_s"))
        if rs is None:
            continue
        for u in range(t0 + 1, len(s)):
            if not s.alive(u):
                break
            row = _supplies(s, u).get(sid)
            if row is None:
                break
            if s.events(u, "pickup", source=AGENT) and row.get("available") is False:
                prev = _supplies(s, u - 1).get(sid) or {}
                if prev.get("available") is True:
                    break                                    # taken again: a new take
            step = s.time(u) - s.time(u - 1)
            if (s.time(u) - s.time(t0) > rs + step and row.get("available") is False
                    and _within(P, s, u, row)):
                out.append(_f(s, u, AGENT, "supply_not_back", supply=sid, taken_step=t0, respawn_s=rs))
                break
    return out


def oracle_hp_cap(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """LAT symptom: the agent's health above its maximum (PlayerController.heal caps at
    maxHealth). Rising edge only."""
    out: list[Firing] = []
    was = False
    for t in range(len(s)):
        h, m = num(s.me(t).get("hp")), num(s.me(t).get("hp_max"))
        on = h is not None and m is not None and h > m
        if on and not was:
            out.append(_f(s, t, AGENT, "hp_over_max", hp=h, hp_max=m))
        was = on
    return out


def oracle_combo(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """RP symptom: the combo counter breaks the game's rule (GameState). In one control step
    with n own kills, the combo either stays (n = 0), resets to 0 (n = 0, its 2.4 s timer
    ran out), rises to min(cap, c0 + n), or resets and then rises to at most n. A kill sets
    the 2.4 s timer, longer than a step, so a step with a kill never ends at 0."""
    cap = int(P.need("combo.cap"))
    out: list[Firing] = []
    for t in range(1, len(s)):
        c0, c1 = num(s.get(t - 1, "extra.combo")), num(s.get(t, "extra.combo"))
        if c0 is None or c1 is None:
            continue
        n = len(s.events(t, "kill"))
        if n == 0:
            ok = c1 in (0, c0)
        else:
            ok = c1 == min(cap, c0 + n) or 1 <= c1 <= n
        if not ok:
            out.append(_f(s, t, AGENT if s.events(t, "kill", source=AGENT) or n == 0 else None,
                          "combo_rule", before=c0, after=c1, kills=n))
    return out


def oracle_gravity(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """COL symptom: the agent's vertical velocity falls faster than gravity allows. The
    lowest value the shipped rule allows after one control step is min(v0, 0) minus
    gravity x dt per frame (PhysicsWorld.moveCapsule, dt capped at 0.05 and slowed by the
    hit-stop, which only raises it; landing, a jump, a ceiling or a velocity reset only
    raise it). Steps with the grapple pulling at either end are not judged (the grapple
    accelerates the body toward its anchor, GrappleSystem.update)."""
    g = float(P.need("gravity"))
    dt = float(P.need("sim.dt"))
    n = int(P.need("sim.frames_per_step"))
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)):
            continue
        if s.extra(t - 1, "grapple_active") is not False or s.extra(t, "grapple_active") is not False:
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


for _n, _fn in (("BB_SUPPLY_RETURN", gate_supply_return), ("BB_HEAL_PICKUP", gate_heal_pickup),
                ("BB_HEADSHOT_HIT", gate_headshot_hit), ("BB_WAVE_LIVE", gate_wave_live),
                ("BB_WAVE_CLEAR", gate_wave_clear)):
    register_gate(_n, _fn, replace=True)
for _n, _fn in (("BB_HP_CHAIN", oracle_hp_chain), ("BB_SCORE", oracle_score), ("BB_SUPPLY", oracle_supply),
                ("BB_HP_CAP", oracle_hp_cap), ("BB_COMBO", oracle_combo), ("BB_GRAVITY", oracle_gravity)):
    register_oracle(_n, _fn, replace=True)


# ====================================================================== sabotage routes

def _eval(adapter: Any, js: str) -> Any:
    ad = getattr(adapter, "inner", adapter)
    return ad._call({"cmd": "eval", "expr": "(()=>{const g=window.__UFA_GAME__;" + js + "})()"})


_ENEMY = "const en=[...g.enemies.enemies.values()].find(x=>x.alive&&x.health>2);"


def sab_hp_chain(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """DMG: one health point removed by assignment, then the game's own damage call."""
    if step in (40, 80, 120):
        _eval(adapter, _ENEMY + "if(en){en.health-=1;en.applyDamage({amount:1,hitZone:'torso',type:'rifle'});}return 1;")


def sab_score(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """KIL: a kill through the game's own damage call, then the score set back by hand."""
    if step in (40, 80, 120):
        _eval(adapter, _ENEMY + "if(en){const s0=g.state.score;en.applyDamage({amount:1e6,hitZone:'torso',type:'rifle'});g.state.score=s0;}return 1;")


def sab_mag_over(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """AMM: the held weapon's magazine set one above its size by hand."""
    if step == 30:
        _eval(adapter, "const w=g.weapons;const r=w.runtimes[w.activeWeapon];if(r&&r.magazine!==null){r.magazine=({rifle:30,shotgun:6,revolver:6,sniper:5})[w.activeWeapon]+1;}return 1;")


def sab_supply(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """PKR: the player put on supply point 0 (the game's own pickup runs), its cooldown held
    by hand, then the player put back on it after its respawn time."""
    put = "const s=g.supplies.supplies[0];g.player.body.position.copy(s.point.position);g.player.body.velocity.set(0,0,0);"
    # 300 control steps (40 s of game time) pass between the two visits, longer than every
    # point's respawn time (22 s or 30 s, ArenaBuilder.ts line 1218). A first attempt used 200
    # steps (26.7 s), shorter than a mixed point's 30 s, so the oracle could not fire.
    if step == 10 or step == 10 + 300:
        _eval(adapter, put + "return 1;")
    elif 12 <= step < 10 + 300 + 5:
        _eval(adapter, "const s=g.supplies.supplies[0];if(s.cooldown>0)s.cooldown=s.point.respawnSeconds;return 1;")


def sab_hp_over(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """LAT: the player's health set one above its maximum by hand."""
    if step == 30:
        _eval(adapter, "g.player.health=g.player.maxHealth+1;return 1;")


def sab_combo(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """RP: a kill through the game's own damage call, then the combo cleared by hand."""
    if step in (40, 80, 120):
        _eval(adapter, _ENEMY + "if(en){en.applyDamage({amount:1e6,hitZone:'torso',type:'rifle'});g.state.combo=0;}return 1;")


def sab_gravity(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """COL: the player launched upward by hand, then its vertical velocity lowered by hand."""
    if step == 30:
        _eval(adapter, "g.player.body.velocity.y=8;g.player.body.grounded=false;return 1;")
    elif step == 32:
        _eval(adapter, "g.player.body.velocity.y-=5;return 1;")


def memguard() -> None:
    """Launch preflight; the shared runner and the adapter's own guard already check memory."""
    return None


# ====================================================================== build copies

def prepare(spec_path: str, build: bool = True) -> dict:
    """Mirror the hook-only working copy (source only; node_modules linked by a junction, no
    download) into the patched and sabotage copies, write the blocks, then build each with
    the same Vite command the adapter's hook uses (``apply_hook.py``)."""
    import shutil
    import subprocess

    from ufa.bugs import patchctl
    from ufa.bugs.spec import load_armed_set
    aset = load_armed_set(spec_path)
    cps = patchctl.copies(aset)
    src = Path(cps["hook_only"])
    skip = {"node_modules", "dist", ".git", "bugs"}
    out: dict[str, Any] = {}
    for tgt in ("patched", "sabotage"):
        root = Path(cps[tgt])
        root.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            if item.name in skip:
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
            subprocess.run(["cmd", "/c", "mklink", "/J", str(nm), str(src / "node_modules")],
                           check=True, capture_output=True)
        out[tgt] = patchctl.apply(aset, target=tgt)
        if build:
            r = subprocess.run("npx vite build --logLevel warn", cwd=root, shell=True, capture_output=True, text=True)
            out[tgt + "_build"] = {"returncode": r.returncode, "stdout_tail": r.stdout[-1500:],
                                   "stderr_tail": r.stderr[-1500:]}
    return json.loads(json.dumps(out, default=str))
