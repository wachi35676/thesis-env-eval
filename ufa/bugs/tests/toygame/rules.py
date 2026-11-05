"""Toy arena rules: the "shipped game code" the bug framework tests patch.

Tests copy this file into a temporary hook-only tree and let ``ufa.bugs.patchctl``
insert marked blocks into a patched copy. Nothing here knows about bugs.
"""
import math
import random

DT = 1.0 / 30.0
TICKS_PER_STEP = 4
WEAPONS = {"rifle": {"damage": 10, "refire_s": 0.2, "mag_size": 5, "reload_s": 0.4}}
BOT_HP = 30
BOT_RESPAWN_S = 2.0
AGENT_HP = 100
AGENT_SPEED = 3.0
BOT_SHOT_S = 1.0
BOT_SHOT_DMG = 5
BOT_RANGE = 20.0
HIT_DEG = 6.0
KILLS_PER_WAVE = 2


class Game:
    def __init__(self, seed, console=()):
        self.rng = random.Random(seed)
        self.time = 0.0
        self.tick = 0
        self.items = [
            {"id": "h1", "kind": "health", "pos": [6.0, 0.0, 0.0], "available": True, "respawn_s": 3.0,
             "respawn_at": None},
            {"id": "a1", "kind": "armor", "pos": [-6.0, 0.0, 0.0], "available": True, "respawn_s": 4.0,
             "respawn_at": None},
        ]
        for line in console:
            self.console(line)
        self.bots = [
            {"id": 1, "pos": [15.0, 4.0 + self.rng.uniform(-1, 1), 0.0], "hp": BOT_HP, "alive": True,
             "respawn_at": None, "shot_at": 0.5},
            {"id": 2, "pos": [15.0, -4.0 + self.rng.uniform(-1, 1), 0.0], "hp": BOT_HP, "alive": True,
             "respawn_at": None, "shot_at": 0.9},
        ]
        self.score = 0
        self.kills = 0
        self.wave = 1
        self.wave_kills = 0
        self.spawn_agent()
        self.events = []

    def console(self, line):
        parts = line.split()
        if parts[0] == "item_respawn":
            for it in self.items:
                if it["id"] == parts[1]:
                    it["respawn_s"] = float(parts[2])
        elif parts[0] == "addscore":
            self.score += int(parts[1])

    def spawn_agent(self):
        self.agent = {"pos": [0.0, 0.0, 0.0], "yaw": 0.0, "hp": AGENT_HP, "armor": 0, "weapon": "rifle",
                      "mag": 5, "reserve": 15, "cooldown": 0.0, "reload_left": 0.0, "alive": True,
                      "dead_until": None}

    def emit(self, type, source=None, target=None, amount=None, detail=None):
        self.events.append({"type": type, "tick": self.tick, "source": source, "target": target,
                            "amount": amount, "detail": detail})

    # ------------------------------------------------------------------ input
    def step(self, act):
        self.events = []
        a = self.agent
        a["yaw"] = (a["yaw"] + act.get("dyaw", 0.0) + 180.0) % 360.0 - 180.0
        if act.get("reload") and a["alive"]:
            self.start_reload()
        for _ in range(TICKS_PER_STEP):
            self.physics(act)
        return self.events

    def start_reload(self):
        a = self.agent
        size = WEAPONS[a["weapon"]]["mag_size"]
        if a["reload_left"] <= 0 and a["mag"] < size and a["reserve"] > 0:
            a["reload_left"] = WEAPONS[a["weapon"]]["reload_s"]

    def physics(self, act):
        self.time += DT
        self.tick += 1
        a = self.agent
        if not a["alive"]:
            if self.time >= a["dead_until"]:
                self.spawn_agent()
                self.emit("respawn", target="self")
            return
        mv = act.get("move", 0)
        if mv:
            y = math.radians(a["yaw"])
            dx, dy = {1: (math.cos(y), math.sin(y)), 2: (-math.cos(y), -math.sin(y)),
                      3: (-math.sin(y), math.cos(y)), 4: (math.sin(y), -math.cos(y))}[mv]
            a["pos"][0] += dx * AGENT_SPEED * DT
            a["pos"][1] += dy * AGENT_SPEED * DT
        a["cooldown"] = max(0.0, a["cooldown"] - DT)
        if a["reload_left"] > 0:
            a["reload_left"] -= DT
            if a["reload_left"] <= 0:
                size = WEAPONS[a["weapon"]]["mag_size"]
                take = min(size - a["mag"], a["reserve"])
                a["mag"] += take
                a["reserve"] -= take
        if act.get("fire") and a["cooldown"] <= 0 and a["mag"] > 0 and a["reload_left"] <= 0:
            self.fire()
        self.items_tick()
        self.bots_tick()

    def fire(self):
        a = self.agent
        w = WEAPONS[a["weapon"]]
        a["mag"] -= 1
        a["cooldown"] = w["refire_s"]
        self.emit("weapon_fired", source="self", amount=1, detail={"weapon": a["weapon"]})
        best, off = None, HIT_DEG
        for b in self.bots:
            if not b["alive"]:
                continue
            ang = math.degrees(math.atan2(b["pos"][1] - a["pos"][1], b["pos"][0] - a["pos"][0]))
            d = abs((ang - a["yaw"] + 180.0) % 360.0 - 180.0)
            if d < off:
                best, off = b, d
        if best is not None:
            self.apply_hit(best, a["weapon"])

    def apply_hit(self, bot, weapon):
        dmg = WEAPONS[weapon]["damage"]
        dealt = min(dmg, bot["hp"])
        bot["hp"] -= dealt
        self.emit("hit", source="self", target=bot["id"], amount=1)
        self.emit("damage_dealt", source="self", target=bot["id"], amount=float(dmg))
        if bot["hp"] <= 0:
            bot["alive"] = False
            bot["respawn_at"] = self.time + BOT_RESPAWN_S
            self.award_kill(bot)

    def award_kill(self, bot):
        self.kills += 1
        self.score += 1
        self.emit("kill", source="self", target=bot["id"])
        self.wave_kills += 1
        if self.wave_kills >= KILLS_PER_WAVE:
            self.wave_kills = 0
            self.emit("objective", source="self", detail={"kind": "wave_cleared"})
            self.wave += 1

    def items_tick(self):
        a = self.agent
        for it in self.items:
            if not it["available"]:
                if self.time >= it["respawn_at"]:
                    it["available"] = True
                continue
            if math.hypot(it["pos"][0] - a["pos"][0], it["pos"][1] - a["pos"][1]) <= 1.0:
                it["available"] = False
                it["respawn_at"] = self.time + it["respawn_s"]
                if it["kind"] == "health":
                    a["hp"] = min(AGENT_HP, a["hp"] + 25)
                else:
                    a["armor"] = a["armor"] + 20
                self.emit("pickup", source="self", target=it["id"], detail={"kind": it["kind"]})

    def bots_tick(self):
        a = self.agent
        for b in self.bots:
            if not b["alive"]:
                if self.time >= b["respawn_at"]:
                    b["alive"], b["hp"] = True, BOT_HP
                continue
            if self.time < b["shot_at"]:
                continue
            b["shot_at"] = self.time + BOT_SHOT_S
            if a["alive"] and math.hypot(b["pos"][0] - a["pos"][0], b["pos"][1] - a["pos"][1]) <= BOT_RANGE:
                self.hurt_agent(BOT_SHOT_DMG, b["id"])

    def hurt_agent(self, amount, src):
        a = self.agent
        if a["armor"] > 0:
            absorbed = min(a["armor"], amount // 2)
            a["armor"] -= absorbed
            a["hp"] -= amount - absorbed
        else:
            a["hp"] -= amount
        self.emit("damage_taken", source=src, target="self", amount=float(amount))
        if a["hp"] <= 0:
            a["alive"] = False
            a["dead_until"] = self.time + 1.0
            self.emit("death", source=src, target="self")
