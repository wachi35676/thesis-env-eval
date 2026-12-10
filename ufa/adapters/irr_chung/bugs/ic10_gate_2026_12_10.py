"""IC10 Python gates (irr_chung). The source of truth for any later port to an in-game evaluator.

gates(rows) takes the rows of ONE episode (CORE stream rows with 'obs' and 'action'; the first row is the reset row) and
returns {cause_id: [t, ...]} with every step t at which the gate passes. An episode is one process launch from the shipped
save; the agent's death does not end it (the game heals the agent to 100 and every monster in place, irr_chung.bas 2745 to
2760), so the weapon, the ammunition pool and every counter below run over the whole episode.

G0 at t: t >= 1, no death event at t-1 or t (self.alive is never false in this game; a death is the death and respawn pair).
Distances: 3D game units, own eye at t-1 to the victim's position at t-1.
"""
import math

LADDER = ["gun2", "axe", "axe2", "epee", "marteau", "masse", "epee2", "epee3", "epee4", "axe3"]  # next_weapon order from gun2
FAR = 9000.0       # far gun kill (coach and reflex_v3 p90 of gun kill distance is about 7000)
LONG = 7000.0
MID = 5000.0
NEAR = 3000.0
SPEED = 300.0      # own horizontal speed, units/s (walking forward is about 550 for reflex_v3)
TMOVE = 30.0       # victim motion between t-2 and t-1, units
FLICK = 8.0        # own yaw change in step t, degrees
AIR_DMG = 24.0     # a melee blow from the air deals (1+rnd)*30*whit >= 27; on the ground (1+rnd)*6*whit <= 18 (2380 to 2393);
                   # the adapter's amount is the raw fall of monstervie over the step, which at a kill adds the corpse decay
                   # of at most two more frames (1.5*kfps each, 2897, about 3.3) after the -70 clamp (2396): 18 + 3.3 < 24 < 27
LAST = 10          # the pool's last rounds
HP_BASE = 100.0    # health at the start and after a respawn; above it only after a potion
POOL0 = 230        # rounds at every episode start (the save); a 231st shot needs an ammunition box (2732 to 2737)
IDS = ["IC-R01", "IC-R02", "IC-R03", "IC-R04", "IC-R05", "IC-R06", "IC-R07", "IC-R08",
       "IC-P01", "IC-P02", "IC-P03", "IC-P04", "IC-P05", "IC-P06", "IC-P07", "IC-P08", "IC-P09", "IC-P10",
       "IC-RP01", "IC-RP02", "IC-RP03", "IC-RP04", "IC-RP05", "IC-RP06", "IC-RP07", "IC-RP08", "IC-RP09"]


def _ev(o, typ, src="self"):
    return [e for e in (o.get("events") or []) if e.get("type") == typ and (src is None or e.get("source") == src)]


def gates(rows):
    out = {k: [] for k in IDS}
    hp_full = {}
    for r in rows:
        for a in r["obs"].get("actors") or []:
            hp_full[a["id"]] = max(hp_full.get(a["id"], 0.0), float(a.get("hp") or 0.0))
    killed = {}            # monster id -> own kills of it so far in the episode
    death_since = {}       # monster id -> an agent death happened after the agent's last kill of it
    first_hit = {}         # monster id -> step of the first own hit since its last death or revival
    hits = []              # (t, target)
    gun_kills = []         # (t, target, dist)
    blows_on_me = {}       # monster id -> steps it damaged the agent
    held = set()           # weapons held so far in the episode
    shots = 0              # own gun shots so far in the episode, including t
    for t in range(len(rows)):
        o = rows[t]["obs"]; s = o["self"]
        held.add(s["weapon"])
        shots_t = sum(1 for e in _ev(o, "weapon_fired") if e.get("detail") == "gun2")
        shots += shots_t
        for e in _ev(o, "damage_taken", None):
            if isinstance(e.get("source"), int):
                blows_on_me.setdefault(e["source"], []).append(t)
        if t == 0:
            continue
        p = rows[t - 1]["obs"]; ps = p["self"]
        died = bool(_ev(o, "death", None))
        g0 = not died and not _ev(p, "death", None)
        acts_prev = {a["id"]: a for a in (p.get("actors") or [])}
        acts_now = {a["id"]: a for a in (o.get("actors") or [])}
        w = s["weapon"]; same_w = ps["weapon"] == w
        gun = w == "gun2" and same_w
        melee = w != "gun2" and same_w
        pos_k = LADDER.index(w) if w in LADDER else -1
        dmg_now = {}
        for e in _ev(o, "damage_dealt"):
            dmg_now[e["target"]] = max(dmg_now.get(e["target"], 0.0), float(e.get("amount") or 0.0))
        for e in _ev(o, "damage_dealt"):
            hits.append((t, e["target"]))
            first_hit.setdefault(e["target"], t)
        kills = []
        for e in _ev(o, "kill"):
            tid = e.get("target")
            d = math.dist(ps["pos"], acts_prev[tid]["pos"]) if tid in acts_prev else -1.0
            kills.append((tid, d, killed.get(tid, 0)))
        if g0:
            spd = math.hypot(s["vel"][0], s["vel"][1])
            dyaw = abs(((s["yaw_deg"] - ps["yaw_deg"] + 180.0) % 360.0) - 180.0)
            for (tid, d, prior) in kills:
                a1 = acts_prev.get(tid) or {}
                react = any(t - 4 <= u <= t for u in blows_on_me.get(tid, []))
                travel = prior >= 1 and not death_since.get(tid, True)
                if gun:
                    # R: a gun kill (the gun is held at the episode's start, so no selection is needed)
                    if d >= FAR: out["IC-R01"].append(t)
                    if d >= MID and spd >= SPEED: out["IC-R02"].append(t)
                    if react: out["IC-R03"].append(t)
                    if d >= NEAR and any(t - 8 <= u < t and v != tid and dd >= NEAR for (u, v, dd) in gun_kills):
                        out["IC-R04"].append(t)
                    if hp_full.get(tid, 0) >= 700 and sum(1 for (u, v) in hits if v == tid and t - 30 <= u <= t) >= 8:
                        out["IC-R05"].append(t)
                    if t >= 2 and d >= LONG:
                        a2 = {a["id"]: a for a in (rows[t - 2]["obs"].get("actors") or [])}.get(tid)
                        if a2 and "pos" in a1 and math.dist(a2["pos"], a1["pos"]) >= TMOVE:
                            out["IC-R06"].append(t)
                    if d >= NEAR and dyaw >= FLICK: out["IC-R07"].append(t)
                    if hp_full.get(tid, 0) >= 400 and tid in first_hit and t - first_hit[tid] <= 40: out["IC-R08"].append(t)
                    # RP with a gun kill as the last step
                    if travel and d >= MID: out["IC-RP01"].append(t)
                    if prior >= 1 and react: out["IC-RP02"].append(t)
                    if d >= NEAR and s.get("ammo_mag") is not None and s["ammo_mag"] <= LAST: out["IC-RP03"].append(t)
                    if d >= NEAR and "axe3" in held: out["IC-RP06"].append(t)
                    if d >= NEAR and float(s.get("hp") or 0) > HP_BASE: out["IC-RP07"].append(t)
                    pool = s.get("ammo_mag")
                    if d >= NEAR and pool is not None and pool > POOL0: out["IC-RP08"].append(t)
                    if d >= NEAR and shots_t >= 1 and shots > POOL0: out["IC-RP09"].append(t)
                    if pool is not None and pool > POOL0: out["IC-P10"].append(t)
                    # P: the gun re-selected after the whole ladder
                    if "axe3" in held: out["IC-P07"].append(t)
                if melee:
                    air = dmg_now.get(tid, 0.0) >= AIR_DMG
                    if pos_k >= 7: out["IC-P05"].append(t)
                    if pos_k == 1: out["IC-P06"].append(t)
                    if air and pos_k >= 5: out["IC-RP04"].append(t)
                    if air and pos_k in (1, 2): out["IC-RP05"].append(t)
                # P: kills of a monster on a later life (any weapon)
                if prior == 1: out["IC-P01"].append(t)
                if prior == 2: out["IC-P02"].append(t)
                # P: a kill while health is above 100 (only a potion lifts it there, 2701 to 2703)
                if float(s.get("hp") or 0) > HP_BASE: out["IC-P08"].append(t)
            # P03: a monster the agent killed comes back at full hp at t with no agent death since that kill
            for mid, a in acts_now.items():
                ap = acts_prev.get(mid)
                if ap is not None and not ap.get("alive") and a.get("alive") and killed.get(mid, 0) >= 1 \
                        and not death_since.get(mid, True) and float(a.get("hp") or 0) >= hp_full.get(mid, 0) - 1e-6:
                    out["IC-P03"].append(t)
            # P09: the agent's 231st or later gun shot of the episode fired at t (refused without an ammunition box)
            if shots_t >= 1 and shots > POOL0:
                out["IC-P09"].append(t)
            # P04: the gun's last round fired at t (the pool reaches 0)
            if gun and _ev(o, "weapon_fired") and any(e.get("detail") == "gun2" for e in _ev(o, "weapon_fired")) \
                    and s.get("ammo_mag") == 0 and (ps.get("ammo_mag") or 0) >= 1:
                out["IC-P04"].append(t)
        # bookkeeping after the gates of t
        if died:
            for k in death_since: death_since[k] = True
        for (tid, d, prior) in kills:
            killed[tid] = prior + 1; death_since[tid] = False; first_hit.pop(tid, None)
            if gun: gun_kills.append((t, tid, d))
        for mid, a in acts_now.items():
            ap = acts_prev.get(mid)
            if ap is not None and not ap.get("alive") and a.get("alive"):
                first_hit.pop(mid, None)
    for k in out:
        out[k] = sorted(set(out[k]))
    return out
