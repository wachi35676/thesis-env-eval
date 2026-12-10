"""irr chung bug set IC10 (irr_chung bug worker, 2026-12-10): the ufa.bugs plugin (gate IC10, gate part IC10_PART, oracle
IC10_CHAN) over the Python gates of ic10_gate_2026_12_10.py, a byte copy of bugs-work/ic10/ic10_gate.py (sha256 88b4759a...),
the source of truth of which the hook's evaluator (bugs-work/ic10/ic10_eval.c, linked into the patched proxy my_irr_wrapper.dll)
is a line by line port.

The channel. The patched hook adds "bc":[n,...] (the 1 based numbers, in IDS order, of the ARMED causes whose gate passes at this
step) to the state reply of the SAME step, only when not empty, and "ba":[armed numbers] to every reply while armed. The shipped
adapter drops both keys, so no body and no layer sees them; the bug driver (bugs-work/ic10/live_ic10.py install_channel) copies
"bc" into obs extra.ufa_chan for the recorder only. Nothing in the game reads either. A cause acts at EVERY step its gate passes.
A game crash row (an "error" event: the adapter's copy of the last observation) carries the previous step's channel and is left
out of the mirror.

RP gates are written as chains (ufa.bugs requires it): the prefix part (IC10_PART, analysis only) is the RP's P state at the step,
the last link the whole gate; every whole gate step lies inside its prefix, so the chain passes exactly at the whole gate's steps.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from . import ic10_gate_2026_12_10 as G

IDS = list(G.IDS)
NUM = {cid: n + 1 for n, cid in enumerate(IDS)}
PREFIX_IDS = ["IC-R03", "IC-RP01", "IC-RP02", "IC-RP03", "IC-RP04", "IC-RP05", "IC-RP07", "IC-RP08", "IC-RP09"]


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{cause id: [steps where its gate passes]} for one episode (row 0 the reset observation)."""
    return G.gates([{"obs": o} for o in observations])


def _ev(o, typ, src="self"):
    return [e for e in (o.get("events") or []) if e.get("type") == typ and (src is None or e.get("source") == src)]


def prefix_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{id: [steps where its P prefix state holds]} (analysis only), for the causes counted as RP after the audit:
    R03 an own hit on some monster at or before t; RP01 some monster killed earlier by the agent with no agent death since;
    RP02 some monster killed earlier by the agent; RP03 the gun pool at 10 or less; RP04 a weapon at ladder position 5 or more held;
    RP05 the axe or axe2 held; RP07 health above 100; RP08 the pool above 230; RP09 more than 230 own gun shots so far."""
    out = {k: [] for k in PREFIX_IDS}
    killed, since_death, hit = set(), set(), False
    shots = 0
    for t, o in enumerate(observations):
        s = o["self"]
        shots += sum(1 for e in _ev(o, "weapon_fired") if e.get("detail") == "gun2")
        if _ev(o, "damage_dealt"):
            hit = True
        w = s.get("weapon")
        k = G.LADDER.index(w) if w in G.LADDER else -1
        am = s.get("ammo_mag")
        if hit:
            out["IC-R03"].append(t)
        if since_death:
            out["IC-RP01"].append(t)
        if killed:
            out["IC-RP02"].append(t)
        if am is not None and am <= G.LAST:
            out["IC-RP03"].append(t)
        if k >= 5:
            out["IC-RP04"].append(t)
        if k in (1, 2):
            out["IC-RP05"].append(t)
        if float(s.get("hp") or 0) > G.HP_BASE:
            out["IC-RP07"].append(t)
        if am is not None and am > G.POOL0:
            out["IC-RP08"].append(t)
        if shots > G.POOL0:
            out["IC-RP09"].append(t)
        if _ev(o, "death", None):
            since_death.clear()
        for e in _ev(o, "kill"):
            killed.add(e.get("target"))
            since_death.add(e.get("target"))
    return out


def chan_of(obs: Mapping[str, Any]):
    v = (obs.get("extra") or {}).get("ufa_chan")
    return None if v is None else [int(x) for x in v]


def _crash(o) -> bool:
    return any(e.get("type") == "error" for e in (o.get("events") or []))


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{cause id: [steps whose recorded channel names it]} (the act of the cause, decoded at every step; crash rows left out)."""
    name = {n: c for c, n in NUM.items()}
    out = {c: [] for c in IDS}
    for t, o in enumerate(observations):
        if _crash(o):
            continue
        for n in chan_of(o) or ():
            out.setdefault(name.get(n, f"num{n}"), []).append(t)
    return out


def mirror(observations: Sequence[Mapping[str, Any]], armed=None) -> dict:
    """Recorded channel against the gates at EVERY step: per armed cause gate steps, acts, acts off gate, silent gate passes; plus
    steps with no channel key and values no armed cause owns. Crash rows are left out."""
    arm = set(IDS) if armed is None else set(armed)
    gs = {c: set(v) for c, v in gate_steps(observations).items()}
    res = {c: {"gate": 0, "acts": 0, "off": 0, "silent": 0} for c in IDS if c in arm}
    missing = bad = 0
    name = {n: c for c, n in NUM.items()}
    for t, o in enumerate(observations):
        if _crash(o):
            continue
        rec = chan_of(o)
        if rec is None:
            missing += 1
            rec = []
        got = set()
        for n in rec:
            if n not in name or name[n] not in res:
                bad += 1
            else:
                got.add(name[n])
        for c in res:
            g = t in gs[c]
            res[c]["gate"] += g
            res[c]["acts"] += c in got
            res[c]["off"] += (c in got) and not g
            res[c]["silent"] += g and c not in got
    return {"per_cause": res, "missing": missing, "bad": bad, "steps": len(observations)}


def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_ic10(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def gate_ic10_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(prefix_steps(obs)[cfg["id"]])

    def oracle_ic10(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="ic10_chan", detail={"id": cfg["id"], "num": NUM[cfg["id"]]})
                for t in oracle_steps(obs).get(cfg["id"], [])]

    register_gate("IC10", gate_ic10, replace=True)
    register_gate("IC10_PART", gate_ic10_part, replace=True)
    register_oracle("IC10_CHAN", oracle_ic10, replace=True)


_register()
