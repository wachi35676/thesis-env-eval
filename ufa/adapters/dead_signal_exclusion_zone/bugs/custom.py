"""Per-game gates, oracles and sabotage routes for the Dead Signal: Exclusion Zone armed set
(rollout 2026-11-08, ROLLOUT-RULES-2026-11-08.md).

Registered with ``ufa.bugs`` (API.md section 6, "Custom causes"). Every gate and oracle
reads the canonical observation only (authoritative game state the adapter reports), uses
game time or the game's own tick arithmetic only, never reads the armed list, and names the
trigger body from the game's own data. Rule values come from ``params.json`` (each with its
source line in the shipped TypeScript).

Exactness. The game runs in IEEE doubles and the hook carries every value through JSON, which
round-trips doubles exactly. Where an oracle reproduces the game's arithmetic it does the same
operations in the same order in Python floats, so no tolerance is needed (all tolerances are
the strictest default, 0).

Sabotage routes are ``callable`` hooks ``fn(adapter, obs, step)`` (API.md section 3). Each
moves the authoritative quantity by an admin route through the page (the DevTools evaluate
channel the adapter already holds) inside the next game tick, never through an injected block,
and is only ever used in the sabotage leg. The hook clears a step's event list when the step
begins, so routes that must produce an event run inside the step, through a one-shot instance
override of the game's own fixed-step method ``Game.step`` (the prototype method is called
first, unchanged).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, get_path, num

# ====================================================================== helpers


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _mission(s: Stream, t: int) -> Mapping[str, Any]:
    m = s.extra(t, "mission")
    return m if isinstance(m, Mapping) else {}


def _defense(s: Stream, t: int) -> Any:
    return _mission(s, t).get("defense")


def _ticks(P: Params) -> int:
    return int(P.need("sim.ticks_per_step"))


def _shots(s: Stream, t: int) -> int:
    n = 0
    for e in s.events(t, "weapon_fired", source=AGENT):
        a = num(e.get("amount"))
        n += int(a) if a is not None and a >= 1 else 1
    return n


# ====================================================================== gates

def gate_def_active(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent has switched the uplink relay on: the defense contract's status is
    "active" at the step (only the agent's own use input at the transmitter can activate
    it, Game.updateInteraction case 'transmitter')."""
    return [t for t in range(len(s)) if _defense(s, t) == "active" and s.alive(t)]


def gate_def_held(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent has held the relay zone: at the start of step t (observation t-1) the
    contract is active with hold progress above 0. Progress only rises while the agent
    stands in the zone (DefenseContract.update), so this is the agent's own act."""
    out = []
    for t in range(1, len(s)):
        m = _mission(s, t - 1)
        p = num(m.get("defenseProgress"))
        if m.get("defense") == "active" and p is not None and p > 0 and s.alive(t - 1):
            out.append(t)
    return out


def gate_def_done(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The defense contract is complete (a latch: DefenseContract never leaves
    "complete"). Every step at which it reads complete."""
    return [t for t in range(len(s)) if _defense(s, t) == "complete"]


# ====================================================================== oracles

def oracle_hp_chain(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """DMG symptom: a zombie's health after a step differs from the game's own damage rule.
    For every target the agent's ``damage_dealt`` events name in step t, start from the
    target's health at observation t-1 and subtract each event's ``detail.outcome.dealt``
    (the value EnemyManager.damage computed by the game's own rule, helmet and body armour
    included) in event order, exactly as the game does (``z.hp -= dmg``). The result must
    equal the target's health at observation t, exactly. Targets absent at t-1 or t are
    skipped (spawned or released inside the step)."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        per: dict[Any, list] = {}
        for e in s.events(t, "damage_dealt", source=AGENT):
            per.setdefault(e.get("target"), []).append(e)
        for tid, es in per.items():
            a0, a1 = s.actor(t - 1, tid), s.actor(t, tid)
            if a0 is None or a1 is None or not a0.get("alive"):
                continue
            h = num(a0.get("hp"))
            h1 = num(a1.get("hp"))
            if h is None or h1 is None:
                continue
            ok = True
            for e in es:
                d = get_path(e, "detail.outcome.dealt")
                if num(d) is None:
                    ok = False
                    break
                h = h - float(d)
            if ok and h1 != h:
                out.append(_f(s, t, AGENT, "hp_vs_rule", target=tid, hp_after=h1, expected=h,
                              hits=len(es)))
    return out


def oracle_progress(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """OBJ symptom: the relay hold progress falls faster than the game's decay rule. While
    the contract is active at observation t-1, the lowest progress the shipped rule allows
    after one control step is p = max(0, p - defenseDecay * SIM_DT) applied once per tick
    (every tick out of the zone; a tick in the zone only raises it, fewer ticks only raise
    it), computed in the game's order of operations. Progress at observation t below that
    bound fires."""
    decay = float(P.need("defense.decay_per_s"))
    dt = float(P.need("sim.dt"))
    n = _ticks(P)
    out: list[Firing] = []
    for t in range(1, len(s)):
        m0, m1 = _mission(s, t - 1), _mission(s, t)
        if m0.get("defense") != "active":
            continue
        p0, p1 = num(m0.get("defenseProgress")), num(m1.get("defenseProgress"))
        if p0 is None or p1 is None:
            continue
        lo = p0
        for _ in range(n):
            lo = max(0.0, lo - decay * dt)
        if p1 < lo:
            out.append(_f(s, t, AGENT, "progress_drop", before=p0, after=p1, lower_bound=lo))
    return out


def oracle_refill(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """OBJ symptom: the defense completion reward does not refill the reserves. On the step
    whose objective event is ``defenseComplete`` every weapon slot is set to its reserve cap
    (Game.onMissionEvent, addReserve(s, Infinity)). After that inside the step a reload
    only moves rounds from reserve to magazine and a shot removes one round, so reserve
    plus magazine plus the step's own shots must reach the held weapon's reserve cap."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not any(get_path(e, "detail.mission_event") == "defenseComplete" for e in s.events(t, "objective")):
            continue
        m = s.me(t)
        cap = num(P.weapon(m.get("weapon")).get("reserve_max"))
        res, mag = m.get("ammo_reserve"), m.get("ammo_mag")
        if cap is None or not isinstance(res, int) or not isinstance(mag, int):
            continue
        total = res + mag + _shots(s, t)
        if total < cap:
            out.append(_f(s, t, AGENT, "no_refill", weapon=m.get("weapon"), reserve=res, mag=mag,
                          shots=_shots(s, t), reserve_cap=cap))
    return out


def oracle_headshot_credit(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """RP symptom: the mission's headshot count does not follow the agent's head kills. On
    every step with own kill events, ``extra.stats.headshots`` must rise by the number of
    those kills whose ``detail.head`` is true (Game.onKill, ``if (head) stats.headshots++``),
    and it changes nowhere else."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        ks = s.events(t, "kill", source=AGENT)
        if not ks:
            continue
        h0, h1 = num(s.get(t - 1, "extra.stats.headshots")), num(s.get(t, "extra.stats.headshots"))
        if h0 is None or h1 is None:
            continue
        want = sum(1 for e in ks if get_path(e, "detail.head") is True)
        if h1 - h0 != want:
            out.append(_f(s, t, AGENT, "headshot_credit", before=h0, after=h1, head_kills=want))
    return out


def oracle_gravity(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """COL symptom: the agent falls faster than the game's gravity rule. When the agent is
    airborne at observations t-1 and t (``extra.grounded`` false), the lowest vertical
    velocity the shipped rule allows is v = v - gravity * SIM_DT per tick, clamped at the
    terminal velocity (Player.update), from the vertical velocity at t-1. Landing, a
    ceiling, a new jump or fewer ticks only raise it. A vertical velocity at t below that
    bound fires."""
    g = float(P.need("gravity"))
    dt = float(P.need("sim.dt"))
    vmin = float(P.need("terminal_vy"))
    n = _ticks(P)
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)):
            continue
        if s.extra(t - 1, "grounded") is not False or s.extra(t, "grounded") is not False:
            continue
        v0, v1 = s.me(t - 1).get("vel"), s.me(t).get("vel")
        if not isinstance(v0, list) or not isinstance(v1, list) or len(v0) != 3 or len(v1) != 3:
            continue
        lo = float(v0[2])
        for _ in range(n):
            lo -= g * dt
            if lo < vmin:
                lo = vmin
        if float(v1[2]) < lo:
            out.append(_f(s, t, AGENT, "fall_faster", vz_before=v0[2], vz_after=v1[2], lower_bound=lo))
    return out


for _n, _fn in (("DS_DEF_ACTIVE", gate_def_active), ("DS_DEF_HELD", gate_def_held),
                ("DS_DEF_DONE", gate_def_done)):
    register_gate(_n, _fn, replace=True)
for _n, _fn in (("DS_HP_CHAIN", oracle_hp_chain), ("DS_PROGRESS", oracle_progress),
                ("DS_REFILL", oracle_refill), ("DS_HEADSHOT", oracle_headshot_credit),
                ("DS_GRAVITY", oracle_gravity)):
    register_oracle(_n, _fn, replace=True)


# ====================================================================== sabotage routes

def _cdp(adapter: Any) -> Any:
    ad = getattr(adapter, "inner", adapter)
    if ad._cdp is None:
        raise RuntimeError("adapter not launched")
    return ad._cdp


def _in_ticks(adapter: Any, bodies: Mapping[int, str]) -> None:
    """Run admin JS after given ticks (1-based) of the next control step, through a one-shot
    instance override of the game's fixed-step method. ``bodies`` maps tick -> JS (with
    ``g`` the game, ``Z`` the first live zombie or undefined)."""
    last = max(bodies)
    cases = "".join(f"if(n==={int(k)}){{{v}}}" for k, v in bodies.items())
    js = ("(function(){const g=__UFA.game;let n=0;g.step=function(dt){Object.getPrototypeOf(g).step.call(g,dt);"
          "n++;const Z=g.enemies.zombies.find(z=>z.alive&&!z.elite&&z.helmetHp<=0&&z.hp>5);" + cases +
          f"if(n>={last})delete g.step;}};return true;}})()")
    _cdp(adapter).eval(js)


def sab_hp_chain(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """DMG: one health point removed by assignment, then the game's own damage call."""
    if step == 30:
        _in_ticks(adapter, {1: "if(Z){Z.hp-=1;g.enemies.damage(Z,1,false,Z.pos.x,Z.pos.y+1,Z.pos.z,0,1);}"})


def sab_kill_counter(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """KIL: a kill through the game's own damage call, then one extra kill added by hand."""
    if step == 30:
        _in_ticks(adapter, {1: "if(Z){g.enemies.damage(Z,1e6,false,Z.pos.x,Z.pos.y+1,Z.pos.z,0,1);"
                               "g.mission.stats.kills+=1;}"})


def sab_mag_over(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """AMM: the held weapon's magazine set one above its size by hand."""
    if step == 30:
        _in_ticks(adapter, {1: "const w=g.weapons.active;if(w){w.mag=({rifle:30,pistol:12,shotgun:6})[w.id]+1;}"})


def sab_progress(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """OBJ-01: the relay switched on and given progress by hand, then progress zeroed."""
    if step == 30:
        _in_ticks(adapter, {1: "g.mission.defense.activate();g.mission.defense.progress=0.5;"})
    elif step == 32:
        _in_ticks(adapter, {1: "g.mission.defense.progress=0;"})


def sab_refill(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """OBJ-02: the relay completed by hand (the game's own completion runs, with its refill),
    then every reserve emptied by hand later in the same step."""
    if step == 30:
        _in_ticks(adapter, {1: "g.mission.defense.activate();g.mission.defense.progress=2;",
                            4: "for(const sl of g.loadout.slots){if(sl)sl.reserve=0;}"})


def sab_headshot(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """RP: a head kill through the game's own damage call, then the headshot count lowered
    by hand."""
    if step == 30:
        _in_ticks(adapter, {1: "if(Z){g.enemies.damage(Z,1e6,true,Z.pos.x,Z.pos.y+1.5,Z.pos.z,0,1);"
                               "g.mission.stats.headshots-=1;}"})


def sab_gravity(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """COL: the agent launched upward by hand, then its vertical velocity lowered by hand."""
    if step == 30:
        _in_ticks(adapter, {1: "g.player.vel.y=8;g.player.grounded=false;"})
    elif step == 32:
        _in_ticks(adapter, {1: "g.player.vel.y-=5;"})


def memguard() -> None:
    """Launch preflight. The shared runner already refuses below 4 GB available and 10 GB
    commit, and the adapter's own guard waits for 6 GB free; nothing more is needed."""
    return None


# ====================================================================== build copies

def prepare(spec_path: str, build: bool = True) -> dict:
    """Mirror the hook-only working copy into the patched and sabotage copies (source only,
    ``node_modules`` linked by a directory junction, no download), write the cause blocks
    (patched) and cause plus selftest blocks (sabotage), then build each copy with the same
    Vite command the adapter's hook uses (``apply_hook.py build``), into its own dist-ufa."""
    import shutil
    import subprocess

    from ufa.bugs import patchctl
    from ufa.bugs.spec import load_armed_set
    aset = load_armed_set(spec_path)
    cps = patchctl.copies(aset)
    src = Path(cps["hook_only"])
    skip = {"node_modules", "dist", "dist-ufa", ".git"}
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
            r = subprocess.run("npx vite build --outDir dist-ufa --emptyOutDir", cwd=root, shell=True,
                               capture_output=True, text=True)
            out[tgt + "_build"] = {"returncode": r.returncode, "stdout_tail": r.stdout[-1500:],
                                   "stderr_tail": r.stderr[-1500:]}
    return json.loads(json.dumps(out, default=str))
