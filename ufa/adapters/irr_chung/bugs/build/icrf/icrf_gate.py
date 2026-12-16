"""ICRF Python gates (irr_chung refill, 2026-12-15, BRIEF-NEWCAUSES-2026-12-14). The source of truth for the hook evaluator's port
(bugs-work/icrf/ic10_eval.c, the ICRF insertion blocks). Seventeen NEW causes IC-RF-*; the frozen IC10 gates (ic10_gate.py) are not
touched and not imported here.

gates(rows) takes the rows of ONE episode (CORE stream rows with 'obs'; the first row is the reset row) and returns
{cause_id: [t, ...]}. prefix(rows) returns {rp_id: [t, ...]}, the RP's P state at each step (analysis only, the chain's first link).

Conventions (as ic10_gate.py): G0 at t: t >= 1, no death event at t-1 or t. A "gun kill" is an own kill at t with the gun (gun2)
held at t-1 and t; a "gun hit" an own damage_dealt at t with the gun held at t-1 and t. Distances: 3D game units, own position at
t-1 to the target's position at t-1, compared SQUARED (no square root on either side of the port). Own velocity: self.vel at t
(the adapter's (p(t) - p(t-1)) / dt, game units per second): vel[0], vel[1] horizontal (game x, game z), vel[2] vertical (game y).
The game sends no ground flag; vertical speed is the own vertical velocity over the control step. Lateral speed: the component of
own horizontal velocity across the horizontal line from own position to the target, tested squared:
    dx, dz = target - own (horizontal); h2 = dx*dx + dz*dz; cr = vel0*dz - vel1*dx;  lateral >= L  iff  h2 > 0 and cr*cr >= L*L*h2.
Own gun shots so far: weapon_fired events with detail gun2, summed over rows 0..t (the frozen gates' counter). The pool: self.ammo_mag
at t (reported while the gun is held). A kill of a monster "revived by travel": the agent killed it before in the episode and has not
died since (the frozen gates' travel flag): the dead monster came back only because the agent moved out of its range.
"""

IDS = ["IC-RF-R01", "IC-RF-R02", "IC-RF-R03", "IC-RF-R04", "IC-RF-R05",
       "IC-RF-P01", "IC-RF-P02", "IC-RF-P03", "IC-RF-P04", "IC-RF-P05",
       "IC-RF-RP01", "IC-RF-RP02", "IC-RF-RP03", "IC-RF-RP04", "IC-RF-RP05", "IC-RF-RP06", "IC-RF-RP07"]
RP_IDS = [b for b in IDS if "-RP" in b]
GUN = "gun2"
VZ_HI = 300.0          # own vertical speed (units/s); the frozen evaluator's AIR_VZ
VZ_LO = 150.0
LAT = 250.0            # own horizontal speed across the line of fire (units/s); walking is about 550
SPD = 300.0            # own horizontal speed (units/s), the frozen IC-R02 constant
NEAR2 = 3000.0 * 3000.0
MID2 = 5000.0 * 5000.0
LONG2 = 7000.0 * 7000.0
POOL_A = 50            # pool at 50 or less: 180 or more own shots since the 230 round start
POOL_B = 80            # pool at 80 or less: 150 or more own shots
POOL_C = 30            # pool at 30 or less: 200 or more own shots
S150, S180, S200 = 150, 180, 200   # own gun shots so far (RP prefixes)


def _ev(o, typ, src="self"):
    return [e for e in (o.get("events") or []) if e.get("type") == typ and (src is None or e.get("source") == src)]


def _d2(a, b):
    x = a[0] - b[0]
    y = a[1] - b[1]
    z = a[2] - b[2]
    return x * x + y * y + z * z


def _lat(ps, ap, v):
    dx = ap[0] - ps[0]
    dz = ap[1] - ps[1]
    h2 = dx * dx + dz * dz
    cr = v[0] * dz - v[1] * dx
    return h2 > 0.0 and cr * cr >= LAT * LAT * h2


def _walk(rows):
    """One pass over the episode; returns (gates, prefixes)."""
    out = {k: [] for k in IDS}
    pre = {k: [] for k in RP_IDS}
    killed = {}            # monster id -> own kills of it so far
    death_since = {}       # monster id -> an agent death after the agent's last kill of it (default True)
    shots = 0              # own gun shots so far, including t
    ka = 0                 # gun kills made at G0 with the pool at POOL_A or less, so far
    kb = 0                 # gun kills made at G0 with the pool at POOL_B or less, so far
    rev = False            # an own kill of a monster revived by travel happened at an EARLIER step
    for t in range(len(rows)):
        o = rows[t]["obs"]
        s = o["self"]
        shots += sum(1 for e in _ev(o, "weapon_fired") if e.get("detail") == GUN)
        if shots >= S180:
            pre["IC-RF-RP01"].append(t); pre["IC-RF-RP02"].append(t)
        if shots >= S150:
            pre["IC-RF-RP03"].append(t); pre["IC-RF-RP07"].append(t)
        if shots >= S200:
            pre["IC-RF-RP04"].append(t)
        if rev:
            pre["IC-RF-RP05"].append(t); pre["IC-RF-RP06"].append(t)
        if t == 0:
            continue
        p = rows[t - 1]["obs"]
        ps = p["self"]
        died = bool(_ev(o, "death", None))
        g0 = not died and not _ev(p, "death", None)
        acts_prev = {a["id"]: a for a in (p.get("actors") or [])}
        w = s["weapon"]
        gun = w == GUN and ps["weapon"] == w
        kills = []
        for e in _ev(o, "kill"):
            tid = e.get("target")
            kills.append((tid, killed.get(tid, 0)))
        rev_now = False
        if g0 and gun:
            v = s.get("vel") or [0.0, 0.0, 0.0]   # None only on the reset row, which is never gated
            vy = v[2]
            pool = s.get("ammo_mag")
            hit_seen = []
            for e in _ev(o, "damage_dealt"):
                tid = e["target"]
                if tid in hit_seen:
                    continue
                hit_seen.append(tid)
                if tid in acts_prev:
                    d2 = _d2(ps["pos"], acts_prev[tid]["pos"])
                    if abs(vy) >= VZ_HI and d2 >= MID2: out["IC-RF-R04"].append(t)
            for (tid, prior) in kills:
                travel = prior >= 1 and not death_since.get(tid, True)
                if travel: out["IC-RF-P04"].append(t)
                if pool is not None and pool <= POOL_A:
                    out["IC-RF-P01"].append(t)
                    ka += 1
                    if ka >= 2: out["IC-RF-P02"].append(t)
                if pool is not None and pool <= POOL_B:
                    kb += 1
                    if kb >= 3: out["IC-RF-P03"].append(t)
                if pool is not None and pool <= POOL_C: out["IC-RF-P05"].append(t)
                if tid not in acts_prev:
                    continue
                d2 = _d2(ps["pos"], acts_prev[tid]["pos"])
                lat = _lat(ps["pos"], acts_prev[tid]["pos"], v)
                if abs(vy) >= VZ_HI and d2 >= NEAR2: out["IC-RF-R01"].append(t)
                if abs(vy) >= VZ_LO and d2 >= MID2: out["IC-RF-R02"].append(t)
                if vy >= VZ_LO and d2 >= NEAR2: out["IC-RF-R03"].append(t)
                if lat and d2 >= MID2: out["IC-RF-R05"].append(t)
                if shots >= S180 and abs(vy) >= VZ_HI and d2 >= NEAR2: out["IC-RF-RP01"].append(t)
                if shots >= S180 and lat and d2 >= MID2: out["IC-RF-RP02"].append(t)
                if shots >= S150 and abs(vy) >= VZ_LO and d2 >= NEAR2: out["IC-RF-RP03"].append(t)
                if shots >= S200 and v[0] * v[0] + v[1] * v[1] >= SPD * SPD and d2 >= LONG2: out["IC-RF-RP04"].append(t)
                if rev and abs(vy) >= VZ_HI and d2 >= MID2: out["IC-RF-RP05"].append(t)
                if rev and lat and d2 >= LONG2: out["IC-RF-RP06"].append(t)
                if shots >= S150 and lat and d2 >= MID2: out["IC-RF-RP07"].append(t)
        # bookkeeping after the gates of t (any weapon, any G0 state)
        for (tid, prior) in kills:
            if prior >= 1 and not death_since.get(tid, True):
                rev_now = True
        if died:
            for k in death_since:
                death_since[k] = True
        for (tid, prior) in kills:
            killed[tid] = prior + 1
            death_since[tid] = False
        if rev_now:
            rev = True
    for k in out:
        out[k] = sorted(set(out[k]))
    return out, pre


def gates(rows):
    return _walk(rows)[0]


def prefix(rows):
    return _walk(rows)[1]
