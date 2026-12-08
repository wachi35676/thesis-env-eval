"""Gates and oracle of the Dungeon of Quake DQ8 bug set (more-bugs task, 2026-12-08).

Design table: bugs-work/more1208/DESIGN-TABLE-2026-12-08.md. Labels follow the label rule of 2026-12-07
(BUG-LABEL-RULE-2026-12-07.md), adopted after reach numbers of earlier sets had been seen.

ONE evaluator, two copies. The hook (ufahk.c support blocks DQ8-REC, DQ8-EVAL, DQ8-END, DQ8-RESET) evaluates every
cause at the end of each control step from exactly the facts this module reads from the stream:

* the events of the step, as the hook's own ``add_ev`` emits them (the adapter forwards them with ``player`` renamed
  ``self``): own ``kill`` and ``damage_dealt`` (target id, amount printed with 4 decimals, the gun in hand),
  ``damage_taken`` of the agent (detail ``enemy_attack``, ``hazard_fall``, ``hazard_thorns``), own ``pickup``
  (detail ``ammo`` or ``health``), and ``death`` / ``respawn`` of any source;
* the state at the end of the step: the hook's step counter ``tick``, the ammunition of the three guns, the agent's
  position and every enemy's position (x and z as printed with 5 decimals);
* the ammunition at the previous observation.

A step that carries ``death`` or ``respawn`` ends the life: it counts nothing and the life history is folded into
the run history. An observation that carries ``round_start`` (an episode reset, ``do_reset`` in the hook) starts a new
run: all history is cleared. Windows are counted in hook ticks (the observation's ``tick``), never in record indices
or game time. Distances are horizontal, compared as exact integers in units of 1e-5 game units, amounts as exact
integers in units of 1e-4, so the hook and this module take the same decision on every step.

The symptom of every cause is one bit of ``extra.dead_enemies`` (the game's ``enemy_data.deadCount``, recounted by the
game every frame at doq.odin 742 to 747 and read only by the HUD text at menu.odin 64). The hook ORs bit ``8 + b`` of
cause ``b`` into deadCount after the last frame of a step whose gate passed, just before the observation is sent;
the game's own recount clears it in the next frame. Nothing in the game, the coach, reflex_v3 or the human-like
layer reads that field, so the effect is neutral to play. The oracle fires at every observation that shows the bit.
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

D40 = (40 * 100000) ** 2                   # squared horizontal distance thresholds in (1e-5 units)^2
D60 = (60 * 100000) ** 2


def _i5(v: Any) -> int:
    return int(round(float(v) * 100000))


def _i4(v: Any) -> int:
    return int(round(float(v) * 10000))


def _gun(d: Any) -> int:
    return GUNS.index(d) if d in GUNS else 3


class _Life:
    __slots__ = ("lk", "le", "lf", "lh", "pk", "pk2", "killed", "ht", "mt")

    def __init__(self) -> None:
        self.lk = self.le = self.lf = self.lh = NONE       # last tick of: own kill, enemy damage, fall damage, health pickup
        self.pk = [False, False, False]                    # gun picked up in this life
        self.pk2 = False                                   # machinegun picked up in this life after a pick in an earlier life
        self.killed: set = set()                           # enemies killed by self in this life
        self.ht: dict = {}                                 # enemy -> last two ticks it was hit by self (latest first)
        self.mt: dict = {}                                 # the same, machinegun hits only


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
    """Step indices (stream records) at which each DQ8 cause's gate passes. Cached on the stream object."""
    cache = getattr(s, "_dq8_cache", None)
    if cache is not None:
        return cache
    out: dict[str, list[int]] = {c: [] for c in CAUSES}
    out.update({f"{c}:{part}": [] for c in CAUSES if c.startswith("DQ8-RP") for part in ("prefix", "r")})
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
        s._dq8_cache = out                      # type: ignore[attr-defined]
    except Exception:                            # noqa: BLE001
        pass
    return out


def gate_dq8(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The gate of one DQ8 cause (cfg ``cause``), see the module text and the design table. With cfg ``part`` set to
    ``prefix`` or ``r`` (RP causes only), the P prefix completion steps or the R link alone, for the chain gate."""
    key = str(cfg["cause"]) + (f":{cfg['part']}" if cfg.get("part") else "")
    return list(dq8_passes(s)[key])


def oracle_dq8_bit(s: Stream, P: Params, cfg: dict) -> list:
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
    """Cause ids whose bit is set in one dead_enemies value."""
    if not isinstance(v, int) or isinstance(v, bool):
        return set()
    return {c for c, b in BIT.items() if (v >> (BIT0 + b)) & 1}


register_gate("DQ8", gate_dq8, replace=True)
register_oracle("DQ8_BIT", oracle_dq8_bit, replace=True)
