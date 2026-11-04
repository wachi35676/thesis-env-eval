"""A tiny fake FPS used as the reference "game" for the dummy adapter and the tests.

It stands in for a real game process: run as ``python -m ufa.adapters._dummy.game
--port P`` it listens on TCP and speaks newline-delimited JSON, exactly as a
real T1 hook would (``{"cmd": "reset", "seed": s}``, ``{"cmd": "step",
"action": {...}}``, ``{"cmd": "close"}``; every reply is one canonical obs).

The world: a 40 m x 40 m flat arena (x, y), z up, five round pillars that block
line of sight, three hostile bots that chase and shoot, one friendly NPC that
wanders, two pickups and one capture zone. 60 ticks per second, 8 ticks per
control step (7.5 Hz). All randomness comes from ``random.Random(seed)``, so the
same seed and actions give the same trajectory. Standard library only.

Continuous look (contract 1.1): ``Action.look = (dyaw, dpitch)`` is applied as an
angular RATE, ``dyaw / 8`` and ``dpitch / 8`` per physics tick over the step's eight
ticks, never as one snap (Stage 3H ruling R10). A shot is resolved at the start of
the step, from the orientation BEFORE that step's sweep, so a step that is still
travelling onto a target fires off target (R10 item 2). ``target=True`` adds one
stationary, non-shooting hostile (id 200) in view of the spawn, for aim tests. The
eye height for the current stance is published as ``extra.eye_height_now`` (R14).
"""
from __future__ import annotations

import argparse
import math
import random
import sys
from typing import Any

from ufa.base import JsonLineChannel
from ufa.contract import (PITCH_DEG, TURN_DEG, Action, make_event, wrap_deg)

TICK_HZ = 60
TICKS_PER_STEP = 8
DT = 1.0 / TICK_HZ
ARENA = 40.0
PILLARS = [(12.0, 12.0, 2.5), (28.0, 14.0, 3.0), (20.0, 28.0, 2.0), (10.0, 30.0, 2.5), (30.0, 30.0, 2.0)]
EYE = 1.6
FOV_DEG = 75.0
WEAPONS = {"blaster": {"mag": 12, "reserve": 48, "dmg": 25.0, "cone": 4.0, "range": 30.0},
           "shotgun": {"mag": 6, "reserve": 24, "dmg": 45.0, "cone": 8.0, "range": 12.0}}
WEAPON_ORDER = ["blaster", "shotgun"]
PICKUPS = [{"id": "health", "pos": (5.0, 35.0)}, {"id": "armor", "pos": (35.0, 5.0)}]
ZONE = (20.0, 20.0, 3.0)
TARGET_HEIGHT = 1.2          # the shot's elevation test aims at actor z + 1.2 (torso centre)
CROUCH_EYE = EYE * 0.6
STATIC_TARGET = {"id": 200, "pos": (16.0, 8.0)}   # 10.2 m from the spawn, 34 deg right of its heading


def seg_blocked(a: tuple[float, float], b: tuple[float, float]) -> bool:
    """True if the 2D segment a-b passes through any pillar."""
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L2 = dx * dx + dy * dy
    for cx, cy, r in PILLARS:
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((cx - ax) * dx + (cy - ay) * dy) / L2))
        px, py = ax + t * dx, ay + t * dy
        if (px - cx) ** 2 + (py - cy) ** 2 < r * r:
            return True
    return False


def push_out(x: float, y: float, rad: float = 0.4) -> tuple[float, float]:
    """Keep a body inside the arena and outside every pillar."""
    x = min(ARENA - rad, max(rad, x))
    y = min(ARENA - rad, max(rad, y))
    for cx, cy, r in PILLARS:
        d = math.hypot(x - cx, y - cy)
        if d < r + rad:
            if d < 1e-6:
                x, d = x + 1e-3, 1e-3
            k = (r + rad) / d
            x, y = cx + (x - cx) * k, cy + (y - cy) * k
    return x, y


class DummyGame:
    """The whole simulation. ``reset`` and ``step`` return canonical observations."""

    def __init__(self, n_bots: int = 3, max_steps: int = 0, frag_limit: int = 0,
                 target: bool = False) -> None:
        self.n_bots, self.max_steps, self.frag_limit = n_bots, max_steps, frag_limit
        self.target = bool(target)
        self.rng = random.Random(0)
        self.tick = 0
        self.steps = 0

    # ---------------------------------------------------------------- episode
    def reset(self, seed: int) -> dict[str, Any]:
        self.rng = random.Random(seed)
        self.tick = self.steps = 0
        self.events: list[dict[str, Any]] = []
        self.p = {"x": 6.0, "y": 6.0, "z": 0.0, "vz": 0.0, "yaw": 45.0, "pitch": 0.0,
                  "hp": 100.0, "armor": 0.0, "alive": True, "crouched": False,
                  "respawn_in": 0, "reload_in": 0, "w": 0, "kills": 0, "deaths": 0,
                  "ammo": {k: [v["mag"], v["reserve"]] for k, v in WEAPONS.items()},
                  "vx": 0.0, "vy": 0.0, "zone_steps": 0, "look_rate": (0.0, 0.0)}
        self.actors: list[dict[str, Any]] = []
        for i in range(self.n_bots):
            self.actors.append(self._spawn_bot(i + 1))
        if self.target:
            tx, ty = STATIC_TARGET["pos"]
            self.actors.append({"id": STATIC_TARGET["id"], "kind": "bot", "team": 2, "x": tx, "y": ty,
                                "z": 0.0, "hp": 60.0, "alive": True, "hostile": True, "respawn_in": 0,
                                "goal": (tx, ty), "static": True})
        self.actors.append({"id": 100, "kind": "npc", "team": 1, "x": 20.0, "y": 8.0, "z": 0.0,
                            "hp": 50.0, "alive": True, "hostile": False, "respawn_in": 0,
                            "goal": (20.0, 8.0)})
        self.pickups = [{"id": p["id"], "pos": p["pos"], "avail": True, "respawn_in": 0}
                        for p in PICKUPS]
        self.events.append(make_event("round_start", self.tick, detail={"seed": seed}))
        return self.obs()

    def _spawn_bot(self, bid: int) -> dict[str, Any]:
        corners = [(34.0, 34.0), (34.0, 22.0), (22.0, 36.0), (36.0, 10.0)]
        x, y = corners[(bid - 1 + self.rng.randrange(4)) % 4]
        return {"id": bid, "kind": "bot", "team": 2, "x": x, "y": y, "z": 0.0, "hp": 60.0,
                "alive": True, "hostile": True, "respawn_in": 0, "goal": (x, y)}

    def step(self, a: Action) -> dict[str, Any]:
        self.events = []
        self.steps += 1
        p = self.p
        if not p["alive"]:
            p["look_rate"] = (0.0, 0.0)
            p["respawn_in"] -= 1
            if p["respawn_in"] <= 0:
                p.update(x=6.0, y=6.0, z=0.0, vz=0.0, hp=100.0, armor=0.0, alive=True, yaw=45.0, pitch=0.0)
                self.events.append(make_event("respawn", self.tick, target="self"))
        else:
            self._player_act(a)
        for _ in range(TICKS_PER_STEP):          # physics at 60 Hz
            self._physics_tick()
        self._actors_act()
        self._pickups_and_zone()
        return self.obs()

    # ---------------------------------------------------------------- player
    def _player_act(self, a: Action) -> None:
        p = self.p
        if a.look is not None:
            # continuous look: a rate integrated over the step's ticks (see _physics_tick)
            p["look_rate"] = (a.look[0] / TICKS_PER_STEP, a.look[1] / TICKS_PER_STEP)
        else:
            p["look_rate"] = (0.0, 0.0)
            p["yaw"] = wrap_deg(p["yaw"] + TURN_DEG[a.turn])
            p["pitch"] = max(-80.0, min(80.0, p["pitch"] + PITCH_DEG[a.pitch]))
        p["crouched"] = bool(a.crouch)
        speed = 5.0 * (0.5 if p["crouched"] else 1.0)
        yr = math.radians(p["yaw"])
        fwd, left = (math.cos(yr), math.sin(yr)), (-math.sin(yr), math.cos(yr))
        mv = {0: (0, 0), 1: fwd, 2: (-fwd[0], -fwd[1]), 3: left, 4: (-left[0], -left[1])}[a.move]
        p["vx"], p["vy"] = mv[0] * speed, mv[1] * speed
        if a.jump and p["z"] <= 0.0 and not p["crouched"]:
            p["vz"] = 5.0
        if a.next_weapon:
            p["w"] = (p["w"] + 1) % len(WEAPON_ORDER)
            p["reload_in"] = 0
        wid = WEAPON_ORDER[p["w"]]
        ammo = p["ammo"][wid]
        if p["reload_in"] > 0:
            p["reload_in"] -= 1
            if p["reload_in"] == 0:
                take = min(WEAPONS[wid]["mag"] - ammo[0], ammo[1])
                ammo[0] += take
                ammo[1] -= take
        elif a.reload and ammo[1] > 0 and ammo[0] < WEAPONS[wid]["mag"]:
            p["reload_in"] = 2
        elif a.fire and ammo[0] > 0:
            ammo[0] -= 1
            self.events.append(make_event("weapon_fired", self.tick, source="self", detail=wid))
            self._resolve_shot(wid)
        if a.use:
            pass  # nothing usable in the dummy world: `use` is supported but has no target

    def _resolve_shot(self, wid: str) -> None:
        p, w = self.p, WEAPONS[wid]
        eye = (p["x"], p["y"], p["z"] + (CROUCH_EYE if p["crouched"] else EYE))
        best = None
        for ac in self.actors:
            if not ac["alive"]:
                continue
            dx, dy = ac["x"] - eye[0], ac["y"] - eye[1]
            dist = math.hypot(dx, dy)
            if dist > w["range"] or seg_blocked((eye[0], eye[1]), (ac["x"], ac["y"])):
                continue
            bearing = math.degrees(math.atan2(dy, dx))
            elev = math.degrees(math.atan2(ac["z"] + TARGET_HEIGHT - eye[2], max(dist, 1e-6)))
            if abs(wrap_deg(bearing - p["yaw"])) <= w["cone"] and abs(elev - p["pitch"]) <= 12.0:
                if best is None or dist < best[0]:
                    best = (dist, ac)
        if best is None:
            return
        ac = best[1]
        dmg = min(w["dmg"], ac["hp"])
        ac["hp"] -= dmg
        self.events.append(make_event("hit", self.tick, source="self", target=ac["id"], detail=wid))
        self.events.append(make_event("damage_dealt", self.tick, source="self", target=ac["id"], amount=dmg))
        if ac["hp"] <= 0:
            ac["alive"], ac["respawn_in"] = False, 15
            if ac["hostile"]:
                p["kills"] += 1
            self.events.append(make_event("kill", self.tick, source="self", target=ac["id"],
                                          detail={"friendly": not ac["hostile"]}))

    def _physics_tick(self) -> None:
        self.tick += 1
        p = self.p
        if p["alive"]:
            ry, rp = p["look_rate"]
            if ry or rp:
                p["yaw"] = wrap_deg(p["yaw"] + ry)
                p["pitch"] = max(-80.0, min(80.0, p["pitch"] + rp))
            p["x"], p["y"] = push_out(p["x"] + p["vx"] * DT, p["y"] + p["vy"] * DT)
            if p["z"] > 0.0 or p["vz"] > 0.0:
                p["vz"] -= 15.0 * DT
                p["z"] = max(0.0, p["z"] + p["vz"] * DT)
                if p["z"] == 0.0:
                    p["vz"] = 0.0

    # ---------------------------------------------------------------- others
    def _actors_act(self) -> None:
        p = self.p
        for ac in self.actors:
            if not ac["alive"]:
                ac["respawn_in"] -= 1
                if ac["respawn_in"] <= 0:
                    if ac.get("static"):
                        fresh = {**ac, "x": STATIC_TARGET["pos"][0], "y": STATIC_TARGET["pos"][1], "hp": 60.0}
                    elif ac["kind"] == "bot":
                        fresh = self._spawn_bot(ac["id"])
                    else:
                        fresh = {**ac, "x": 20.0, "y": 8.0, "hp": 50.0}
                    ac.update(fresh, alive=True)
                    self.events.append(make_event("respawn", self.tick, target=ac["id"]))
                continue
            if ac.get("static"):
                continue                     # the aim target neither moves nor shoots
            dist = math.hypot(p["x"] - ac["x"], p["y"] - ac["y"])
            sees = p["alive"] and not seg_blocked((ac["x"], ac["y"]), (p["x"], p["y"]))
            if ac["hostile"] and sees and dist < 18.0:
                goal = (p["x"], p["y"]) if dist > 6.0 else (ac["x"], ac["y"])
                if self.rng.random() < 0.15:
                    self._bot_shoots(ac)
            else:
                if math.hypot(ac["goal"][0] - ac["x"], ac["goal"][1] - ac["y"]) < 0.5:
                    ac["goal"] = (self.rng.uniform(2, ARENA - 2), self.rng.uniform(2, ARENA - 2))
                goal = ac["goal"]
            gx, gy = goal[0] - ac["x"], goal[1] - ac["y"]
            gd = math.hypot(gx, gy)
            if gd > 1e-6:
                stepd = min(gd, 3.0 * TICKS_PER_STEP * DT)
                ac["x"], ac["y"] = push_out(ac["x"] + gx / gd * stepd, ac["y"] + gy / gd * stepd)

    def _bot_shoots(self, ac: dict[str, Any]) -> None:
        p = self.p
        dmg = 6.0
        absorbed = min(p["armor"], dmg / 2)
        p["armor"] -= absorbed
        taken = min(p["hp"], dmg - absorbed)
        p["hp"] -= taken
        self.events.append(make_event("damage_taken", self.tick, source=ac["id"], target="self", amount=taken))
        if p["hp"] <= 0:
            p["alive"], p["respawn_in"], p["vx"], p["vy"] = False, 8, 0.0, 0.0
            p["deaths"] += 1
            self.events.append(make_event("death", self.tick, source=ac["id"], target="self"))

    def _pickups_and_zone(self) -> None:
        p = self.p
        for pk in self.pickups:
            if not pk["avail"]:
                pk["respawn_in"] -= 1
                pk["avail"] = pk["respawn_in"] <= 0
                continue
            if p["alive"] and math.hypot(p["x"] - pk["pos"][0], p["y"] - pk["pos"][1]) < 1.5:
                if pk["id"] == "health":
                    p["hp"] = min(100.0, p["hp"] + 40.0)
                else:
                    p["armor"] = min(100.0, p["armor"] + 50.0)
                pk["avail"], pk["respawn_in"] = False, 50
                self.events.append(make_event("pickup", self.tick, target="self", detail=pk["id"]))
        inside = p["alive"] and math.hypot(p["x"] - ZONE[0], p["y"] - ZONE[1]) < ZONE[2]
        p["zone_steps"] = p["zone_steps"] + 1 if inside else 0
        if p["zone_steps"] == 10:
            self.events.append(make_event("objective", self.tick, target="self", detail="zone_captured"))

    def los(self, ac: dict[str, Any]) -> bool:
        return not seg_blocked((self.p["x"], self.p["y"]), (ac["x"], ac["y"]))

    # ---------------------------------------------------------------- obs
    def obs(self) -> dict[str, Any]:
        p = self.p
        wid = WEAPON_ORDER[p["w"]]
        done, reason = False, None
        if self.max_steps and self.steps >= self.max_steps:
            done, reason = True, "max_steps"
        elif self.frag_limit and p["kills"] >= self.frag_limit:
            done, reason = True, "frag_limit"
        return {
            "tick": self.tick, "game_time_s": self.tick / TICK_HZ,
            "self": {"pos": [p["x"], p["y"], p["z"]], "yaw_deg": p["yaw"], "pitch_deg": p["pitch"],
                     "vel": [p["vx"], p["vy"], p["vz"]], "hp": p["hp"], "hp_max": 100.0,
                     "armor": p["armor"], "weapon": wid, "ammo_mag": p["ammo"][wid][0],
                     "ammo_reserve": p["ammo"][wid][1], "alive": p["alive"],
                     "crouched": p["crouched"], "fov_deg": FOV_DEG},
            "actors": [{"id": ac["id"], "kind": ac["kind"], "team": ac["team"],
                        "pos": [ac["x"], ac["y"], ac["z"]], "hp": ac["hp"], "alive": ac["alive"],
                        "hostile": ac["hostile"], "los": self.los(ac) if p["alive"] else False}
                       for ac in self.actors],
            "events": list(self.events),
            "episode": {"done": done, "reason": reason},
            "extra": {"map": "dummy_arena", "kills": p["kills"], "deaths": p["deaths"],
                      "eye_height_now": CROUCH_EYE if p["crouched"] else EYE,
                      "zone": list(ZONE), "pickups": [{"id": k["id"], "pos": list(k["pos"]),
                                                       "available": k["avail"]} for k in self.pickups]},
        }


def serve(port: int, idle_timeout: float = 60.0, **game_kw: Any) -> None:
    """Run the game as a lockstep TCP server for one client, then exit."""
    game = DummyGame(**game_kw)
    ch = JsonLineChannel.serve(port, accept_timeout=idle_timeout, io_timeout=idle_timeout)
    try:
        while True:
            try:
                msg = ch.recv()
            except (TimeoutError, ConnectionError, OSError):
                return
            cmd = msg.get("cmd")
            if cmd == "reset":
                ch.send(game.reset(int(msg.get("seed", 0))))
            elif cmd == "step":
                ch.send(game.step(Action.from_dict(msg.get("action", {}))))
            elif cmd == "close":
                return
            else:
                ch.send({"error": f"unknown cmd {cmd!r}"})
    finally:
        ch.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--bots", type=int, default=3)
    ap.add_argument("--max-steps", type=int, default=0)
    ap.add_argument("--idle-timeout", type=float, default=60.0)
    ap.add_argument("--target", action="store_true", help="add the stationary aim target (id 200)")
    a = ap.parse_args(argv)
    serve(a.port, a.idle_timeout, n_bots=a.bots, max_steps=a.max_steps, target=a.target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
