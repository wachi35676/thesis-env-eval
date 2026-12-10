"""TH10 tracker (theasis, 2026-12-10): the Python port of the pure tracker block TH10-TRACK in the patched main.js.

The in game evaluator (patched main.js, block TH10-EVAL) builds one snapshot S of the game's own objects at the end of every
control step (and one baseline at the end of the reset's settling frames) and calls the tracker; this module builds the same S
from a recorded observation row (snap_from_obs) and runs the same tracker, line by line. Only +, -, * and comparisons on numbers
are used, so both sides compute the same values. The port proof (bugs-work/th10/jscheck10.py) runs the JS block cut verbatim out
of the patched file in node on S built from recorded rows and compares every step's feature record with this module.

S fields: h (player.health), x, z (camera position), w (currentWeapon), ammo (5 ints), eh (per enemy max(0, health)),
ea (per enemy not destroyed), ex, ez (per enemy centre of the shootable box, the hook's own aimCentre), picks (names of the
collectibles taken in this step, in the game's own collectibleList order).
"""
from __future__ import annotations

START = [50, 25, 25, 30, 10]      # engine.js addPistol: pistol, shotgun, ak47, rayGun, lightingGun starting ammo
PACK_OF = {"pistolAmmo": 0, "shotgunAmmo": 1, "akAmmo": 2, "raygunAmmo": 3, "lightninggunAmmo": 4}


def snap_from_obs(obs):
    x = obs["extra"]
    s = obs["self"]
    picks = [e.get("detail") for e in obs.get("events") or [] if e.get("type") == "pickup"]
    acts = obs["actors"]
    return {"h": x["health_raw"], "x": s["pos"][0], "z": s["pos"][1], "w": x["weapon_index"],
            "ammo": list(x["ammo_all"]),
            "eh": [a["hp"] for a in acts], "ea": [bool(a["alive"]) for a in acts],
            "ex": [a["pos"][0] for a in acts], "ez": [a["pos"][1] for a in acts], "picks": picks}


class Tracker:
    """step(S) once per control step; reset(S) at a life start (the reset observation). Returns the feature record F of the step,
    or None on a reset row and on the first step after it when no earlier snapshot exists."""

    def __init__(self):
        self.p1 = None

    def reset(self, S):
        self.p1 = S                 # snapshot at the end of the previous step
        self.p2 = None              # snapshot at the end of the step before that
        self.t = 0
        self.shots = [0, 0, 0, 0, 0]
        self.packs = [0, 0, 0, 0, 0]
        self.hpk = 0                # health packs taken in this life
        self.hitT = []              # steps with an own hit
        self.killT = []             # steps with an own kill
        self.dmgT = []              # steps with damage taken
        self.hitWho = []            # [step, enemy index] of every own hit

    def step(self, S):
        if self.p1 is None:
            self.reset(S)
            return None
        P = self.p1
        Q = self.p2
        self.t = self.t + 1
        t = self.t
        w = S["w"]
        n = len(S["eh"])
        hits = []
        kills = []
        for i in range(n):
            if P["ea"][i] and S["eh"][i] < P["eh"][i]:
                hits.append(i)
            if P["ea"][i] and not S["ea"][i]:
                kills.append(i)
        fired = S["ammo"][w] < P["ammo"][w]
        if fired:
            self.shots[w] = self.shots[w] + 1
        shots = self.shots[w]
        dmg = P["h"] - S["h"] > 0
        alive = S["h"] > 0 and P["h"] > 0
        # own motion over the step BEFORE this one (the shot of a step fires before its frames, from P's place)
        own2 = -1.0
        if Q is not None:
            own2 = (P["x"] - Q["x"]) * (P["x"] - Q["x"]) + (P["z"] - Q["z"]) * (P["z"] - Q["z"])
        # per hit target: squared horizontal distance at the shot (P), target motion and range change over the step before
        hd2 = []
        hmv2 = []
        hgrow = []
        for i in hits:
            dx = P["ex"][i] - P["x"]
            dz = P["ez"][i] - P["z"]
            d2 = dx * dx + dz * dz
            hd2.append(d2)
            if Q is not None:
                mx = P["ex"][i] - Q["ex"][i]
                mz = P["ez"][i] - Q["ez"][i]
                hmv2.append(mx * mx + mz * mz)
                qx = Q["ex"][i] - Q["x"]
                qz = Q["ez"][i] - Q["z"]
                hgrow.append(d2 - (qx * qx + qz * qz))
            else:
                hmv2.append(-1.0)
                hgrow.append(-1.0e9)
        kd2 = []
        for i in kills:
            dx = P["ex"][i] - P["x"]
            dz = P["ez"][i] - P["z"]
            kd2.append(dx * dx + dz * dz)
        # recent history BEFORE this step
        lastDmg = self.dmgT[-1] if len(self.dmgT) > 0 else -1000
        lastHit = self.hitT[-1] if len(self.hitT) > 0 else -1000
        lastKill = self.killT[-1] if len(self.killT) > 0 else -1000
        hitsIn4 = 0
        for u in self.hitT:
            if t - u <= 4:
                hitsIn4 = hitsIn4 + 1
        otherHit2 = False
        for hw in self.hitWho:
            if t - hw[0] <= 2:
                for i in hits:
                    if hw[1] != i:
                        otherHit2 = True
        F = {"t": t, "alive": alive, "w": w, "fired": fired, "shots": shots, "start": START[w],
             "hits": hits, "kills": kills, "hd2": hd2, "hmv2": hmv2, "hgrow": hgrow, "kd2": kd2,
             "own2": own2, "dmg": dmg, "hprev": P["h"], "lastDmg": lastDmg, "lastHit": lastHit,
             "lastKill": lastKill, "hitsIn4": hitsIn4, "otherHit2": otherHit2,
             "packs": list(self.packs), "hpk": self.hpk}
        # history update AFTER the features (packs taken in this step count from the next step on: the shot came first)
        if len(hits) > 0:
            self.hitT.append(t)
            for i in hits:
                self.hitWho.append([t, i])
        if len(kills) > 0:
            self.killT.append(t)
        if dmg:
            self.dmgT.append(t)
        for nm in S["picks"]:
            if nm in PACK_OF:
                k = PACK_OF[nm]
                self.packs[k] = self.packs[k] + 1
            if nm == "healthPack":
                self.hpk = self.hpk + 1
        self.p2 = P
        self.p1 = S
        return F


def run_rows(rows):
    """Feature records of a recorded episode (rows with 'obs'): a reset row (tick 0) starts a new life."""
    tr = Tracker()
    out = []
    for r in rows:
        o = r.get("obs")
        if o is None:
            continue
        S = snap_from_obs(o)
        if int(o.get("tick", 1)) == 0:
            tr.reset(S)
            out.append(None)
            continue
        out.append(tr.step(S))
    return out
