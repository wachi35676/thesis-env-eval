"""In-process UFA driver for Vitrix (Vitrix Engine, an Ursina fork). Runs INSIDE the game's Python.

Usage (started by the adapter):  python ufa_driver.py --port P [--seed S] [--size 1280x720]
                                 [--zombies N] [--respawn-steps K]

It executes the game's own ``singleplayer.py`` from memory (nothing on disk is edited) with these
substitutions: no fullscreen, no ``app.run()``. The window is an offscreen Panda3D buffer. The driver
then steps the game itself with ``app.taskMgr.step()`` under a fixed clock (1/60 s per tick, 8 ticks per
control step = 133.3 ms), so there is no wall clock in the loop.

Hook points (in memory, none change game rules):
  * ``mouse.update`` is a no-op (an offscreen window has no pointer; the game never picks with the
    mouse in play, bullets use the body yaw and the camera pivot pitch);
  * ``Zombie.health`` and ``Player.health`` become logging properties (events derive from them);
  * ``Player.reload`` and the reload warning timer, which the game runs on a real-time
    ``threading.Thread`` plus ``time.sleep``, are re-driven by the game tick (3 s and 1 s of GAME time);
  * a stub for ``turtle``/``tkinter`` imports that the game makes for nothing it uses.

Zombies: singleplayer.py has no automatic spawner. Its own control ("L" releases a zombie at the map
centre) is pressed by the driver: ``--zombies`` of them at reset, and a replacement whenever fewer than
that many are alive after ``--respawn-steps`` control steps. That pacing is driver side, not game rules.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import socket
import sys
import traceback
import types

HERE = os.path.dirname(os.path.abspath(__file__))          # .../game/vitrix
ROOT = os.path.dirname(HERE)                               # .../game (holds vitrix_engine)
os.chdir(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, required=True)
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--size", default="1280x720")
ap.add_argument("--zombies", type=int, default=2)
ap.add_argument("--respawn-steps", type=int, default=40)
ap.add_argument("--render", action="store_true", help="keep Panda's render loop (slow)")
args = ap.parse_args()
if os.environ.get("UFA_FAULT"):
    import faulthandler
    faulthandler.dump_traceback_later(int(os.environ["UFA_FAULT"]), repeat=True)
W, H = (int(v) for v in args.size.lower().split("x"))

from panda3d.core import loadPrcFileData  # noqa: E402

loadPrcFileData("", "audio-library-name null")
loadPrcFileData("", "window-type offscreen")
loadPrcFileData("", f"win-size {W} {H}")
loadPrcFileData("", "sync-video 0")
loadPrcFileData("", "notify-level warning")

random.seed(args.seed)

# the game imports ``turtle.position`` and ``tkinter`` for nothing it uses
for _name in ("turtle", "tkinter"):
    try:
        __import__(_name)
    except Exception:
        _m = types.ModuleType(_name)
        _m.position = lambda *a, **k: None
        sys.modules[_name] = _m

# an offscreen buffer has no button throwers (the engine indexes ``base.buttonThrowers[0]``)
from direct.showbase.ShowBase import ShowBase as _ShowBase  # noqa: E402


class _NullNode:
    def __getattr__(self, name):
        return lambda *a, **k: None


class _NullThrower:
    def node(self):
        return _NullNode()


_orig_sb_init = _ShowBase.__init__


def _sb_init(self, *a, **k):
    _orig_sb_init(self, *a, **k)
    if not getattr(self, "buttonThrowers", None):
        self.buttonThrowers = [_NullThrower()]


_ShowBase.__init__ = _sb_init

import vitrix_engine as _ve  # noqa: E402
from vitrix_engine.mouse import Mouse as _Mouse  # noqa: E402
_Mouse.locked = property(lambda self: self.__dict__.get("_ufa_locked", False),
                         lambda self, v: self.__dict__.__setitem__("_ufa_locked", bool(v)))

# ---------------------------------------------------------------- run the game's own singleplayer.py
src = open(os.path.join(HERE, "singleplayer.py"), encoding="utf-8").read()
subs = [
    ("\nwindow.fullscreen = True\n", "\n"),
    ("app.run(info=False)", "pass"),
]
for a, b in subs:
    if a not in src:
        raise SystemExit(f"singleplayer.py substitution target missing: {a!r}")
    src = src.replace(a, b)
sys.argv = [os.path.join(HERE, "singleplayer.py")]
ns: dict = {"__name__": "ufa_game_main", "__file__": os.path.join(HERE, "singleplayer.py")}
exec(compile(src, "singleplayer.py", "exec"), ns)

import __main__  # noqa: E402
__main__.input = ns["input"]   # Ursina.input forwards keys to __main__.input; the game's one is "L"

from vitrix_engine import application, camera, held_keys, mouse, scene, time as utime, window, Vec3, destroy  # noqa: E402,F401
from vitrix_engine import raycast  # noqa: E402
from panda3d.core import ClockObject  # noqa: E402

app, player, game_map = ns["app"], ns["player"], ns["map"]
import lib.entities.enemy as enemy_mod  # noqa: E402
import lib.entities.player as player_mod  # noqa: E402
import lib.entities.bullet as bullet_mod  # noqa: E402
import lib.entities.crate as crate_mod  # noqa: E402
import lib.items.aid_kit as aid_mod  # noqa: E402
import lib.items.ammo as ammo_mod  # noqa: E402
import lib.weapons.pistol as pistol_mod  # noqa: E402

# the engine takes the desktop's aspect ratio (window.aspect_ratio) for a buffer of another shape
HFOV = float(camera.fov)
window.aspect_ratio = W / H
app.camLens.set_aspect_ratio(W / H)
app.camLens.set_fov(HFOV)
try:
    window.update_aspect_ratio()
except Exception:
    pass
app.camLens.set_aspect_ratio(W / H)
app.camLens.set_fov(HFOV)

# ---------------------------------------------------------------- fixed clock, no render loop
gc = ClockObject.getGlobalClock()
gc.setMode(ClockObject.MNonRealTime)
gc.setDt(1.0 / 60.0)
TICKS_PER_STEP = 8
DT = 1.0 / 60.0
if not args.render:
    try:
        app.taskMgr.remove("igLoop")
    except Exception:
        pass


def render_now(n: int = 2) -> None:
    for _ in range(n):
        app.graphicsEngine.renderFrame()


# ---------------------------------------------------------------- event log
STATE = {"t0": 0.0, "tick": 0, "events": [], "shots": 0, "zid": 0, "silent": False, "kills": 0, "since_spawn": 0}
ZOMBIES: list = []          # live and recently dead Zombie entities, in spawn order
SCHEDULE: list = []         # (tick_due, callable): the game's real-time sleeps, run on game time
MELEE = ("hammer", "sword", "battleaxe")


def ev(type_, source=None, target=None, amount=None, detail=None):
    STATE["events"].append({"type": type_, "tick": STATE["tick"], "source": source, "target": target,
                            "amount": amount, "detail": detail})


def _held():
    p = player
    if p.gun.enabled:
        return "pistol"
    if p.hammer.enabled:
        return "hammer"
    if p.sword.enabled:
        return "sword"
    if p.axe.enabled:
        return "battleaxe"
    return None


def _zid(z):
    return z.__dict__.get("_ufa_id", "z?")


def _make_zombie_health():
    def g(self):
        return self.__dict__.get("_ufa_health", 45)

    def s(self, v):
        old = self.__dict__.get("_ufa_health", None)
        self.__dict__["_ufa_health"] = v
        if old is not None and v < old and not STATE["silent"]:
            tid = _zid(self)
            det = {"weapon": _held(), "team_hit": False, "friendly_fire": False}
            ev("hit", "self", tid, old - v, det)
            ev("damage_dealt", "self", tid, old - v, det)
            if v <= 0 < old:
                STATE["kills"] += 1
                ev("kill", "self", tid, None, det)
    return property(g, s)


def _make_player_health():
    def g(self):
        return self.__dict__.get("_ufa_health", 150)

    def s(self, v):
        old = self.__dict__.get("_ufa_health", None)
        self.__dict__["_ufa_health"] = v
        if old is not None and v < old and not STATE["silent"]:
            f = sys._getframe(1).f_code.co_filename.replace("\\", "/")
            selfdmg = f.endswith("player.py")      # Player.land: fall damage; Zombie.update is enemy.py
            src = "world" if selfdmg else "enemy_ai"
            ev("damage_taken", src, "self", old - v,
               {"self_damage": selfdmg, "team_hit": False, "friendly_fire": False,
                "cause": "fall" if selfdmg else "zombie_melee"})
            if v <= 0 < old:
                ev("death", src, "self", None, {"self_damage": selfdmg})
    return property(g, s)


enemy_mod.Zombie.health = _make_zombie_health()
player_mod.Player.health = _make_player_health()
for z in ns["enemies"]:
    z.__dict__["_ufa_health"] = z.__dict__.pop("health", 45)
player.__dict__["_ufa_health"] = player.__dict__.pop("health", 150)

# shots: count at the point the game itself creates a Bullet for the player
_orig_bullet_init = bullet_mod.Bullet.__init__


def _bullet_init(self, *a, **k):
    if not STATE["silent"]:
        STATE["shots"] += 1
        ev("weapon_fired", "self", None, None, {"weapon": "pistol"})
    _orig_bullet_init(self, *a, **k)


bullet_mod.Bullet.__init__ = _bullet_init
player_mod.Bullet = bullet_mod.Bullet


# ---------------------------------------------------------------- the game's real-time sleeps -> game ticks
def _reload(self):
    """Same logic as Player.reload, but the 3 s ``time.sleep`` is 180 game ticks."""
    self.speed = 3
    if self.rounds_left <= 0:
        self.speed = 7
        self.rounds_counter.text = "Rounds Left: 0"
        return
    player_mod.Audio("reload.wav")

    def done():
        self.shots_left = 5
        self.speed = 7
        self.rounds_left -= 1
        self.rounds_counter.text = "Rounds Left: " + str(self.rounds_left)
    SCHEDULE.append((STATE["tick"] + 180, done))


def _hide_reload_warning(self):
    SCHEDULE.append((STATE["tick"] + 60, lambda: self.reload_warning_text.disable()))


class _Thread:
    """Replaces ``threading.Thread`` inside player.py. The only two targets are reload and the warning hider."""
    def __init__(self, target=None, args=(), kwargs=None, **_):
        self._t, self._a, self._k = target, args, kwargs or {}

    def start(self):
        self._t(*self._a, **self._k)


_orig_heal = player_mod.Player.restore_health
_orig_rounds = player_mod.Player.restore_rounds


def _heal(self, amount):
    if not STATE["silent"]:
        ev("pickup", "self", None, amount, {"item": "aid_kit"})
    return _orig_heal(self, amount)


def _rounds(self, amount):
    if not STATE["silent"]:
        ev("pickup", "self", None, amount, {"item": "ammo"})
    return _orig_rounds(self, amount)


player_mod.Player.restore_health = _heal
player_mod.Player.restore_rounds = _rounds
player_mod.Player.reload = _reload
player_mod.Player.hide_reload_warning = _hide_reload_warning
player_mod.threading = types.SimpleNamespace(Thread=_Thread)

# ---------------------------------------------------------------- mouse: no pointer offscreen
class _StubWatcher:
    def has_mouse(self): return False
    def get_mouse_x(self): return 0.0
    def get_mouse_y(self): return 0.0
    getMouseX = get_mouse_x
    getMouseY = get_mouse_y
    hasMouse = has_mouse


mouse._mouse_watcher = _StubWatcher()
mouse.update = lambda: None
mouse.locked = True

# ---------------------------------------------------------------- helpers
def _wrap180(a):
    a = (a + 180.0) % 360.0
    return a - 180.0 if a != 0 else 180.0


def vfov_deg():
    # the real lens of the offscreen buffer (the engine's window.aspect_ratio holds the desktop ratio)
    return float(app.camLens.get_vfov())


def to_canon(v):
    """ursina (x right, y up, z forward, left handed) -> canonical (x, y, z up): (ux, uz, uy)."""
    return [float(v[0]), float(v[2]), float(v[1])]


def _alive_z(z):
    return z.__dict__.get("_ufa_alive", False)


def _blockers_for(target):
    """Entities that must not block the sight line: the body, other zombies, bullets, held items."""
    ign = [player]
    ign += [z for z in ZOMBIES if z is not target and not z.is_empty()]
    ign += [e for e in scene.entities if isinstance(e, bullet_mod.Bullet)]
    return tuple(ign)


def _los(eye, target):
    try:
        centre = target.world_position + Vec3(0, 1.0, 0)
        d = centre - eye
        dist = d.length()
        if dist < 1e-6:
            return True
        hit = raycast(eye, d.normalized(), distance=dist, traverse_target=scene, ignore=_blockers_for(target))
        if not hit.hit:
            return True
        return hit.entity is target
    except Exception:
        return None


_prev_pos = [None]


def _held_item_count():
    a = [i for i in scene.entities if isinstance(i, aid_mod.AidKit)]
    b = [i for i in scene.entities if isinstance(i, ammo_mod.Ammo)]
    return len(a), len(b)


def _state(include_events=True):
    eye = camera.world_position
    pw = player.world_position
    vel = [0.0, 0.0, 0.0]
    if _prev_pos[0] is not None:
        vel = [(pw[0] - _prev_pos[0][0]) / (TICKS_PER_STEP * DT), (pw[2] - _prev_pos[0][2]) / (TICKS_PER_STEP * DT),
               (pw[1] - _prev_pos[0][1]) / (TICKS_PER_STEP * DT)]
    _prev_pos[0] = (pw[0], pw[1], pw[2])
    actors = []
    for z in ZOMBIES:
        alive = _alive_z(z) and z.health > 0
        try:
            gone = z.is_empty()
        except Exception:
            gone = True
        if gone:      # the game destroys a zombie the tick its health reaches 0: report the last position
            ep = z.__dict__.get("_ufa_lastpos", Vec3(0, 0, 0))
            alive = False
        else:
            ep = z.world_position
            z.__dict__["_ufa_lastpos"] = ep
        actors.append({"id": _zid(z), "kind": "enemy_ai", "team": "enemy", "pos": to_canon(ep),
                       "hp": float(max(z.health, 0)), "hp_max": 45.0, "alive": bool(alive),
                       "hostile": True, "los": _los(eye, z) if alive else None})
    hp = float(player.health)
    nkits, nammo = _held_item_count()
    st = {
        "tick": STATE["tick"],
        "game_time_s": float(gc.getFrameTime() - STATE["t0"]),
        "self": {"pos": to_canon(pw), "yaw_deg": _wrap180(90.0 - player.rotation_y),
                 "pitch_deg": -float(player.camera_pivot.rotation_x),
                 "vel": vel, "hp": hp, "hp_max": 150.0, "armor": None,
                 "weapon": _held(), "ammo_mag": int(player.shots_left),
                 "ammo_reserve": int(player.rounds_left * 5),
                 "alive": bool(hp > 0), "crouched": False, "fov_deg": vfov_deg()},
        "actors": actors,
        "events": list(STATE["events"]) if include_events else [],
        "episode": {"done": bool(hp <= 0), "reason": "death" if hp <= 0 else None},
        "extra": {"eye_height_now": float(eye[1] - pw[1]), "eye_pos": to_canon(eye),
                  "target_height": 1.0, "fire_needs_release": True, "kills": STATE["kills"], "shots_total": STATE["shots"],
                  "grounded": bool(player.grounded), "aspect": float(app.camLens.get_aspect_ratio()),
                  "hfov_deg": float(app.camLens.get_hfov()), "speed": float(player.speed),
                  "rounds_left": int(player.rounds_left), "aid_kits": nkits, "ammo_packs": nammo,
                  "alive_zombies": sum(1 for z in ZOMBIES if _alive_z(z) and z.health > 0)},
    }
    return st


KEYS = {"w": 0, "a": 0, "s": 0, "d": 0}
MOUSE_DOWN = [False]


def _key(k, down):
    if bool(KEYS.get(k, 0)) != down:
        KEYS[k] = 1 if down else 0
        app.input(k if down else k + " up")


def _spawn_zombie():
    """The game's own control: pressing L releases a Zombie at the map centre."""
    before = len(ns["enemies"])
    ns["input"]("l")
    z = ns["enemies"][-1] if len(ns["enemies"]) > before else None
    if z is None:
        return
    STATE["zid"] += 1
    z.__dict__["_ufa_id"] = "z%d" % STATE["zid"]
    z.__dict__["_ufa_alive"] = True
    ZOMBIES.append(z)


def _tick():
    app.taskMgr.step()
    gc.tick()      # the igLoop task (removed) is what advances Panda's global clock; do its tick here
    STATE["tick"] += 1
    for z in ZOMBIES:
        if _alive_z(z) and z.health <= 0:
            z.__dict__["_ufa_alive"] = False
    due = [s for s in SCHEDULE if s[0] <= STATE["tick"]]
    if due:
        SCHEDULE[:] = [s for s in SCHEDULE if s[0] > STATE["tick"]]
        for _, fn in due:
            fn()


def _clear_world():
    for sq in list(application.sequences):
        sq.kill()
    for z in ZOMBIES:
        try:
            z.growl.stop()
        except Exception:
            pass
        try:
            if not z.is_empty():
                destroy(z)
        except Exception:
            pass
    ZOMBIES.clear()
    ns["enemies"].clear()
    for e in list(scene.entities):
        if isinstance(e, (bullet_mod.Bullet, aid_mod.AidKit, ammo_mod.Ammo, crate_mod.Crate)):
            destroy(e)
    SCHEDULE.clear()


def do_reset(seed):
    random.seed(seed)
    STATE["silent"] = True
    for k in KEYS:
        _key(k, False)
    if MOUSE_DOWN[0]:
        app.input("mouse1 up")
        MOUSE_DOWN[0] = False
    _clear_world()
    # a uniform path: the game's own death then respawn (new gun, new health bar, 150 hp, 5 rounds)
    if not player.death_message_shown:
        player.death()
    player.respawn()
    player.gun.enable()
    for it in (player.hammer, player.sword, player.axe):
        it.disable()
    player.crosshair.set_ranged()
    player.holding = "gun"
    player.shots_left = 5
    player.rounds_left = 5
    player.rounds_counter.text = "Rounds Left: 5"
    player.speed = 7
    player.reload_warning_text.disable()
    player.world_position = Vec3(0, 1, 0)
    player.rotation = Vec3(0, 0, 0)
    player.camera_pivot.rotation_x = 0
    player.air_time = 0
    player.grounded = False
    player.jumping = False
    if hasattr(player, "y_animator"):
        try:
            player.y_animator.pause()
        except Exception:
            pass
    game_map.crate_one = crate_mod.Crate(position=Vec3(10, 1, -5))
    ns["aid_kit"] = aid_mod.AidKit(Vec3(10, 1.4, 3))
    ns["ammo"] = ammo_mod.Ammo(Vec3(15, 1, 3))
    application.time_scale = 1
    # settle: the body lands on the floor (silent, not counted)
    for _ in range(240):
        if player.grounded:
            break
        app.taskMgr.step()
    for sq in list(application.sequences):
        sq.kill()
    STATE["zid"] = 0
    for _ in range(max(0, args.zombies)):
        _spawn_zombie()
    STATE["tick"] = 0
    STATE["t0"] = float(gc.getFrameTime())
    STATE["shots"] = 0
    STATE["kills"] = 0
    STATE["since_spawn"] = 0
    STATE["events"] = []
    _prev_pos[0] = None
    STATE["silent"] = False
    ev("round_start", None, None, None, {"seed": seed})
    return _state()


def do_step(a):
    STATE["events"] = []
    move = int(a.get("move", 0))
    turn = int(a.get("turn", 0))
    pitch = int(a.get("pitch", 0))
    fire = int(a.get("fire", 0))
    want = {"w": move == 1, "s": move == 2, "a": move == 3, "d": move == 4}
    for k, v in want.items():
        _key(k, v)
    if player.health > 0:
        if int(a.get("jump", 0)):
            app.input("space")
            app.input("space up")
        if int(a.get("reload", 0)):
            app.input("r")
            app.input("r up")
        if int(a.get("use", 0)):
            app.input("mouse3")
            app.input("mouse3 up")
        if int(a.get("next_weapon", 0)):
            app.input("f")
            app.input("f up")
        # the game fires on the press edge only (semi-automatic, 0.25 s cooldown): press on 0 -> 1, hold
        # while fire stays 1, release on 1 -> 0, as the shipped input does (caps fire_release declared)
        if fire and not MOUSE_DOWN[0]:
            app.input("mouse1")
            MOUSE_DOWN[0] = True
        elif not fire and MOUSE_DOWN[0]:
            app.input("mouse1 up")
            MOUSE_DOWN[0] = False
    if not player.health > 0 and MOUSE_DOWN[0]:
        app.input("mouse1 up")
        MOUSE_DOWN[0] = False
    dyaw = {0: 0.0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5}[turn]  # + = left (counter-clockwise)
    dpit = {0: 0.0, 1: 9.2, 2: -9.2}[pitch]                    # + = up
    lk = a.get("look")
    if lk:      # continuous look: turn and pitch are 0; applied as a rate over the step's ticks
        dyaw, dpit = float(lk[0]), float(lk[1])
    for _ in range(TICKS_PER_STEP):
        if dyaw and player.health > 0:
            player.rotation_y -= dyaw / TICKS_PER_STEP
        if dpit and player.health > 0:
            cp = player.camera_pivot
            cp.rotation_x = min(max(-90, cp.rotation_x - dpit / TICKS_PER_STEP), 90)
        _tick()
    # driver-side pacing: keep ``--zombies`` alive (the game has no spawner of its own in singleplayer)
    if player.health > 0 and args.zombies > 0:
        alive = sum(1 for z in ZOMBIES if _alive_z(z) and z.health > 0)
        if alive < args.zombies:
            STATE["since_spawn"] += 1
            if STATE["since_spawn"] >= args.respawn_steps:
                STATE["since_spawn"] = 0
                _spawn_zombie()
        else:
            STATE["since_spawn"] = 0
    return _state()


def serve():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", args.port))
    srv.listen(1)
    print("LISTENING", args.port, flush=True)
    conn, _ = srv.accept()
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    f = conn.makefile("rwb")
    while True:
        line = f.readline()
        if not line:
            break
        try:
            msg = json.loads(line)
            c = msg.get("cmd")
            if c == "reset":
                out = do_reset(int(msg.get("seed", 0)))
            elif c == "step":
                out = do_step(msg.get("action", {}))
            elif c == "screenshot":
                render_now(3)
                from panda3d.core import Filename
                ok = app.win.saveScreenshot(Filename.fromOsSpecific(msg["path"]))
                out = {"ok": bool(ok) and os.path.exists(msg["path"])}
            elif c == "close":
                f.write(b'{"ok":true}\n')
                f.flush()
                break
            elif c == "ping":
                out = {"ok": True}
            else:
                out = {"error": "unknown cmd %r" % (c,)}
        except Exception as exc:  # report, keep serving
            out = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
        f.write((json.dumps(out) + "\n").encode())
        f.flush()
    try:
        conn.close()
        srv.close()
    except Exception:
        pass


if __name__ == "__main__":
    serve()
    os._exit(0)
