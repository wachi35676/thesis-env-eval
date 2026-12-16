"""Gates and oracle of the Dungeon of Quake ROUND 2 REFILL causes DQ8-RF2-* (second refill by adding, D173, 2026-12-15), beside the 15
frozen DQ8 conditions and the 11 round 1 refill conditions, which are taken from the committed, unchanged module custom_refill_2026_12_14.

Design: bugs-work/refill-r2/DESIGN-DQ8-RF2-2026-12-15.md. ONE evaluator, two copies: the hook (ufahk.c support blocks DQ8RF2-EVALFN,
DQ8RF2-RESET, DQ8RF2-EVAL, DQ8RF2-CLEAR) evaluates every round 2 cause at the end of each control step from exactly the facts this module
reads from the stream, BEFORE the round 1 and the frozen evaluators run, so every history it reads (guns picked up in this life and in
earlier lives, last enemy damage tick, last own kill tick) is of earlier steps.

Atoms, all read at the end of a control step:
  carry k of a gun   the gun is in hand with ammunition left at k step ends in a row, this one included
  upper k            the body stands (the game's own ground flag) on the upper platform at k step ends in a row. The grounded box centre
                     height on ARENA has two values only, -72.75 and 17.25; the cut is 0
  fall return        the game's own fall below the map: health loss and return to the last valid position (hazard_fall)
  full / untouched   the machinegun holds its full 128, the laser rifle its full 18, the shotgun its starting 32
Every count and flag starts again at a death, a respawn and a reset.

Symptom: bit ``32 + i`` of ``extra.engine_frames`` (the game's 64 bit frame counter framespassed as the hook prints it). The deadCount
channel of the frozen set and of round 1 has no free bit left. The hook sets the bit just before the step's state is printed and removes
it just after, so no frame of the game ever runs with it; a run reaches about 8 thousand frames per episode, far below 2**32.
"""
from __future__ import annotations

from typing import Any

from ufa.adapters.dungeon_of_quake.bugs import custom_refill_2026_12_14 as M1
from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

CAUSES = M1.CAUSES                         # the 15 frozen conditions
RF_CAUSES = M1.RF_CAUSES                   # round 1
GUNS, SG, MG, LZ, D40, D60 = M1.GUNS, M1.SG, M1.MG, M1.LZ, M1.D40, M1.D60
HALF_Y5 = 225000                           # adapter PLAYER_HALF_Y 2.25 in 1e-5 units: canonical z plus this is the printed box centre y
CARRY, UPPER, FULL_MG, FULL_LZ, START_SG = 15, 15, 128, 18, 32

RF2_CAUSES = (
    "DQ8-RF2-P01", "DQ8-RF2-P02", "DQ8-RF2-P03", "DQ8-RF2-P04", "DQ8-RF2-P05", "DQ8-RF2-P06", "DQ8-RF2-P07", "DQ8-RF2-P08",
    "DQ8-RF2-RP01", "DQ8-RF2-RP02", "DQ8-RF2-RP03", "DQ8-RF2-RP04", "DQ8-RF2-RP05", "DQ8-RF2-RP06", "DQ8-RF2-RP07", "DQ8-RF2-RP08",
    "DQ8-RF2-RP09",
)
RF2_IDX = {c: i for i, c in enumerate(RF2_CAUSES)}          # engine_frames bit 32 + i
RF2_CLASS = {c: "RP" if "-RP" in c else "P" for c in RF2_CAUSES}
FRAMES_BIT0 = 32
ALL_CAUSES = M1.ALL_CAUSES + RF2_CAUSES


class _Life2:
    __slots__ = ("pk", "le", "lk", "h1", "h2", "up", "fallm", "falll", "up5l", "ca", "cb", "cc", "cd")

    def __init__(self) -> None:
        self.pk = [False, False, False]                     # gun picked up in this life
        self.le = self.lk = M1.NONE                         # last tick of: enemy damage, own kill
        self.h1 = self.h2 = self.up = 0                     # running counts: machinegun carry, laser carry, upper platform
        self.fallm = self.falll = False                     # a fall return at a step after the machinegun (laser) pickup
        self.up5l = False                                   # upper 5 at a step after the laser pickup
        self.ca = self.cb = self.cc = self.cd = False       # the conditions of P01, P02, P03, P04 held at an earlier step


def rf2_passes(s: Stream) -> dict[str, list[int]]:
    """Step indices (stream records) at which each round 2 cause's gate passes, with the RP parts ``:prefix`` and ``:r``."""
    cache = getattr(s, "_dq8rf2_cache", None)
    if cache is not None:
        return cache
    out: dict[str, list[int]] = {c: [] for c in RF2_CAUSES}
    out.update({f"{c}:{part}": [] for c in RF2_CAUSES if RF2_CLASS[c] == "RP" for part in ("prefix", "r")})
    L, rpk = _Life2(), [False, False, False]
    for t in range(len(s)):
        o = s.obs(t)
        evs = o.get("events") or []
        types = {e.get("type") for e in evs}
        if t == 0 or "round_start" in types:
            L, rpk = _Life2(), [False, False, False]
            continue
        if "death" in types or "respawn" in types:
            rpk = [a or b for a, b in zip(rpk, L.pk)]
            L = _Life2()
            continue
        tick = int(o.get("tick"))
        ex, pex = o.get("extra") or {}, s.obs(t - 1).get("extra") or {}
        am = [int((ex.get("ammo") or {}).get(g) or 0) for g in GUNS]
        pam = [int((pex.get("ammo") or {}).get(g) or 0) for g in GUNS]
        me = o.get("self") or {}
        sx, sy, sz = M1._i5(me["pos"][0]), M1._i5(me["pos"][1]), M1._i5(me["pos"][2])
        pos = {a.get("id"): (M1._i5(a["pos"][0]), M1._i5(a["pos"][1])) for a in o.get("actors") or [] if a.get("pos")}
        ground = bool(ex.get("on_ground"))
        gun = M1._gun(me.get("weapon"))
        kills = [e.get("target") for e in evs if e.get("type") == "kill" and e.get("source") == AGENT]
        hit = any(e.get("type") == "damage_dealt" and e.get("source") == AGENT for e in evs)
        dmg = {e.get("detail") for e in evs if e.get("type") == "damage_taken" and e.get("target") == AGENT}
        npick = any(e.get("type") == "pickup" and e.get("source") == AGENT and e.get("detail") == "ammo" for e in evs)

        def far(k: Any, d: int) -> bool:
            p = pos.get(k)
            return p is not None and (sx - p[0]) ** 2 + (sy - p[1]) ** 2 >= d
        L.h1 = L.h1 + 1 if gun == MG and am[MG] > 0 else 0
        L.h2 = L.h2 + 1 if gun == LZ and am[LZ] > 0 else 0
        L.up = L.up + 1 if ground and sz + HALF_Y5 > 0 else 0
        a = L.pk[MG] and L.h1 >= CARRY
        b = L.fallm and am[MG] >= FULL_MG
        c = L.pk[LZ] and L.h2 >= CARRY
        d = L.pk[MG] and L.up >= UPPER
        nk = len(kills) >= 1
        k40 = any(far(k, D40) for k in kills)
        k60 = any(far(k, D60) for k in kills)
        kair = nk and not ground
        kf15 = nk and M1._within(L.le, tick, 15)
        kf8 = nk and M1._within(L.le, tick, 8)
        k2 = nk and M1._within(L.lk, tick, 30)
        hair = hit and not ground and M1._within(L.le, tick, 15)
        p = {
            "DQ8-RF2-P01": a,
            "DQ8-RF2-P02": b,
            "DQ8-RF2-P03": c,
            "DQ8-RF2-P04": d,
            "DQ8-RF2-P05": L.up5l and am[LZ] >= FULL_LZ,
            "DQ8-RF2-P06": (rpk[MG] or rpk[LZ]) and (L.h1 >= CARRY or L.h2 >= CARRY),
            "DQ8-RF2-P07": L.falll and L.h2 >= CARRY,
            "DQ8-RF2-P08": L.pk[MG] and am[SG] >= START_SG,
        }
        for cid, pre, done, r in (("DQ8-RF2-RP01", a, L.ca, k60), ("DQ8-RF2-RP02", a, L.ca, kair),
                                  ("DQ8-RF2-RP03", b, L.cb, kf15), ("DQ8-RF2-RP04", b, L.cb, k2),
                                  ("DQ8-RF2-RP05", c, L.cc, kf8), ("DQ8-RF2-RP06", c, L.cc, hair), ("DQ8-RF2-RP07", c, L.cc, k2),
                                  ("DQ8-RF2-RP08", d, L.cd, kf15), ("DQ8-RF2-RP09", d, L.cd, k40)):
            p[cid], p[f"{cid}:prefix"], p[f"{cid}:r"] = done and r, pre, r
        for key in out:
            if p[key]:
                out[key].append(t)
        # history, after the evaluation of the step
        L.ca, L.cb, L.cc, L.cd = L.ca or a, L.cb or b, L.cc or c, L.cd or d
        if "hazard_fall" in dmg:                             # pk still holds earlier steps only
            L.fallm, L.falll = L.fallm or L.pk[MG], L.falll or L.pk[LZ]
        if L.pk[LZ] and L.up >= 5:
            L.up5l = True
        if nk:
            L.lk = tick
        if "enemy_attack" in dmg:
            L.le = tick
        if npick:
            for g in range(3):
                if am[g] > pam[g]:
                    L.pk[g] = True
    try:
        s._dq8rf2_cache = out                      # type: ignore[attr-defined]
    except Exception:                             # noqa: BLE001
        pass
    return out


def dq8_passes(s: Stream) -> dict[str, list[int]]:
    """Every condition: the 15 frozen and the 11 round 1 ones from the unchanged round 1 module, and the round 2 ones."""
    return {**M1.dq8_passes(s), **rf2_passes(s)}


def gate_dq8rf2(s: Stream, P: Params, cfg: dict) -> list[int]:
    key = str(cfg["cause"]) + (f":{cfg['part']}" if cfg.get("part") else "")
    return list(rf2_passes(s)[key])


def oracle_dq8rf2_bit(s: Stream, P: Params, cfg: dict) -> list:
    """Fires at every observation whose ``extra.engine_frames`` has bit ``32 + cfg['idx']`` set."""
    b = FRAMES_BIT0 + int(cfg["idx"])
    out = []
    for t in range(1, len(s)):
        v = (s.obs(t).get("extra") or {}).get("engine_frames")
        if isinstance(v, int) and not isinstance(v, bool) and (v >> b) & 1:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="engine_frames_bit", detail={"bit": b, "engine_frames": v}))
    return out


def decode_frames(v: Any) -> set[str]:
    """Round 2 cause ids whose bit is set in one engine_frames value."""
    if not isinstance(v, int) or isinstance(v, bool):
        return set()
    return {c for c, i in RF2_IDX.items() if (v >> (FRAMES_BIT0 + i)) & 1}


decode_bits = M1.decode_bits                        # the dead_enemies channel: frozen and round 1 causes, unchanged
register_gate("DQ8RF2", gate_dq8rf2, replace=True)
register_oracle("DQ8RF2_BIT", oracle_dq8rf2_bit, replace=True)
