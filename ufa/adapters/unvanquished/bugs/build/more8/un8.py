"""un8.py: the UN8 feature tracker for Unvanquished (bug worker, 2026-12-08). SOURCE OF TRUTH for every UN8 gate.

One Tracker per episode. step(obs) is called with the reset observation first (index 0) and then with every step's observation, in
order, and returns the feature dict F of that control step. Every gate of the set is a boolean expression over F (table CAUSES in
gates8.py). The patched game's evaluator (ufa8_eval in sgame/thesis_ctl.cpp) is a line by line port of step(): it runs once at the
end of each control step, before the hook prints the state, and reads the same quantities the hook prints, quantised the same way
(own position and velocity as integers of 1/100 unit, other bodies' positions as integers of 1/10 unit times 10).

Reads authoritative state only: obs["self"], obs["extra"], obs["actors"], obs["events"]. Never the action, never obs["perceived"].
Every feature is False (or 0) on a step where the agent is not alive at the end of the step, and on the first alive step of a life.
"""
from __future__ import annotations

MOD_BLASTER, MOD_RIFLE = 2, 4          # meansOfDeath_t, shared/bg_public.h 1178 and 1180 (MOD_BLASTER, MOD_MACHINEGUN)
EVOLVED = ("level1", "level2", "level2upg", "level3", "level3upg", "level4")   # not a spawn class (sg_cmds.cpp 2071 to 2074)
RIFLE = "rifle"
WIN_BURST = 11                         # control steps of 133 ms: 1.5 s
WIN_REACT = 7                          # 0.9 s
WIN_FRESH = 11                         # 1.5 s after a completed reload
NEVER = -1000000
BOOLS = ("H", "K", "HB", "KB", "RDONE", "DRY", "REFILL", "REFILLC", "EMPTY", "far", "mid", "run", "jog", "air", "burst", "react",
         "tmove", "evo", "fresh", "low", "rl", "rl2")


def q100(v):
    return int(round(float(v) * 100.0))


class Tracker:
    def __init__(self):
        self.n = -1                    # index of the last observation
        self.p_alive = False           # previous step: alive, weapon is the rifle, magazine, spare clips
        self.p_rifle = False
        self.p_ammo = 0
        self.p_clips = 0
        self.hit_steps = [NEVER] * 8   # ring of the last 8 rifle hit steps of this life
        self.hit_n = 0
        self.dmg_step = NEVER          # last step with damage taken from an enemy, this life
        self.rdone_step = NEVER        # last completed reload, this life
        self.pos_prev = {}             # other client -> position (1/100 unit) at the end of the previous step

    def step(self, obs):
        self.n += 1
        n = self.n
        me, ex = obs["self"], obs["extra"]
        alive = bool(me["alive"])
        rifle = alive and me.get("weapon") == RIFLE
        ammo = int(me["ammo_mag"]) if rifle and me.get("ammo_mag") is not None else 0
        clips = int(ex.get("clips") or 0)
        F = {k: False for k in BOOLS}
        acts = {}
        for a in obs["actors"]:
            if a.get("kind") == "bot":
                acts[a["id"]] = a
        if alive and not self.p_alive:
            # the first alive step of a life (the reset observation is one): every count of the life starts again, and the
            # events of this step are not read
            self.hit_steps = [NEVER] * 8
            self.hit_n = 0
            self.dmg_step = NEVER
            self.rdone_step = NEVER
        elif alive:
            # ---- magazine, reload, refill: differences of ps.ammo and ps.clips with the rifle held at both ends of the step
            if rifle and self.p_rifle:
                if clips == self.p_clips - 1:
                    F["RDONE"] = True
                    self.rdone_step = n
                elif clips > self.p_clips or (clips == self.p_clips and ammo > self.p_ammo):
                    F["REFILL"] = True
                    F["REFILLC"] = clips > self.p_clips
                if ammo == 0 and self.p_ammo > 0:
                    F["DRY"] = True
                if ammo == 0 and clips == 0 and (self.p_ammo > 0 or self.p_clips > 0):
                    F["EMPTY"] = True
            F["rl"] = rifle and clips <= 5                           # at least one spare clip was used since the last spawn or refill
            F["rl2"] = rifle and clips <= 4
            # ---- events of this step
            nh, nb, kr, kb, taken = 0, 0, False, False, False
            tg = []
            for e in obs["events"]:
                d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
                t = e.get("type")
                if t == "hit" and d.get("target_kind") == "client":
                    if d.get("mod") == MOD_RIFLE:
                        nh += 1
                        tg.append(e.get("target"))
                    elif d.get("mod") == MOD_BLASTER:
                        nb += 1
                        tg.append(e.get("target"))
                elif t == "kill":
                    if d.get("mod") == MOD_RIFLE:
                        kr = True
                    elif d.get("mod") == MOD_BLASTER:
                        kb = True
                elif t == "damage_taken" and d.get("rel") == "enemy":
                    taken = True
            if nh or nb:
                F["H"] = nh > 0
                F["HB"] = nb > 0 and nh == 0
                F["K"] = kr and nh > 0
                F["KB"] = kb and nb > 0 and nh == 0
                mx = [q100(v) for v in me["pos"]]
                vx = [q100(v) for v in (me.get("vel") or [0.0, 0.0, 0.0])]
                hs2 = vx[0] * vx[0] + vx[1] * vx[1]
                d2min, mv2max, evo = -1, 0, False
                for tid in tg:
                    a = acts.get(tid)
                    if a is None:
                        continue
                    ax = [q100(v) for v in a["pos"]]
                    d2 = (mx[0] - ax[0]) ** 2 + (mx[1] - ax[1]) ** 2 + (mx[2] - ax[2]) ** 2
                    if d2min < 0 or d2 < d2min:
                        d2min = d2
                    pp = self.pos_prev.get(tid)
                    if pp is not None:
                        mv2 = (pp[0] - ax[0]) ** 2 + (pp[1] - ax[1]) ** 2 + (pp[2] - ax[2]) ** 2
                        if mv2 > mv2max:
                            mv2max = mv2
                    if a.get("class") in EVOLVED:
                        evo = True
                F["far"] = d2min >= 40000 * 40000                      # nearest hit body at 400 units or more
                F["mid"] = d2min >= 25000 * 25000                      # 250 units or more
                F["run"] = hs2 >= 25000 * 25000                        # own horizontal speed 250 units per second or more
                F["jog"] = hs2 >= 15000 * 15000                        # 150 units per second or more
                F["air"] = not ex.get("onground")
                F["burst"] = sum(1 for s in self.hit_steps if n - s <= WIN_BURST) >= 2
                F["react"] = n - self.dmg_step <= WIN_REACT
                F["tmove"] = mv2max >= 2000 * 2000                     # a hit body moved 20 units or more during this step
                F["evo"] = evo
                F["fresh"] = n - self.rdone_step <= WIN_FRESH
                F["low"] = rifle and self.p_rifle and ammo <= 10
            if nh:
                self.hit_steps[self.hit_n % 8] = n
                self.hit_n += 1
            if taken:
                self.dmg_step = n
        # ---- history for the next step
        self.pos_prev = {tid: [q100(v) for v in a["pos"]] for tid, a in acts.items()}
        self.p_alive, self.p_rifle, self.p_ammo, self.p_clips = alive, rifle, ammo, clips
        return F
