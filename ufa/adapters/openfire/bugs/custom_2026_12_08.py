"""OpenFire set OF8 (2026-12-08 rebuild): the gate (type OF8) and the oracle (type OF8_BIT).

The gate is a LINE BY LINE PORT of the patched build's evaluator (scripts/player/player.gd, support block OF8-EVAL,
function ofb8_eval). The evaluator runs once per control step in the bridge's _send_state (bridge/of_bridge.gd, support
block OF8-EVALCALL), on the round-tripped text of the very state the bridge is about to publish (JSON.parse_string of the
line), so the game side and this port read the same numbers. The port reads the canonical observation the adapter makes
from that state (ufa/adapters/openfire/adapter.py _to_canonical): every field it uses is a copy of a bridge field (pos and
vel through _vec, (x, y, z) -> (x, -z, y), which the evaluator applies in the same way):
  self.alive, self.weapon, self.ammo_mag, self.ammo_reserve, self.hp, self.pos, self.vel,
  extra.kills, extra.shots_hit, extra.on_floor, extra.openfire_action, actors[].id, actors[].pos.
Float thresholds are compared on squares in the same summation order on both sides (no sqrt, no hypot).
Every predicate needs the agent alive at t-1 and at t (one life). Windows are in control steps.

The oracle reads the symptom channel extra.grenades: the evaluator ORs 4 << bit into the agent's grenade count for the
step (clean value MAX_GRENADES = 2 on every observed step of the agent in team deathmatch: player.gd line 199 and 2063; the
agent cannot throw, of_bridge.gd maps no throw verb; a grenade pickup is refused at 2 or more, pickup.gd line 208), so
code = grenades >> 2 and grenades & 3 == 2. The count is restored before the next state is built (support block
OF8-RESTORE). No arm and no human-like layer reads extra.grenades (design table section 3).

Standard library only.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

PREDS = (
    "cs3", "closestrafe", "double8", "react3", "farkill30", "tgtmove", "track3far20", "backpedal", "retal2", "trackkill",
    "triple20", "flickkill", "strafekill",
    "sgkill", "pkill", "rlsg_hit", "rlpistol", "rlp_kill", "rlsg_kill", "phit",
    "sgkill12", "pfarkill25", "sgcs2", "rlrifle_kill6", "rlrifle_cs3", "sgreact6", "pretal4", "sgmovekill", "sgretal4",
    "pdouble10", "rlsg_kill6", "ptgtmove", "rlrifle_far30", "sgdouble10",
    "pre_sg", "pre_ps", "pre_rlrifle", "pre_rlsg",
)


def dec(a: Any) -> tuple[int, int, int]:
    """(move, turn, verb) of the Discrete(58) id the bridge applied (of_bridge.gd _apply_action); verb -1 for a < 50."""
    if not isinstance(a, int) or isinstance(a, bool):
        return 0, 0, -1
    if a < 50:
        return a // 10, (a % 10) // 2, -1
    return 0, 0, a


def d2(p: Any, q: Any) -> float:
    a = float(p[0]) - float(q[0])
    b = float(p[1]) - float(q[1])
    c = float(p[2]) - float(q[2])
    return a * a + b * b + c * c


def near(pos: Any, vis: list) -> float:
    """Squared distance to the nearest enemy in the list, -1.0 when the list is empty."""
    n = -1.0
    for e in vis:
        q = d2(pos, e["pos"])
        if n < 0.0 or q < n:
            n = q
    return n


def all_far(pos: Any, vis: list, lim2: float) -> bool:
    """At least one enemy in the list and every one at squared distance lim2 or more."""
    if len(vis) == 0:
        return False
    for e in vis:
        if d2(pos, e["pos"]) < lim2:
            return False
    return True


class Eval:
    """The evaluator's state and step function (ofb8_eval). step(obs) is called with observation t = 0, 1, 2, ... and
    returns the dict of predicate name -> True for the predicates that hold at t."""

    def __init__(self) -> None:
        self.prev: dict | None = None
        self.m: dict = {}

    def life(self, t: int) -> None:
        m = self.m
        m["strafe_n"] = 0
        m["strafe_id"] = 0
        m["turn_n"] = 0
        m["turn_id"] = 0
        m["fast_n"] = 0
        m["back_n"] = 0
        m["trk_far"] = 0
        m["last_kill"] = -1000
        m["kills"] = []
        m["last_dmg"] = -1000
        m["seen_at"] = -1000
        m["rl_rifle"] = 0
        m["rl_shotgun"] = 0
        m["rl_pistol"] = 0
        m["rl_rifle_t"] = -1000
        m["rl_shotgun_t"] = -1000

    def step(self, o: dict) -> dict:
        p: dict = {}
        t = int((o.get("extra") or {}).get("step") or 0) if self.prev is not None else 0
        if self.prev is None or t == 0:
            self.prev = o
            self.m = {}
            self.life(0)
            return p
        q = self.prev
        self.prev = o
        me = o["self"]
        ex = o["extra"]
        pm = q["self"]
        px = q["extra"]
        m = self.m
        alive0 = bool(pm.get("alive"))
        alive1 = bool(me.get("alive"))
        if alive1 and not alive0:
            self.life(t)
        both = alive0 and alive1
        mv, tn, vb = dec(ex.get("openfire_action"))
        w0 = pm.get("weapon") or ""
        w1 = me.get("weapon") or ""
        mag0 = int(pm.get("ammo_mag") or 0)
        mag1 = int(me.get("ammo_mag") or 0)
        res0 = int(pm.get("ammo_reserve") or 0)
        res1 = int(me.get("ammo_reserve") or 0)
        hit = int(ex.get("shots_hit") or 0) > int(px.get("shots_hit") or 0)
        nk = int(ex.get("kills") or 0) - int(px.get("kills") or 0)
        kill = nk > 0
        vel = me.get("vel")
        sp2 = float(vel[0]) * float(vel[0]) + float(vel[1]) * float(vel[1])
        onf1 = bool(ex.get("on_floor"))
        vis0 = q.get("actors") or []
        vis1 = o.get("actors") or []
        pos0 = pm.get("pos")
        pos1 = me.get("pos")
        n0 = near(pos0, vis0)
        n1 = near(pos1, vis1)
        # ---- trackers
        if both and (mv == 3 or mv == 4):
            if m["strafe_id"] == mv:
                m["strafe_n"] = m["strafe_n"] + 1
            else:
                m["strafe_n"] = 1
            m["strafe_id"] = mv
        else:
            m["strafe_n"] = 0
            m["strafe_id"] = 0
        if both and (tn == 1 or tn == 2):
            if m["turn_id"] == tn:
                m["turn_n"] = m["turn_n"] + 1
            else:
                m["turn_n"] = 1
            m["turn_id"] = tn
        else:
            m["turn_n"] = 0
            m["turn_id"] = 0
        if both and (tn == 3 or tn == 4):
            m["fast_n"] = m["fast_n"] + 1
        else:
            m["fast_n"] = 0
        if both and mv == 2:
            m["back_n"] = m["back_n"] + 1
        else:
            m["back_n"] = 0
        if both and hit and n1 >= 400.0:
            m["trk_far"] = m["trk_far"] + 1
        else:
            m["trk_far"] = 0
        tm = False
        if both and len(vis1) > 0 and len(vis0) > 0:
            bi = None
            bq = -1.0
            for e in vis1:
                qq = d2(pos1, e["pos"])
                if bq < 0.0 or qq < bq:
                    bq = qq
                    bi = e
            for e in vis0:
                if int(e["id"]) == int(bi["id"]) and d2(e["pos"], bi["pos"]) >= 0.25:
                    tm = True
        if both and len(vis0) == 0 and len(vis1) > 0:
            m["seen_at"] = t
        if both and float(me.get("hp") or 0.0) < float(pm.get("hp") or 0.0):
            m["last_dmg"] = t
        rl = False
        if both and w0 == w1 and mag1 > mag0:
            if w1 == "rifle" and res1 < res0:
                rl = True
                m["rl_rifle"] = m["rl_rifle"] + 1
                m["rl_rifle_t"] = t
            if w1 == "shotgun" and res1 < res0:
                rl = True
                m["rl_shotgun"] = m["rl_shotgun"] + 1
                m["rl_shotgun_t"] = t
            if w1 == "pistol" and res1 == res0:
                rl = True
                m["rl_pistol"] = m["rl_pistol"] + 1
        sg = w0 == "shotgun" and w1 == "shotgun"
        ps = w0 == "pistol" and w1 == "pistol"
        rf = w0 == "rifle" and w1 == "rifle"
        cs3 = hit and m["strafe_n"] >= 3 and ((m["strafe_id"] == 3 and tn == 2) or (m["strafe_id"] == 4 and tn == 1))
        cs2 = hit and m["strafe_n"] >= 2 and ((m["strafe_id"] == 3 and tn == 2) or (m["strafe_id"] == 4 and tn == 1))
        rkill = kill and m["last_kill"] >= 0 and t - m["last_kill"] <= 8
        if both and kill:
            for _i in range(nk):
                m["kills"].append(t)
        k20 = 0
        for k in m["kills"]:
            if t - k <= 20:
                k20 = k20 + 1
        if both:
            # ---- R
            if cs3:
                p["cs3"] = True
            if hit and (mv == 3 or mv == 4) and sp2 >= 16.0 and n1 >= 0.0 and n1 <= 64.0:
                p["closestrafe"] = True
            if rkill:
                p["double8"] = True
            if hit and m["seen_at"] >= 0 and t - m["seen_at"] <= 3:
                p["react3"] = True
            if kill and all_far(pos0, vis0, 900.0):
                p["farkill30"] = True
            if hit and tm and (tn == 1 or tn == 2):
                p["tgtmove"] = True
            if m["trk_far"] >= 3:
                p["track3far20"] = True
            if hit and m["back_n"] >= 2 and sp2 >= 9.0 and n1 >= 0.0 and n1 <= 225.0:
                p["backpedal"] = True
            if kill and t - m["last_dmg"] <= 2:
                p["retal2"] = True
            if kill and tm and m["turn_n"] >= 2:
                p["trackkill"] = True
            if kill and k20 >= 3:
                p["triple20"] = True
            if kill and m["fast_n"] >= 2:
                p["flickkill"] = True
            if kill and sp2 >= 16.0 and (mv == 3 or mv == 4):
                p["strafekill"] = True
            # ---- P
            if kill and sg:
                p["sgkill"] = True
            if kill and ps:
                p["pkill"] = True
            if hit and sg and m["rl_shotgun"] >= 1:
                p["rlsg_hit"] = True
            if rl and w1 == "pistol":
                p["rlpistol"] = True
            if kill and ps and m["rl_pistol"] >= 1:
                p["rlp_kill"] = True
            if kill and sg and m["rl_shotgun"] >= 1:
                p["rlsg_kill"] = True
            if hit and ps:
                p["phit"] = True
            # ---- RP
            if kill and sg and n0 >= 144.0:
                p["sgkill12"] = True
            if kill and ps and all_far(pos0, vis0, 625.0):
                p["pfarkill25"] = True
            if sg and cs2:
                p["sgcs2"] = True
            if kill and rf and m["rl_rifle"] >= 1 and t - m["rl_rifle_t"] <= 6:
                p["rlrifle_kill6"] = True
            if rf and cs3 and m["rl_rifle"] >= 1:
                p["rlrifle_cs3"] = True
            if kill and sg and m["seen_at"] >= 0 and t - m["seen_at"] <= 6:
                p["sgreact6"] = True
            if kill and ps and t - m["last_dmg"] <= 4:
                p["pretal4"] = True
            if kill and sg and sp2 >= 16.0:
                p["sgmovekill"] = True
            if kill and sg and t - m["last_dmg"] <= 4:
                p["sgretal4"] = True
            if kill and ps and m["last_kill"] >= 0 and t - m["last_kill"] <= 10:
                p["pdouble10"] = True
            if kill and sg and m["rl_shotgun"] >= 1 and t - m["rl_shotgun_t"] <= 6:
                p["rlsg_kill6"] = True
            if kill and ps and tm:
                p["ptgtmove"] = True
            if kill and rf and m["rl_rifle"] >= 1 and all_far(pos0, vis0, 900.0):
                p["rlrifle_far30"] = True
            if kill and sg and m["last_kill"] >= 0 and t - m["last_kill"] <= 10:
                p["sgdouble10"] = True
            # ---- prefixes of the RP chains (gate links only, no bit)
            if sg:
                p["pre_sg"] = True
            if ps:
                p["pre_ps"] = True
            if m["rl_rifle"] >= 1:
                p["pre_rlrifle"] = True
            if m["rl_shotgun"] >= 1:
                p["pre_rlsg"] = True
        if both and kill:
            m["last_kill"] = t
        return p


_CACHE: dict[int, tuple[Stream, list[dict]]] = {}


def run_eval(s: Stream) -> list[dict]:
    """Predicates per step of one stream (index = step), cached per stream object."""
    c = _CACHE.get(id(s))
    if c is not None and c[0] is s:
        return c[1]
    E = Eval()
    out = [E.step(s.obs(t)) for t in range(len(s))]
    if len(_CACHE) > 64:
        _CACHE.clear()
    _CACHE[id(s)] = (s, out)
    return out


def gate_of8(s: Stream, P: Params, cfg: dict) -> list[int]:
    """OF8: every step t at which predicate cfg ``pred`` holds (the evaluator port above)."""
    name = cfg["pred"]
    if name not in PREDS:
        raise ValueError(f"unknown OF8 predicate {name}")
    return [t for t, d in enumerate(run_eval(s)) if d.get(name)]


def code_at(s: Stream, t: int) -> int | None:
    """The OF8 code of step t from extra.grenades (None when the field is missing or not an integer)."""
    v = s.extra(t, "grenades")
    if isinstance(v, bool) or not isinstance(v, int):
        if isinstance(v, float) and v == int(v):
            v = int(v)
        else:
            return None
    if v & 3 != 2:
        return None
    return v >> 2


def oracle_of8_bit(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """OF8_BIT: every step whose grenade count carries the cause's bit (rewritten every step, not latched)."""
    bit = int(cfg["bit"])
    out = []
    for t in range(len(s)):
        c = code_at(s, t)
        if c is not None and (c >> bit) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="of8_bit",
                              detail={"bit": bit, "grenades": s.extra(t, "grenades")}))
    return out


register_gate("OF8", gate_of8)
register_oracle("OF8_BIT", oracle_of8_bit)
