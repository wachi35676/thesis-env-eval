"""Second batch of gates and oracles for Survive The Night (rework, 2026-12-03 afternoon, student ruling 7 and 1).
Written and committed BEFORE the fresh class check block (groups 473090 to 473095) was read. Never edits custom_1203.py.
Each oracle watches one symptom channel that no other kept bug uses."""
from __future__ import annotations

import math
from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, get_path, num
from ufa.adapters.survive_the_night.bugs import custom_1203 as base


def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def gate_hit2(s: Stream, P: Params, cfg: dict) -> list[int]:
    """STN_HIT plus conditions on the agent's own state at the start of the step (so the gate is no wider than the patch).
    cfg extra: me_hp_below (hp at step start below), me_mag_below (magazine of the pistol in hand below)."""
    inner = dict(cfg)
    hb, mb = inner.pop("me_hp_below", None), inner.pop("me_mag_below", None)
    out = []
    for t in base.gate_hit(s, P, inner):
        if hb is not None:
            h = num(s.me(t - 1).get("hp"))
            if h is None or h >= float(hb):
                continue
        if mb is not None:
            if s.me(t - 1).get("weapon") != "Pistol":
                continue
            m = num(s.me(t - 1).get("ammo_mag"))
            if m is None or m >= float(mb):
                continue
        out.append(t)
    return out


def gate_reload(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The nth reload start of the life (extra.reloading rises). Passes at every step from there on in the life."""
    n_need = int(cfg.get("nth", 1))
    out, n, last = [], 0, None
    for t in range(1, len(s)):
        life = s.life_id(t)
        if life != last:
            n, last = 0, life
        if s.extra(t, "reloading") and not s.extra(t - 1, "reloading"):
            n += 1
        if n >= n_need:
            out.append(t)
    return out


register_gate("STN_HIT2", gate_hit2, replace=True)
register_gate("STN_RELOAD", gate_reload, replace=True)


def oracle_reload_stuck(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """extra.reloading stays true for more than ``steps`` (default 25, a pistol reload is 1.35 s = 10 steps) control steps in a row,
    same weapon, alive."""
    need = int(cfg.get("steps", 25))
    out, run = [], 0
    for t in range(1, len(s)):
        ok = bool(s.extra(t, "reloading")) and s.alive(t) and not base._restart(s, t) and s.me(t).get("weapon") == s.me(t - 1).get("weapon")
        run = run + 1 if ok else 0
        if run == need + 1:
            out.append(_f(s, t, "reload_stuck", steps=run))
    return out


def oracle_reload_void(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A reload ends (extra.reloading falls), same weapon, alive, and neither the magazine rose nor the reserve fell."""
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not (s.alive(t - 1) and s.alive(t)):
            continue
        if not (s.extra(t - 1, "reloading") and not s.extra(t, "reloading")):
            continue
        if s.me(t - 1).get("weapon") != s.me(t).get("weapon") or s.events(t, "pickup"):
            continue
        m0, m1 = num(s.me(t - 1).get("ammo_mag")), num(s.me(t).get("ammo_mag"))
        r0, r1 = num(s.me(t - 1).get("ammo_reserve")), num(s.me(t).get("ammo_reserve"))
        if None in (m0, m1, r0, r1):
            continue
        if m1 <= m0 and r1 >= r0 and r0 > 0:
            out.append(_f(s, t, "reload_did_nothing", mag=(m0, m1), reserve=(r0, r1)))
    return out


def oracle_arm_gain(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Armour rose with no pickup (armour starts at 0 and the agent has no way to wear any in this contract)."""
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or s.events(t, "pickup"):
            continue
        a0, a1 = num(s.me(t - 1).get("armor")), num(s.me(t).get("armor"))
        if a0 is not None and a1 is not None and a1 > a0 + 1e-9:
            out.append(_f(s, t, "armour_gained", before=a0, after=a1))
    return out


def oracle_mag_gain(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The magazine of the weapon in hand rose with no reload, no weapon change and no pickup."""
    out = []
    for t in range(1, len(s)):
        if not base._gun_steady(s, t) or s.events(t, "pickup"):
            continue
        m0, m1 = num(s.me(t - 1).get("ammo_mag")), num(s.me(t).get("ammo_mag"))
        if m0 is not None and m1 is not None and m1 > m0:
            out.append(_f(s, t, "magazine_gained", before=m0, after=m1))
    return out


def _wrap(d: float) -> float:
    return (d + 180.0) % 360.0 - 180.0


def oracle_yaw_jolt(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The view turned by more than ``deg`` (default 70) degrees in one control step, alive at both ends, no restart. The human-like
    turn cap is 400 deg/s, 53 deg per step, so no input can do this."""
    lim = float(cfg.get("deg", 70))
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not (s.alive(t - 1) and s.alive(t)):
            continue
        y0, y1 = num(s.me(t - 1).get("yaw_deg")), num(s.me(t).get("yaw_deg"))
        if y0 is not None and y1 is not None and abs(_wrap(y1 - y0)) > lim:
            out.append(_f(s, t, "view_jolted", deg=round(abs(_wrap(y1 - y0)), 2)))
    return out


def oracle_z_push(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A target the agent hit on this step is found more than ``m`` (default 6) metres from where it stood a step earlier."""
    lim = float(cfg.get("m", 6.0))
    from ufa.bugs.stream import vec3
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t):
            continue
        for e in base._own_hits(s, t):
            a0, a1 = s.actor(t - 1, e.get("target")), s.actor(t, e.get("target"))
            if not a0 or not a1:
                continue
            p0, p1 = vec3(a0.get("pos")), vec3(a1.get("pos"))
            if p0 is None or p1 is None:
                continue
            d = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            if d > lim:
                out.append(_f(s, t, "target_thrown", target=e.get("target"), metres=round(d, 2)))
    return out


register_oracle("STN_RELOADSTUCK", oracle_reload_stuck, replace=True)
register_oracle("STN_RELOADVOID", oracle_reload_void, replace=True)
register_oracle("STN_ARMGAIN", oracle_arm_gain, replace=True)
register_oracle("STN_MAGGAIN", oracle_mag_gain, replace=True)
register_oracle("STN_YAWJOLT", oracle_yaw_jolt, replace=True)
register_oracle("STN_ZPUSH", oracle_z_push, replace=True)
