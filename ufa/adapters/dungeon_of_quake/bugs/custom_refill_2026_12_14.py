"""Gates and oracle of the Dungeon of Quake REFILL causes DQ8-RF-* (refill by adding, D164, 2026-12-14/15), beside the 15 frozen DQ8
conditions, which this module computes with the frozen code copied unchanged (custom_2026_12_08.py at tag bugs-dungeon_of_quake-freeze2).

Design: bugs-work/refill/DESIGN-DQ8-RF-2026-12-14.md. The frozen module is not imported or edited; its evaluator text is copied and
extended, so the frozen 15 conditions are computed by the same lines (checked by the FROZEN-EQUAL test on the clean RL2 leg).

ONE evaluator, two copies, as in the frozen set: the hook (ufahk.c support blocks DQ8RF-DEFS, DQ8RF-REC, DQ8RF-EVALFN, DQ8RF-RESET,
DQ8RF-EVAL) evaluates every refill cause at the end of each control step from exactly the facts this module reads from the stream, BEFORE
the frozen evaluator clears the step's facts; the frozen life history it reads (last enemy damage tick, guns picked up in this life, the
machinegun re-arm flag, the last two hit ticks per enemy) is the one the frozen evaluator keeps. Added facts: the gun of each own kill per
enemy (DQ8RF-REC), and two life flags of the refill set (DQ8RF-EVALFN): ``mgh`` (an own machinegun hit after the machinegun pickup in this
life, at an earlier step) and ``lzam`` (a laser rifle pickup in this life at a step after the machinegun pickup).

Symptom: bit ``8 + b`` of ``extra.dead_enemies`` as in the frozen set. Refill bits: b 15..22 (deadCount bits 23..30, never written by any
frozen build) and b 4, 9, 10 (bits 12, 17, 18: the dropped DQ8-R05, DQ8-P05, DQ8-RP01, whose conditions the frozen DLL computes but never
writes). Bit 31 (the sign) and bits 0..7 (the game's own count) are never used.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

GUNS = ("shotgun", "machinegun", "laserrifle")
MG, LZ = 1, 2
BIT0 = 8                                   # bits 0..7 of deadCount are the game's own kill count (ARENA has 9 enemies)
NONE = -1000000

# cause id -> bit index b (deadCount bit 8 + b). The order is the design table's order.
CAUSES = (
    "DQ8-R01", "DQ8-R02", "DQ8-R03", "DQ8-R04", "DQ8-R05",
    "DQ8-P01", "DQ8-P02", "DQ8-P03", "DQ8-P04", "DQ8-P05",
    "DQ8-RP01", "DQ8-RP02", "DQ8-RP03", "DQ8-RP04", "DQ8-RP05",
)
BIT = {c: i for i, c in enumerate(CAUSES)}
# REFILL (D164): the 11 new causes and their bit index b (deadCount bit 8 + b), design table order
SG = 0
RF_CAUSES = (
    "DQ8-RF-R01", "DQ8-RF-R02", "DQ8-RF-R03",
    "DQ8-RF-P01", "DQ8-RF-P02", "DQ8-RF-P03", "DQ8-RF-P04",
    "DQ8-RF-RP01", "DQ8-RF-RP02", "DQ8-RF-RP03", "DQ8-RF-RP04",
)
RF_BIT = {"DQ8-RF-R01": 15, "DQ8-RF-R02": 16, "DQ8-RF-R03": 17, "DQ8-RF-P01": 18, "DQ8-RF-P02": 19, "DQ8-RF-P03": 20,
          "DQ8-RF-P04": 21, "DQ8-RF-RP01": 22, "DQ8-RF-RP02": 4, "DQ8-RF-RP03": 9, "DQ8-RF-RP04": 10}
RF_CLASS = {c: ("RP" if "-RP" in c else "P" if "-P" in c else "R") for c in RF_CAUSES}
ALL_CAUSES = CAUSES + RF_CAUSES

D40 = (40 * 100000) ** 2                   # squared horizontal distance thresholds in (1e-5 units)^2
D60 = (60 * 100000) ** 2


def _i5(v: Any) -> int:
    return int(round(float(v) * 100000))


def _i4(v: Any) -> int:
    return int(round(float(v) * 10000))


def _gun(d: Any) -> int:
    return GUNS.index(d) if d in GUNS else 3


class _Life:
    __slots__ = ("lk", "le", "lf", "lh", "pk", "pk2", "killed", "ht", "mt", "mgh", "lzam")

    def __init__(self) -> None:
        self.lk = self.le = self.lf = self.lh = NONE       # last tick of: own kill, enemy damage, fall damage, health pickup
        self.pk = [False, False, False]                    # gun picked up in this life
        self.pk2 = False                                   # machinegun picked up in this life after a pick in an earlier life
        self.killed: set = set()                           # enemies killed by self in this life
        self.ht: dict = {}                                 # enemy -> last two ticks it was hit by self (latest first)
        self.mt: dict = {}                                 # the same, machinegun hits only
        self.mgh = False                                   # REFILL: an own machinegun hit after the machinegun pickup (earlier step)
        self.lzam = False                                  # REFILL: a laser rifle pickup at a step after the machinegun pickup


class _Run:
    __slots__ = ("rpk", "killed")

    def __init__(self) -> None:
        self.rpk = [False, False, False]                   # gun picked up in an earlier life of this run
        self.killed: set = set()                           # enemies killed by self in an earlier life of this run


def _push(d: dict, key: Any, tick: int) -> None:
    a = d.get(key)
    d[key] = [tick, a[0] if a else NONE]


def _within(last: int, tick: int, w: int) -> bool:
    return tick - w <= last <= tick - 1


def dq8_passes(s: Stream) -> dict[str, list[int]]:
    """Step indices (stream records) at which each DQ8 cause's gate passes, the 15 frozen conditions and the 11 refill causes.
    Cached on the stream object (attribute _dq8rf_cache, distinct from the frozen module's)."""
    cache = getattr(s, "_dq8rf_cache", None)
    if cache is not None:
        return cache
    out: dict[str, list[int]] = {c: [] for c in ALL_CAUSES}
    out.update({f"{c}:{part}": [] for c in ALL_CAUSES if c.startswith(("DQ8-RP", "DQ8-RF-RP")) for part in ("prefix", "r")})
    life, run = _Life(), _Run()
    for t in range(len(s)):
        o = s.obs(t)
        evs = o.get("events") or []
        types = {e.get("type") for e in evs}
        if t == 0 or "round_start" in types:
            life, run = _Life(), _Run()
            continue
        if "death" in types or "respawn" in types:
            for g in range(3):
                run.rpk[g] = run.rpk[g] or life.pk[g]
            run.killed |= life.killed
            life = _Life()
            continue
        tick = int(o.get("tick"))
        ex, pex = o.get("extra") or {}, s.obs(t - 1).get("extra") or {}
        am = [int((ex.get("ammo") or {}).get(g) or 0) for g in GUNS]
        pam = [int((pex.get("ammo") or {}).get(g) or 0) for g in GUNS]
        me = o.get("self") or {}
        sx, sz = _i5(me["pos"][0]), _i5(me["pos"][1])
        pos = {a.get("id"): (_i5(a["pos"][0]), _i5(a["pos"][1])) for a in o.get("actors") or [] if a.get("pos")}

        def d2(aid: Any) -> int:
            p = pos.get(aid)
            if p is None:
                return 0
            return (sx - p[0]) ** 2 + (sz - p[1]) ** 2
        kills = [(e.get("target"), _gun(e.get("detail"))) for e in evs if e.get("type") == "kill" and e.get("source") == AGENT]
        hits = [(e.get("target"), _i4(e.get("amount")), _gun(e.get("detail"))) for e in evs
                if e.get("type") == "damage_dealt" and e.get("source") == AGENT]
        dmg = {e.get("detail") for e in evs if e.get("type") == "damage_taken" and e.get("target") == AGENT}
        npick = sum(1 for e in evs if e.get("type") == "pickup" and e.get("source") == AGENT and e.get("detail") == "ammo")
        nhpick = sum(1 for e in evs if e.get("type") == "pickup" and e.get("source") == AGENT and e.get("detail") == "health")
        htg = {h[0] for h in hits}
        mtg = {h[0] for h in hits if h[2] == MG}
        nk = len(kills)
        p = {
            # R
            "DQ8-R01": len(htg) >= 2 and nk >= 1,
            "DQ8-R02": any(d2(k) >= D40 for k, _ in kills) and _within(life.lf, tick, 30),
            "DQ8-R03": any(d2(x) >= D40 and x in life.ht and life.ht[x][1] >= tick - 15 for x in htg),
            "DQ8-R04": nk >= 1 and _within(life.le, tick, 15),
            "DQ8-R05": nk >= 1 and _within(life.lk, tick, 30),
            # P
            "DQ8-P01": any(k in run.killed for k, _ in kills),
            "DQ8-P02": life.pk2 and any(g == MG for _, g in kills),
            "DQ8-P03": life.pk[MG] and any(g == MG for _, g in kills),
            "DQ8-P04": life.pk[LZ] and any(g == LZ for _, g in kills),
            "DQ8-P05": life.pk[MG] and pam[MG] > 96 and am[MG] <= 96,
            # RP
            "DQ8-RP01": nk >= 1 and _within(life.lh, tick, 45),
            "DQ8-RP02": any(k in run.killed for k, _ in kills) and _within(life.le, tick, 15),
            "DQ8-RP03": life.pk2 and any(x in life.mt and life.mt[x][1] >= tick - 15 for x in mtg),
            "DQ8-RP04": life.pk[MG] and any(g == MG and a >= 3000 for _, a, g in hits),
            "DQ8-RP05": life.pk[LZ] and any(g == LZ and d2(x) >= D60 for x, _, g in hits),
        }
        mgpick = npick > 0 and am[MG] > pam[MG]
        lzpick = npick > 0 and am[LZ] > pam[LZ]
        # parts of the RP chains (measurement only, the hook evaluates the full gates): the P prefix completes at the
        # step named here, the R link is the reflex condition alone
        # REFILL causes (design table bugs-work/refill/DESIGN-DQ8-RF-2026-12-14.md); every history read is of earlier steps
        sgk = [k for k, g in kills if g == SG]
        rf_r01 = bool(sgk) and _within(life.le, tick, 15)
        rf_r02 = any(k in life.ht and life.ht[k][1] >= tick - 15 for k in sgk)
        rf_r03 = nhpick > 0 and _within(life.le, tick, 15)
        mghit = any(g == MG for _, _, g in hits)
        lzhit = any(g == LZ for _, _, g in hits)
        rf_p01 = life.pk[MG] and mghit
        p.update({
            "DQ8-RF-R01": rf_r01,
            "DQ8-RF-R02": rf_r02,
            "DQ8-RF-R03": rf_r03,
            "DQ8-RF-P01": rf_p01,
            "DQ8-RF-P02": life.pk2 and mghit,
            "DQ8-RF-P03": life.pk[LZ] and lzhit,
            "DQ8-RF-P04": life.lzam and mghit,
            "DQ8-RF-RP01": life.mgh and rf_r01,
            "DQ8-RF-RP02": life.mgh and p["DQ8-R01"],
            "DQ8-RF-RP03": life.mgh and rf_r03,
            "DQ8-RF-RP04": life.mgh and rf_r02,
            # parts: the P prefix (DQ8-RF-P01's condition) and the R link alone
            "DQ8-RF-RP01:prefix": rf_p01, "DQ8-RF-RP01:r": rf_r01,
            "DQ8-RF-RP02:prefix": rf_p01, "DQ8-RF-RP02:r": p["DQ8-R01"],
            "DQ8-RF-RP03:prefix": rf_p01, "DQ8-RF-RP03:r": rf_r03,
            "DQ8-RF-RP04:prefix": rf_p01, "DQ8-RF-RP04:r": rf_r02,
        })
        p.update({
            "DQ8-RP01:prefix": nhpick > 0, "DQ8-RP01:r": nk >= 1,
            "DQ8-RP02:prefix": p["DQ8-P01"], "DQ8-RP02:r": p["DQ8-R04"],
            "DQ8-RP03:prefix": mgpick and run.rpk[MG],
            "DQ8-RP03:r": any(x in life.mt and life.mt[x][1] >= tick - 15 for x in mtg),
            "DQ8-RP04:prefix": mgpick, "DQ8-RP04:r": any(g == MG and a >= 3000 for _, a, g in hits),
            "DQ8-RP05:prefix": lzpick, "DQ8-RP05:r": any(g == LZ and d2(x) >= D60 for x, _, g in hits),
        })
        for c in out:
            if p[c]:
                out[c].append(t)
        # history, after the evaluation of the step
        if rf_p01:                                          # REFILL
            life.mgh = True
        if npick and am[LZ] > pam[LZ] and life.pk[MG]:      # REFILL: read before this step's pickup updates pk
            life.lzam = True
        if nk:
            life.lk = tick
            life.killed |= {k for k, _ in kills}
        if "enemy_attack" in dmg:
            life.le = tick
        if "hazard_fall" in dmg:
            life.lf = tick
        if nhpick:
            life.lh = tick
        if npick:
            for g in range(3):
                if am[g] > pam[g]:
                    if g == MG and run.rpk[MG]:
                        life.pk2 = True
                    life.pk[g] = True
        for x in htg:
            _push(life.ht, x, tick)
        for x in mtg:
            _push(life.mt, x, tick)
    try:
        s._dq8rf_cache = out                      # type: ignore[attr-defined]
    except Exception:                            # noqa: BLE001
        pass
    return out


def gate_dq8rf(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The gate of one DQ8 cause (cfg ``cause``), see the module text and the design table. With cfg ``part`` set to
    ``prefix`` or ``r`` (RP causes only), the P prefix completion steps or the R link alone, for the chain gate."""
    key = str(cfg["cause"]) + (f":{cfg['part']}" if cfg.get("part") else "")
    return list(dq8_passes(s)[key])


def oracle_dq8rf_bit(s: Stream, P: Params, cfg: dict) -> list:
    """Fires at every observation whose ``extra.dead_enemies`` has bit ``8 + cfg['bit']`` set. The shipped game keeps
    deadCount at the number of dead enemies (0 to 9 on ARENA), so the bit is never set by the game itself."""
    b = BIT0 + int(cfg["bit"])
    out = []
    for t in range(1, len(s)):
        v = (s.obs(t).get("extra") or {}).get("dead_enemies")
        if isinstance(v, int) and not isinstance(v, bool) and (v >> b) & 1:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="dead_enemies_bit",
                              detail={"bit": b, "dead_enemies": v}))
    return out


def decode_bits(v: Any) -> set[str]:
    """Cause ids whose bit is set in one dead_enemies value, under the REFILL map: the 12 armed frozen causes at their frozen bits, the
    11 refill causes at RF_BIT (b 4, 9 and 10 are the refill RP02, RP03, RP04, no longer the dropped frozen R05, P05, RP01)."""
    if not isinstance(v, int) or isinstance(v, bool):
        return set()
    return {c for c, b in REFILL_BIT.items() if (v >> (BIT0 + b)) & 1}


FROZEN_ARMED = ("DQ8-R01", "DQ8-R02", "DQ8-R03", "DQ8-R04", "DQ8-P01", "DQ8-P02", "DQ8-P03", "DQ8-P04",
                "DQ8-RP02", "DQ8-RP03", "DQ8-RP04", "DQ8-RP05")
REFILL_BIT = {**{c: BIT[c] for c in FROZEN_ARMED}, **RF_BIT}
assert len(set(REFILL_BIT.values())) == len(REFILL_BIT) == 23 and max(REFILL_BIT.values()) <= 22


register_gate("DQ8RF", gate_dq8rf, replace=True)
register_oracle("DQ8RF_BIT", oracle_dq8rf_bit, replace=True)
