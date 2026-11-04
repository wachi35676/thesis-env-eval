"""UFA in-process hook for Potato Killer (Python 3 working copy of the game).

Run from the working copy's src directory (see apply.sh):
    UFA_HOOK_PORT=<port> SDL_AUDIODRIVER=dummy python ufa_hook.py

The hook imports the game's own packages (engine, pkgame), builds the game's own
Device (pygame OpenGL window on the Xvfb display) and Game state, and then drives
``Game.update(dt)`` itself in LOCKSTEP: one control step = 8 ticks of 1/60 s
(133.3 ms of game time). The game's wall-clock loop (Device.run) is never used, so the
simulation has no wall clock in it. The hook serves newline-delimited JSON on
127.0.0.1:<port>.

Commands (one per line):  reset <seed> | step <move> <turn> <pitch> <fire> <jump> <render> [<dyaw_deg> <dpitch_up_deg>]
                          | draw | close
"""
import json
import math
import os
import random
import socket

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.chdir(os.path.dirname(os.path.abspath(__file__)))

import pygame                      # noqa: E402
from engine import *               # noqa: E402,F401,F403
from engine import Device, vec, clamp  # noqa: E402
import pkgame.options as options   # noqa: E402
import pkgame.score as score       # noqa: E402
import pkgame.sfx as sfx           # noqa: E402
from pkgame.game import Game       # noqa: E402
from pkgame.objects import KnifeProj  # noqa: E402

DT = 1.0 / 60.0
SUBTICKS = 8
SLOW_DEG, FAST_DEG, PITCH_DEG = 9.2, 27.5, 9.2
LOS_SAMPLES = 24


class _Btn:
    def enable(self, flag):
        pass


class _App:
    conbut = _Btn()


class Hook:
    def __init__(self, width, height):
        # Guarded configuration: offline, no tutorial pop-up (it would open a modal state),
        # not full screen.
        options.set("local", True)
        options.set("tutorial", False)
        options.set("fullscreen", False)
        options.set("size", (width, height))
        options.set("profile", "ufa")
        self.dev = Device("PotatoKiller UFA", (width, height), False, "data/icon.tga")
        try:
            sfx.init()
        except Exception:
            sfx.play = lambda snd: None
        self.game = Game()
        self.game.app = _App()
        self.dev.set_state(self.game)
        self.p = self.game.player
        self.map = self.game.map
        self.tick = 0
        self.t_game = 0.0
        self.up = [0.0, 0.0, 0.0]
        self.eid = {}
        self.next_eid = 1
        self.alive_prev = {}
        self.life_prev = 100
        self.player_alive_prev = True

    # ------------------------------------------------------------ helpers
    def _id(self, e):
        k = e.uid
        if k not in self.eid:
            self.eid[k] = self.next_eid
            self.next_eid += 1
        return self.eid[k]

    def _los(self, eye, tgt):
        """Heightfield occlusion: the ray eye -> tgt (torus aware) must stay above the terrain."""
        for i in range(1, LOS_SAMPLES):
            f = i / LOS_SAMPLES
            x = eye[0] + (tgt[0] - eye[0]) * f
            y = eye[1] + (tgt[1] - eye[1]) * f
            z = eye[2] + (tgt[2] - eye[2]) * f
            if y < self.map.get_at(x, z):
                return False
        return True

    def _raw(self, events):
        p = self.p
        ents = []
        eye = (self.up[0], self.up[1] + p.height / 2.0, self.up[2])
        for e in self.game.enemies:
            d = self.map.dvec(p.pos, e.pos)
            ex, ey, ez = self.up[0] + d.x, e.pos.y, self.up[2] + d.z
            los = self._los(eye, (ex, ey + e.height, ez)) if e.alive else False
            ents.append([self._id(e), ex, ey, ez, 1 if e.alive else 0, 1 if los else 0,
                         math.degrees(e.ax)])
        return {"tick": self.tick, "t": round(self.game.time, 6), "t_hook": round(self.t_game, 6),
                "p": [self.up[0], self.up[1], self.up[2]],
                "ax": p.ax, "ay": p.ay, "life": p.life, "alive": 1 if p.alive else 0,
                "score": score.get(), "ents": ents, "ev": events,
                "knives": sum(1 for c in self.game.children if isinstance(c, KnifeProj)),
                "fov": 90 - int(p.alive) * 45, "eye_h": p.height / 2.0,
                "map": self.map.size, "n_enemies": len(self.game.enemies),
                "vel": [p.vel.x, p.vel.y, p.vel.z]}

    # ------------------------------------------------------------ commands
    def reset(self, seed):
        random.seed(int(seed))
        g, p = self.game, self.p
        g.restart()
        # drop leftovers of the previous episode (knives, blood, enemies)
        g.children = [p]
        g.enemies = []
        g.blood = []
        p.setmove(0, 0)
        # Player.reset() leaves the weapon reload timer alone (shipped behaviour, the default), so
        # after an episode a throw can be possible at step 1 but not on a fresh launch.
        # Opt-in diagnostic UFA_RESET_WEAPON_TIMER=1 restores the launch state.
        if os.environ.get("UFA_RESET_WEAPON_TIMER") == "1":
            for wp in p.weapons:
                wp.t, wp.a, wp.hold = 0, 0, False
        self.fire_prev = 0
        self.eid, self.next_eid = {}, 1
        self.tick, self.t_game = 0, 0.0
        # one zero-length tick so the player is snapped onto the terrain
        g.update(0.0)
        self.up = [p.pos.x, p.pos.y, p.pos.z]
        self.life_prev = p.life
        self.player_alive_prev = p.alive
        self.alive_prev = {}
        return self._raw([["round_start", 0, "", -1, 0]])

    def step(self, move, turn, pitch, fire, jump, render, dyaw=0.0, dpitch_up=0.0):
        g, p = self.game, self.p
        events = []
        before = (p.pos.x, p.pos.y, p.pos.z)
        # --- input, through the game's own input handlers where they exist
        if move in (1, 2):
            p.setmove(1 if move == 1 else -1, 0)
        elif move in (3, 4):
            p.setmove(0, -1 if move == 3 else 1)
        else:
            p.setmove(0, 0)
        yaw = {1: SLOW_DEG, 2: -SLOW_DEG, 3: FAST_DEG, 4: -FAST_DEG}.get(turn, 0.0)
        # discrete turn / pitch verbs are spread over the step's ticks like look (ruling R10):
        # left turn increases ax (= canonical yaw); native ay > 0 looks down.
        dpitch = {1: -PITCH_DEG, 2: PITCH_DEG}.get(pitch, 0.0)
        # continuous look (contract 1.1): a RATE, an equal share per engine tick (never one snap).
        # +dyaw = left = native ax grows; +dpitch = up = native ay falls (ay > 0 looks down).
        look_ax = math.radians(dyaw + yaw) / SUBTICKS
        look_ay = (math.radians(dpitch) - math.radians(dpitch_up)) / SUBTICKS
        n_knives = sum(1 for c in g.children if isinstance(c, KnifeProj))
        if jump:
            g.press("space")
        # Shipped input: button down = Knife.start (hold, wind up), button up = Knife.end, which
        # throws if the 0.2 s reload has passed. Press on 0->1, hold while 1, release on 1->0.
        fire = 1 if fire else 0
        if fire and not self.fire_prev:
            g.press("mouse 1")
        elif self.fire_prev and not fire:
            g.release("mouse 1")
            nk = sum(1 for c in g.children if isinstance(c, KnifeProj))
            if nk > n_knives:
                events.append(["weapon_fired", 1, "knife", -1, self.tick + 1])
        self.fire_prev = fire
        for _k in range(SUBTICKS):
            if look_ax or look_ay:
                p.ax += look_ax
                p.ay = clamp(p.ay + look_ay, -math.pi / 2, math.pi / 2)
            g.update(DT)
            self.tick += 1
            self.t_game += DT
            tt = self.tick
            for e in g.enemies:
                was = self.alive_prev.get(e.uid, True)
                if was and not e.alive:
                    eid = self._id(e)
                    events.append(["hit", 1, "knife", eid, tt])
                    events.append(["damage_dealt", 1, "knife", eid, tt])
                    events.append(["kill", 1, "knife", eid, tt])
                self.alive_prev[e.uid] = e.alive
            if p.life < self.life_prev:
                near, nd = -1, 1e9
                for e in g.enemies:
                    if e.alive:
                        d = self.map.dvec(p.pos, e.pos)
                        dd = d.x * d.x + d.z * d.z
                        if dd < nd:
                            near, nd = self._id(e), dd
                events.append(["damage_taken", self.life_prev - p.life, "enemy_contact", near, tt])
            self.life_prev = p.life
            if self.player_alive_prev and not p.alive:
                events.append(["death", 0, "", -1, tt])
            self.player_alive_prev = p.alive
        after = (p.pos.x, p.pos.y, p.pos.z)
        # unwrapped position: the world is a torus, positions are wrapped every tick
        d = self.map.dvec(vec(*before), vec(*after))
        self.up[0] += d.x
        self.up[1] += after[1] - before[1]
        self.up[2] += d.z
        if render:
            self.draw()
        return self._raw(events)

    def draw(self):
        g = self.game
        for _ in range(2):   # twice so both buffers hold the current frame
            g.render(self.dev.draw)
            pygame.display.flip()


def main():
    port = int(os.environ["UFA_HOOK_PORT"])
    width = int(os.environ.get("UFA_W", "640"))
    height = int(os.environ.get("UFA_H", "480"))
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(1)
    hook = Hook(width, height)
    srv.settimeout(120)
    conn, _ = srv.accept()
    conn.settimeout(None)
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    rf = conn.makefile("r")
    while True:
        line = rf.readline()
        if not line:
            break
        w = line.split()
        if not w:
            continue
        try:
            if w[0] == "reset":
                out = hook.reset(int(w[1]))
            elif w[0] == "step":
                a = [int(x) for x in w[1:7]]
                lk = [float(x) for x in w[7:9]]
                out = hook.step(*a, *lk)
            elif w[0] == "draw":
                hook.draw()
                out = {"ok": 1}
            elif w[0] == "close":
                conn.sendall(b'{"ok":1}\n')
                break
            else:
                out = {"error": "unknown command " + w[0]}
        except Exception as ex:  # report, keep serving
            import traceback
            traceback.print_exc()
            out = {"error": repr(ex)}
        conn.sendall((json.dumps(out) + "\n").encode())
    pygame.quit()


if __name__ == "__main__":
    main()
