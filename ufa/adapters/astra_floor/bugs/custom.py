"""Per-game gates, oracles and sabotage routes for the Astra Floor armed set (rollout
2026-11-08, ROLLOUT-RULES-2026-11-08.md).

Registered with ``ufa.bugs`` (API.md section 6). Every gate and oracle reads the canonical
observation only, never reads the armed list, and names the trigger body from the game's own
data. Rule values come from ``params.json``. Where an oracle reproduces the game's arithmetic
it does the same IEEE double operations in the same order, so every tolerance stays at the
strictest default (0). The hook steps the game's own ``frame(now)`` 8 times per control step
with now = (frame + 1) x 1000/60 ms (hook/ufa_hook.js), so the per-frame dt the game derives,
min((now - last) / 1000, 0.05), is reproduced from the observation's frame counter.

Sabotage routes are ``callable`` hooks: admin calls on the page through the adapter's DevTools
channel, made between steps. The hook keeps its event list until the next state is read, so
events an admin call produces are reported with the next step.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, get_path, num

FRAME_MS = 1000 / 60


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


# ====================================================================== gates

def gate_wave_cleared(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent cleared a wave: a round_end with result "cleared" has been seen."""
    out, done = [], False
    for t in range(len(s)):
        if any(get_path(e, "detail.result") == "cleared" for e in s.events(t, "round_end")):
            done = True
        if done:
            out.append(t)
    return out


def gate_later_wave(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent is alive in wave 2 or later (``extra.wave`` at least 2), which needs wave 1
    cleared."""
    return [t for t in range(len(s)) if s.alive(t) and (num(s.extra(t, "wave")) or 0) >= 2]


# ====================================================================== oracles

def oracle_dealt_chain(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """DMG symptom: a hit takes more than the game's damage rule. For each enemy the agent's
    damage_dealt events name in step t (alive at t-1, not the boss, whose hit multiplier the
    observation does not carry), start from its health at t-1 and for each event in order
    expect dealt = max(0, min(h, h - (h - raw))) and h = h - raw, as Game.damageEnemy
    (e.hp -= amount) and the hook's own dealt formula compute it. Each amount must equal its
    expected dealt exactly."""
    boss = int(P.need("enemies.boss_kind"))
    out: list[Firing] = []
    for t in range(1, len(s)):
        per: dict[Any, list] = {}
        for e in s.events(t, "damage_dealt", source=AGENT):
            per.setdefault(e.get("target"), []).append(e)
        for tid, es in per.items():
            a0 = s.actor(t - 1, tid)
            if a0 is None or not a0.get("alive"):
                continue
            h = num(a0.get("hp"))
            if h is None:
                continue
            for e in es:
                raw, amt = num(get_path(e, "detail.raw")), num(e.get("amount"))
                kind = get_path(e, "detail.kind")
                if raw is None or amt is None or kind == boss:
                    break
                if h <= 0:
                    break
                want = max(0.0, min(h, h - (h - raw)))
                if amt != want:
                    out.append(_f(s, t, AGENT, "dealt_vs_rule", target=tid, amount=amt, expected=want, raw=raw))
                    break
                h = h - raw
    return out


def oracle_wave_count(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """OBJ symptom: a wave starts with the wrong enemy count. At each wave start
    (round_start naming its wave) ``extra.remaining`` must equal the game's rule
    (Game.nextWave): 1 on the boss wave, else base + wave x per_wave, doubled on hard."""
    base, per = int(P.need("waves.base")), int(P.need("waves.per_wave"))
    boss_wave = int(P.need("waves.boss_wave"))
    hard = P.get("waves.difficulty") == "hard"
    out: list[Firing] = []
    for t in range(1, len(s)):
        for e in s.events(t, "round_start"):
            w = num(get_path(e, "detail.wave"))
            if w is None:
                continue
            w = int(w)
            want = 1 if w == boss_wave else (base + w * per) * (2 if hard else 1)
            got = num(s.extra(t, "remaining"))
            if got is not None and got != want:
                out.append(_f(s, t, AGENT, "wave_count", wave=w, remaining=got, expected=want))
    return out


def oracle_kill_cash(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """RP symptom: a kill does not pay its reward. On a step with own kill events and no wave
    end or start, the cash must change by exactly the sum of ENEMIES[kind].reward of the
    kills (Game.damageEnemy). Wave ends add a clear bonus and are not judged."""
    rewards = {int(k): int(v) for k, v in (P.get("enemies.reward") or {}).items() if not str(k).startswith("_")}
    out: list[Firing] = []
    for t in range(1, len(s)):
        ks = s.events(t, "kill", source=AGENT)
        if not ks or s.events(t, ("round_end", "round_start")):
            continue
        c0, c1 = num(s.extra(t - 1, "cash")), num(s.extra(t, "cash"))
        kinds = [num(get_path(e, "detail.kind")) for e in ks]
        if c0 is None or c1 is None or any(k is None or int(k) not in rewards for k in kinds):
            continue
        want = sum(rewards[int(k)] for k in kinds)
        if c1 - c0 != want:
            out.append(_f(s, t, AGENT, "kill_cash", before=c0, after=c1, expected_gain=want))
    return out


def oracle_gravity(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """COL symptom: the agent's vertical velocity falls faster than the game's gravity. The
    lowest value the shipped rule allows (Game.frame: vertical -= gravity x dt each frame;
    a jump, a landing or a frozen frame only raise it) is min(v0, 0) minus gravity x dt_k
    for the step's frames, with dt_k reproduced from the frame counter."""
    g = float(P.need("gravity"))
    cap = float(P.need("sim.dt_cap"))
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)):
            continue
        f0, f1 = s.tick(t - 1), s.tick(t)
        v0, v1 = s.me(t - 1).get("vel"), s.me(t).get("vel")
        if f0 is None or f1 is None or not isinstance(v0, list) or not isinstance(v1, list):
            continue
        lo = min(float(v0[2]), 0.0)
        for k in range(int(f0) + 1, int(f1) + 1):
            now, last = (k + 1) * FRAME_MS, k * FRAME_MS
            dt = min((now - last) / 1000, cap)
            lo -= g * dt
        if float(v1[2]) < lo:
            out.append(_f(s, t, AGENT, "fall_faster", vz_before=v0[2], vz_after=v1[2], lower_bound=lo))
    return out


for _n, _fn in (("AF_WAVE_CLEARED", gate_wave_cleared), ("AF_LATER_WAVE", gate_later_wave)):
    register_gate(_n, _fn, replace=True)
for _n, _fn in (("AF_DEALT_CHAIN", oracle_dealt_chain), ("AF_WAVE_COUNT", oracle_wave_count),
                ("AF_KILL_CASH", oracle_kill_cash), ("AF_GRAVITY", oracle_gravity)):
    register_oracle(_n, _fn, replace=True)


# ====================================================================== sabotage routes

def _eval(adapter: Any, js: str) -> Any:
    ad = getattr(adapter, "inner", adapter)
    return ad._need().eval("(()=>{const g=window.__UFA_GAME__;" + js + "})()")


_ENEMY = "const en=g.enemies.find(x=>!x.dead&&x.hp>2&&x.kind!==7);"


def sab_dealt(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """DMG: an enemy's health given a setter by hand that removes one extra point on the next
    write, then the game's own damage call, then the plain field restored."""
    if step in (60, 120, 180):
        _eval(adapter, _ENEMY + "if(en){let v=en.hp;Object.defineProperty(en,'hp',{configurable:true,enumerable:true,"
                       "get(){return v;},set(x){v=x-1;}});g.damageEnemy(en,1,en.root.position);"
                       "delete en.hp;en.hp=v;}return 1;")


def sab_kills(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """KIL: a kill through the game's own damage call, then one kill added by hand."""
    if step in (60, 120, 180):
        _eval(adapter, _ENEMY + "if(en){g.damageEnemy(en,1e6,en.root.position);g.state.kills+=1;}return 1;")


def sab_mag_over(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """AMM: the held weapon's magazine set one above its size by hand."""
    if step == 30:
        _eval(adapter, "g.ammo[g.weaponIndex]=g.getWeapon().mag+1;g.emit();return 1;")


def sab_wave_count(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """OBJ: every live enemy killed by the game's own damage call (the wave clears and the
    adapter's hook opens the next wave), then the new wave's count lowered by hand."""
    if step == 30:
        _eval(adapter, "for(const e of g.enemies){if(!e.dead)g.damageEnemy(e,1e6,e.root.position);}"
                       "g.state.remaining=0;g.pending=0;const nw=g.nextWave;g.nextWave=function(){const r=nw.call(g);"
                       "g.state.remaining-=1;g.nextWave=nw;return r;};g.completeWave();return 1;")


def sab_kill_cash(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """RP: a kill through the game's own damage call, then its reward taken back by hand."""
    if step in (60, 120, 180):
        _eval(adapter, _ENEMY + "if(en){const c0=g.state.cash;g.damageEnemy(en,1e6,en.root.position);g.state.cash=c0;}return 1;")


def sab_gravity(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """COL: the player launched upward by hand, then, once it is falling and high enough not
    to land inside the next step, its vertical velocity lowered by hand once.

    The oracle's bound starts from min(v0, 0), so the lowering must happen while the
    observed vertical velocity is already negative. The first route (lowered at step 31
    while still rising) could never fire for that reason, a defect in this route."""
    if step == 30:
        _eval(adapter, "g.vertical=5.3;g.feet=Math.max(g.feet,0.05);g.__ufaSabCol=0;return 1;")
    elif 31 <= step <= 40:
        _eval(adapter, "if(!g.__ufaSabCol&&g.vertical<0&&g.feet>0.6){g.vertical-=3;g.__ufaSabCol=1;}return 1;")


def memguard() -> None:
    """Launch preflight. The shared runner and the adapter's own guard already check memory.

    It also removes a stale vinext dev lock (``.vinext/dev/lock.json``) from the patched and
    sabotage copies. The bug legs start one game process at a time and close each one, so no
    dev server of these copies is running when a launch begins, but a killed dev server leaves
    its lock behind and vinext then refuses to start ("Another vinext dev server is already
    running", seen 2026-11-08 07:40). The hook-only copy is never touched."""
    from pathlib import Path
    root = Path("D:/fps-slr/adapters/work/R15350/bugs/rollout-2026-11-08/build")
    for tgt in ("patched", "sabotage"):
        lock = root / tgt / ".vinext" / "dev" / "lock.json"
        if lock.is_file():
            lock.unlink()
    return None


def prepare(spec_path: str) -> dict:
    """Mirror the hook-only working copy (source only, node_modules linked by a directory
    junction, no download) into the patched and sabotage copies and write the blocks. The
    adapter serves each copy with the game's own dev server, which compiles on request, so
    no build step exists."""
    import shutil
    import subprocess

    from ufa.bugs import patchctl
    from ufa.bugs.spec import load_armed_set
    aset = load_armed_set(spec_path)
    cps = patchctl.copies(aset)
    src = Path(cps["hook_only"])
    skip = {"node_modules", ".git", "dist", ".vinext", ".next", ".wrangler"}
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
    return json.loads(json.dumps(out, default=str))
