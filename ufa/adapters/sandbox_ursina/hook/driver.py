"""In-process UFA driver for Sandbox (Ursina). Runs INSIDE the game's Python (the game venv).

Usage (started by the adapter):  python ufa_driver.py --port P [--seed S] [--size 1280x720]

It executes the game's own main.py from memory (nothing on disk is edited) with these
substitutions: offscreen window, no fullscreen, assets loaded synchronously, no ``app.run()``.
It then steps the game itself with ``app.step()`` under a fixed clock (1/60 s per tick, 8 ticks per
control step = 133.3 ms), so there is no wall clock in the loop and the speed is not real time.

Hook points (all in memory, none change game rules):
  * the mouse picking (``mouse.update``) is replaced by a ray along the camera forward, because an
    offscreen window has no pointer. The game's own Bullet code then reads ``mouse.hovered_entity``
    and ``mouse.world_point`` exactly as with a locked mouse at screen centre;
  * ``Enemy.health`` and ``Player.health`` become logging properties (events derive from them);
  * ``Gun.shoot`` and ``Rocket.fire`` are wrapped to count shots.

Protocol: newline-delimited JSON over TCP, the driver listens. Commands:
  {"cmd":"reset","seed":n}  {"cmd":"step","action":{...}}  {"cmd":"screenshot","path":p}  {"cmd":"close"}
Replies are the raw state dict (see ``_state``) or {"error": "..."}.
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

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, required=True)
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--size", default="1280x720")
ap.add_argument("--render", action="store_true", help="keep Panda's render loop (slow); default renders only for screenshots")
args = ap.parse_args()
if os.environ.get('UFA_FAULT'):
    import faulthandler
    faulthandler.dump_traceback_later(int(os.environ['UFA_FAULT']), repeat=True)
W, H = (int(v) for v in args.size.lower().split("x"))

from panda3d.core import loadPrcFileData  # noqa: E402

loadPrcFileData("", "audio-library-name null")
loadPrcFileData("", "window-type offscreen")
loadPrcFileData("", f"win-size {W} {H}")
loadPrcFileData("", "sync-video 0")
loadPrcFileData("", "notify-level warning")

random.seed(args.seed)

# an offscreen window is a GraphicsBuffer with no requestProperties: make Mouse.locked a plain flag
import ursina as _u  # noqa: E402
from ursina.mouse import Mouse as _Mouse  # noqa: E402
_Mouse.locked = property(lambda self: self.__dict__.get("_ufa_locked", False),
                         lambda self, v: self.__dict__.__setitem__("_ufa_locked", bool(v)))

# ---------------------------------------------------------------- run the game's own main.py
src = open(os.path.join(HERE, "main.py"), encoding="utf-8").read()
subs = [
    ("app = Ursina()", f"app = Ursina(window_type='offscreen', size=({W}, {H}), borderless=False)"),
    ("window.fullscreen = True\n", "\n"),
    ("thread.start_new_thread(function = load_assets, args = \"\")", "load_assets()"),
    ("app.run()", "pass"),
]
for a, b in subs:
    if a not in src:
        raise SystemExit(f"main.py substitution target missing: {a!r}")
    src = src.replace(a, b)
ns: dict = {"__name__": "ufa_game_main", "__file__": os.path.join(HERE, "main.py")}
sys.argv = [os.path.join(HERE, "main.py")]  # Player reads highscore path from sys.argv[0]
exec(compile(src, "main.py", "exec"), ns)

from ursina import application, camera, held_keys, mouse, scene, time as utime, window, Vec3, destroy  # noqa: E402
from ursina.raycast import raycast  # noqa: E402
from panda3d.core import ClockObject  # noqa: E402

app, player, mainmenu = ns["app"], ns["player"], ns["mainmenu"]
import enemy as enemy_mod  # noqa: E402
import guns as guns_mod  # noqa: E402
import player as player_mod  # noqa: E402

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
STATE = {"tick": 0, "events": [], "shots": 0, "t0": 0.0}


def ev(type_, source=None, target=None, amount=None, detail=None):
    STATE["events"].append({"type": type_, "tick": STATE["tick"], "source": source, "target": target,
                            "amount": amount, "detail": detail})


def _enemy_id(e):
    try:
        return "e%d" % player.enemies.index(e)
    except ValueError:
        return "e?"


def _make_enemy_health():
    def g(self):
        return self.__dict__.get("_ufa_health", 0)

    def s(self, v):
        old = self.__dict__.get("_ufa_health", None)
        self.__dict__["_ufa_health"] = v
        if old is not None and v < old and not STATE.get("silent"):
            tid = _enemy_id(self)
            ev("hit", "self", tid, old - v, {"weapon": _active_weapon()})
            ev("damage_dealt", "self", tid, old - v, {"weapon": _active_weapon()})
            if v <= 0:
                ev("kill", "self", tid, None, {"weapon": _active_weapon(), "team_hit": False, "friendly_fire": False})
    return property(g, s)


def _make_player_health():
    def g(self):
        return self.__dict__.get("_ufa_health", 10)

    def s(self, v):
        old = self.__dict__.get("_ufa_health", None)
        self.__dict__["_ufa_health"] = v
        if old is not None and v < old and not STATE.get("silent"):
            # who caused it: Bullet.update (guns.py) is an enemy bullet, player.py/maps.py is the
            # fall-off-the-map penalty (self damage)
            f = sys._getframe(1).f_code.co_filename.replace("\\", "/")
            selfdmg = f.endswith("player.py") or f.endswith("maps.py")
            ev("damage_taken", "world" if selfdmg else "enemy_ai", "self", old - v,
               {"self_damage": selfdmg, "team_hit": False, "friendly_fire": False,
                "cause": "fall" if selfdmg else "enemy_bullet"})
            if v <= 0 and old > 0:
                ev("death", "world" if selfdmg else "enemy_ai", "self", None, {"self_damage": selfdmg})
    return property(g, s)


def _active_weapon():
    for g in player.guns:
        if g.enabled:
            return g.gun_type
    return None


enemy_mod.Enemy.health = _make_enemy_health()
player_mod.Player.health = _make_player_health()
# the objects already exist: seed the property store from their instance values
for e in player.enemies:
    e.__dict__["_ufa_health"] = e.__dict__.pop("health", 2)
player.__dict__["_ufa_health"] = player.__dict__.pop("health", 10)

_orig_shoot = guns_mod.Gun.shoot
_orig_rocket = guns_mod.Rocket.fire


def _shoot(self):
    if self.equipped and self.gun_type in ("pistol", "shotgun", "rifle", "minigun") and not STATE.get("silent"):
        STATE["shots"] += 1
        ev("weapon_fired", "self", None, None, {"weapon": self.gun_type})
    return _orig_shoot(self)


def _rocket(self):
    if not STATE.get("silent"):
        STATE["shots"] += 1
        ev("weapon_fired", "self", None, None, {"weapon": "rocket launcher"})
    return _orig_rocket(self)


guns_mod.Gun.shoot = _shoot
guns_mod.Rocket.fire = _rocket


# ---------------------------------------------------------------- mouse picking along the view axis
def _pick():
    hit = raycast(camera.world_position, camera.forward, distance=99999, traverse_target=scene,
                  ignore=[player] + list(getattr(player, "guns", [])))
    if hit.hit:
        mouse.collision = hit
        mouse.hovered_entity = hit.entity
    else:
        mouse.collision = None
        mouse.hovered_entity = None


class _StubWatcher:
    """Offscreen windows have no mouse watcher; the locked mouse sits at screen centre."""
    def has_mouse(self): return True
    def get_mouse_x(self): return 0.0
    def get_mouse_y(self): return 0.0
    def get_mouse(self): return (0.0, 0.0)
    getMouseX = get_mouse_x
    getMouseY = get_mouse_y
    hasMouse = has_mouse


mouse._mouse_watcher = _StubWatcher()
mouse.update = _pick
mouse.locked = True

# ---------------------------------------------------------------- helpers
import particles as particles_mod  # noqa: E402

GUN_REST = {id(g): (g.z, g.x) for g in player.guns}   # as constructed, before any animation runs


def _reset_guns():
    """Bring every gun back to its constructed rest state so an episode does not inherit the last one."""
    for g in player.guns:
        g.disable()
    for g in player.guns:
        g.cooldown_t = 0
        g.can_shoot = True
        g.started_shooting = False
        g.charged = False
        g.shooting = False
        g.start_spring = False
        g.spring = guns_mod.Spring()
        g.rotation = (0, 0, 0)
        g.z, g.x = GUN_REST[id(g)]
        g.y = g.pos_y
    player.speed = 5
    player.current_gun = 0
    old_rocket = player.rocket_launcher.rocket
    destroy(old_rocket)
    player.rocket_launcher.rocket = guns_mod.Rocket(player.rocket_launcher, (0, 0, 0))
    player.rocket_launcher.ready = True
    player.rifle.enable()


BASE_HP = {id(e): (4 if isinstance(e, enemy_mod.BigEnemy) else 2) for e in player.enemies}
KEYS = {"w": 0, "a": 0, "s": 0, "d": 0}
MOUSE_DOWN = [False]
GAME_STARTED = [False]


def _wrap180(a):
    a = (a + 180.0) % 360.0
    return a - 180.0 if a != 0 else 180.0


def vfov_deg():
    # camera.fov is the HORIZONTAL fov (Panda single-argument set_fov); derive the vertical one
    asp = window.aspect_ratio or (W / H)
    return math.degrees(2 * math.atan(math.tan(math.radians(camera.fov / 2)) / asp))


def to_canon(v):
    """ursina (x right, y up, z forward, left handed) -> canonical (x, y, z up): (ux, uz, uy)."""
    return [float(v[0]), float(v[2]), float(v[1])]


def _los(origin, target_pos):
    try:
        d = Vec3(*target_pos) - Vec3(*origin)
        dist = d.length()
        if dist < 1e-6:
            return True
        hit = raycast(Vec3(*origin), d.normalized(), distance=dist, traverse_target=player.map,
                      ignore=[player])
        return not hit.hit
    except Exception:
        return None


_prev_pos = [None]


def _state(include_events=True):
    eye = camera.world_position
    pw = player.world_position
    vel = [0.0, 0.0, 0.0]
    if _prev_pos[0] is not None:
        vel = [(pw[0] - _prev_pos[0][0]) / (TICKS_PER_STEP * DT), (pw[2] - _prev_pos[0][2]) / (TICKS_PER_STEP * DT),
               (pw[1] - _prev_pos[0][1]) / (TICKS_PER_STEP * DT)]
    _prev_pos[0] = (pw[0], pw[1], pw[2])
    actors = []
    for i, e in enumerate(player.enemies):
        ep = e.world_position
        actors.append({"id": "e%d" % i, "kind": "enemy_ai", "team": "enemy", "pos": to_canon(ep),
                       "hp": float(e.health), "hp_max": float(BASE_HP[id(e)]), "alive": bool(e.enabled and e.health > 0),
                       "hostile": True, "los": _los(eye, ep) if e.enabled else None})
    gun = next((g for g in player.guns if g.enabled), None)
    st = {
        "tick": STATE["tick"],
        "game_time_s": float(STATE["t0"]),   # sum of ursina time.dt (what the game logic consumed) per tick
        "self": {"pos": to_canon(pw), "yaw_deg": _wrap180(90.0 - player.rotation_y), "pitch_deg": -float(camera.rotation_x),
                 "vel": vel, "hp": float(player.health), "hp_max": 10.0, "armor": None,
                 "weapon": gun.gun_type if gun else None, "ammo_mag": None, "ammo_reserve": None,
                 "alive": bool(player.health > 0), "crouched": False, "fov_deg": vfov_deg()},
        "actors": actors,
        "events": list(STATE["events"]) if include_events else [],
        "episode": {"done": bool(player.health <= 0), "reason": "death" if player.health <= 0 else None},
        "extra": {"eye_height_now": float(eye[1] - pw[1]), "score": int(player.score), "map": type(player.map).__name__,
                  "shots_total": STATE["shots"], "grounded": bool(player.grounded),
                  "fire_needs_release": bool(gun is not None and gun.gun_type == "rocket launcher"),
                  "eye_pos": to_canon(eye), "aspect": float(window.aspect_ratio or W / H), "hfov_deg": float(camera.fov)},
    }
    return st


def _key(k, down):
    if bool(KEYS.get(k, 0)) != down:
        KEYS[k] = 1 if down else 0
        app.input(k if down else k + " up", True)


def _tick():
    app.step()
    STATE["tick"] += 1
    STATE["t0"] += float(utime.dt)   # engine dt applied this tick (globalClock dt x application.time_scale)
    # the game's death screen slows time (time_scale 0.2); keep the clock fixed for the episode's remainder
    if player.health <= 0:
        application.time_scale = 1


def do_reset(seed):
    random.seed(seed)
    STATE["silent"] = True
    for k in KEYS:
        _key(k, False)
    if MOUSE_DOWN[0]:
        app.input("mouse1 up")
        MOUSE_DOWN[0] = False
    if not GAME_STARTED[0]:
        mainmenu.start()  # the menu's own "Start": enables player and enemies
        GAME_STARTED[0] = True
    for sq in list(application.sequences):   # pending invokes and animations of the last episode
        sq.kill()
    for e in list(scene.entities):
        if isinstance(e, (guns_mod.Bullet, particles_mod.Particles)):
            destroy(e)
    _reset_guns()
    for sq in list(application.sequences):   # the equip animation just started: drop it, rest pose is set
        sq.kill()
    player.rifle.start_spring = True
    player.rifle.y = player.rifle.pos_y
    player.rifle.rotation_x = 0
    mainmenu.end_screen.disable()
    mainmenu.enable_end_screen = True
    player.reset()  # game's own: position, health, score, time scale, enemy.reset_pos()
    camera.rotation_x = 0
    player.can_shake = False      # a killed shake invoke would leave the camera offset
    camera.position = (0, 2, 0)
    player.grounded = False
    player.jump_count = 0
    player.jumping = False
    player.movementX = player.movementZ = 0
    player.rope.can_rope = False
    player.dead = False
    for e in player.enemies:
        e.__dict__["_ufa_health"] = BASE_HP[id(e)]
        e.cooldown_t = 0
        e.particle_t = 0
        e.cooldown_length = random.uniform(1.5, 3)
        e.random = Vec3(random.randrange(-10, 10), random.randrange(0, 3), random.randrange(-10, 10))
    application.time_scale = 1
    # settle: the game spawns the body in the air; let it land (silent, not counted) so jump works
    for _ in range(240):
        if player.grounded:
            break
        app.step()
    STATE["tick"] = 0
    STATE["t0"] = 0.0
    STATE["shots"] = 0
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
    if fire and not MOUSE_DOWN[0]:
        app.input("mouse1")
        MOUSE_DOWN[0] = True
    elif not fire and MOUSE_DOWN[0]:
        app.input("mouse1 up")
        MOUSE_DOWN[0] = False
    if int(a.get("jump", 0)):
        app.input("space", True)
        app.input("space up", True)
    if int(a.get("next_weapon", 0)):
        app.input("wheel_up")
    dyaw = {0: 0.0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5}[turn]  # + = left (counter-clockwise)
    dpit = {0: 0.0, 1: 9.2, 2: -9.2}[pitch]                    # + = up
    look = a.get("look")
    if look is not None:   # contract 1.1: continuous look, a RATE spread evenly over the 8 ticks (never a snap)
        dyaw, dpit = float(look[0]), float(look[1])
    for _ in range(TICKS_PER_STEP):
        if dyaw:
            player.rotation_y -= dyaw / TICKS_PER_STEP
        if dpit:
            camera.rotation_x = min(max(-90, camera.rotation_x - dpit / TICKS_PER_STEP), 90)
        _tick()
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
                f.write(b'{"ok":true}\n'); f.flush()
                break
            elif c == "clock":
                a0 = (gc.getFrameTime(), gc.getFrameCount(), gc.getDt(), gc.getMode())
                _tick()
                out = {"before": a0, "after": (gc.getFrameTime(), gc.getFrameCount(), gc.getDt(), gc.getMode()),
                       "ursina_dt": utime.dt, "time_scale": application.time_scale}
            elif c == "bounds":
                from panda3d.core import Point3
                res = []
                for e in player.enemies:
                    bb = e.getTightBounds(scene) if hasattr(e, "getTightBounds") else None
                    cb = e.collider.node_path.getTightBounds(scene) if getattr(e, "collider", None) is not None and hasattr(e.collider, "node_path") else None
                    wp = e.world_position
                    def rel(b):
                        if not b: return None
                        lo, hi = b
                        return {"lo": [lo[0]-wp[0], lo[1]-wp[1], lo[2]-wp[2]], "hi": [hi[0]-wp[0], hi[1]-wp[1], hi[2]-wp[2]]}
                    res.append({"type": type(e).__name__, "model": rel(bb), "collider": rel(cb)})
                out = {"enemies": res}
            elif c == "ping":
                out = {"ok": True}
            else:
                out = {"error": "unknown cmd %r" % (c,)}
        except Exception as exc:  # report, keep serving
            out = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
        f.write((json.dumps(out) + "\n").encode())
        f.flush()
    try:
        conn.close(); srv.close()
    except Exception:
        pass


if __name__ == "__main__":
    serve()
    os._exit(0)
