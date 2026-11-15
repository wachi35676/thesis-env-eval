"""Reference adapter for a REAL game: OpenFire (Godot 4.6), wrapping the frozen Stage 3 bridge.

Nothing under ``bridges/`` or ``runtime/`` is edited. The bridge's Python side,
``bridges/openfire/train/openfire_env.py``, is loaded by file path (no
``sys.path`` change) and driven exactly as the Stage 3 runs drove it: one
headless Godot host with ``--headless --fixed-fps 60``, lockstep TCP, 8 physics
ticks per control step (7.5 Hz).

Canonical action -> OpenFire Discrete(58) (one id per step):
  * core ids 0..49 = move*10 + turn*2 + fire (the canonical move and turn codes
    are identical to OpenFire's);
  * standalone verbs: 50 pitch up, 51 pitch down, 52 crouch toggle, 53 use,
    54 jump, 56 next weapon. A verb step carries no move, turn or fire.
  * ``verb_policy`` (config): "core_first" (default) sends the core id whenever
    move, turn or fire is non-zero and a verb only on otherwise idle steps;
    "verb_first" sends a verb whenever one is requested.
  * crouch is a HELD state in the contract; OpenFire latches it, so the adapter
    mirrors the latch (cleared by the bridge on reset) and sends a toggle when
    the requested state differs.
  * reload is UNSUPPORTED: OpenFire reloads by pulling the trigger on an empty
    magazine, so ``fire`` covers it. ADS (57) and the aim macro (55) are not
    exposed through the canonical action.

OpenFire state -> canonical obs (Godot is y-up, forward -Z):
  canonical (x, y, z) = (x_g, -z_g, y_g); yaw_deg = deg(yaw_g) + 90 (wrapped);
  pitch_deg = deg(_pitch). Units are metres.

Smooth look (opt in, config key ``smooth_look``, default off; handicap fix of 2026-11-15).
  Off: nothing below changes, ``look`` is False and the core converts the aim macro's look
  into the discrete 9.167 / 27.50 deg turns as before. On: the launch REQUIRES a ``runtime``
  tree whose ``bridge/of_bridge.gd`` is the derived look bridge (``look_hook.py``, sha256
  dcc14009...), checked before any process starts; ``look`` is True; a canonical
  ``Action.look`` (dyaw_deg, dpitch_deg) on a core step is sent as the step message's
  ``look`` field, radians per physics tick = radians(d) / 8, after the same joint clamp to
  400 deg/s the hook applies. The body adds it on each of the step's 8 ticks to the two floats
  the shipped mouse look writes. A look never rides on a verb id (verbs stay standalone).
"""
from __future__ import annotations

import importlib.util
import math
import socket
from pathlib import Path
from types import ModuleType
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, item_row
from ufa.adapters.openfire import look_hook as LH
from ufa.base import Adapter, ProcessGroup, make_capabilities
from ufa.contract import Action, make_event, wrap_deg

REPO_ROOT = Path(__file__).resolve().parents[3]
BRIDGE_ENV = REPO_ROOT / "bridges" / "openfire" / "train" / "openfire_env.py"

#: OpenFire's own port block for UFA (TCP bridge port; the ENet host then binds
#: UDP 30000 + port % 10000, which is checked too).
PORT_BLOCK = (50740, 50780)
TICK_HZ = 60
#: Camera fov: settings.gd default 75 deg vertical (KEEP_HEIGHT); weapon_db.gd zoom_fov
#: replaces it while aiming down sights (ADS is never toggled by this adapter).
BASE_FOV = 75.0
ZOOM_FOV = {"rifle": 55.0, "smg": 60.0, "shotgun": 65.0, "sniper": 25.0, "pistol": 60.0}
#: weapon_db.gd "automatic": false. weapon_manager.gd 302 fires these once per press
#: (_fired_this_press resets only when the trigger is released, set_trigger(false)).
SEMI_AUTO = {"shotgun", "sniper", "pistol"}
VERB = {"pitch_up": 50, "pitch_down": 51, "crouch": 52, "use": 53, "jump": 54, "next_weapon": 56}
#: physics ticks per control step (the bridge's action_repeat, OpenFireEnv(action_repeat=8))
ACTION_REPEAT = 8
#: opt in key for the smooth look handicap fix (2026-11-15). Absent or off = census behaviour.
SMOOTH_LOOK_KEY = "smooth_look"
#: the body's own pitch clamp on the agent path (hook only tree player.gd, +-0.80 rad)
BODY_PITCH_CLAMP = 0.80
#: Wire form of a look component (fix pass of 2026-11-15, review P1-1). Python's json.dumps writes
#: any float under 1e-4 in exponent form (``4.36e-05``); the bridge hands the line to Godot's
#: ``JSON.parse_string`` and quits the game when the result is not a Dictionary
#: (of_bridge.gd ``_recv_blocking`` and ``_physics_process``). So every look component is sent in
#: the plain RFC 8259 ``-? int frac`` form with exactly WIRE_DECIMALS decimals (no exponent, no
#: sign on zero), truncated toward zero so the joint size can never exceed the hook cap, and any
#: component under WIRE_SNAP_RAD in size is sent as 0.0. Resolution 1e-12 rad per tick, under
#: 5e-10 degrees per step; the snap is 1e-9 rad per tick, 4.6e-7 degrees per step.
WIRE_DECIMALS = 12
WIRE_SNAP_RAD = 1e-9
_ON = {"1", "true", "on", "yes"}
_OFF = {"0", "false", "off", "no", ""}


def smooth_look_on(config: Mapping[str, Any] | None) -> bool:
    """Parse the ``smooth_look`` key strictly: None/False/off words -> False, True/on words -> True."""
    v = (config or {}).get(SMOOTH_LOOK_KEY)
    if v is None or v is False:
        return False
    if v is True:
        return True
    if isinstance(v, int) and not isinstance(v, bool) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in _ON | _OFF:
        return v.strip().lower() in _ON
    raise ValueError(f"{SMOOTH_LOOK_KEY}={v!r} is not an on or off value")


def look_rate(look: Any) -> list[float] | None:
    """Canonical (dyaw_deg, dpitch_deg) per step -> [yaw, pitch] radians per physics tick for the
    look bridge, jointly clamped to the hook's own ceiling (400 deg/s), exactly as the hook clamps.
    None for no look, a zero look or a non-finite one (a NaN would not survive the JSON wire)."""
    if look is None:
        return None
    try:
        dy, dp = float(look[0]), float(look[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not (math.isfinite(dy) and math.isfinite(dp)) or (dy == 0.0 and dp == 0.0):
        return None
    y, p = math.radians(dy) / ACTION_REPEAT, math.radians(dp) / ACTION_REPEAT
    mag = math.hypot(y, p)
    if mag > LH.LOOK_CAP_TICK:
        k = LH.LOOK_CAP_TICK / mag
        y, p = y * k, p * k
    y, p = quantise_rate(y), quantise_rate(p)
    if y == 0.0 and p == 0.0:
        return None
    return [y, p]


def quantise_rate(v: float) -> float:
    """One look component as it goes on the wire: 0.0 under WIRE_SNAP_RAD (never -0.0), else
    truncated toward zero to WIRE_DECIMALS decimals. ``float(wire_number(q)) == q`` for the result."""
    if not math.isfinite(v) or abs(v) < WIRE_SNAP_RAD:
        return 0.0
    scale = 10 ** WIRE_DECIMALS
    q = math.trunc(v * scale) / scale
    return 0.0 if q == 0.0 else q


def wire_number(v: float) -> str:
    """A quantised component as JSON text, fixed notation only (``0.000043633231``, ``0.0``)."""
    if v == 0.0:
        return "0.0"
    t = f"{v:.{WIRE_DECIMALS}f}"
    if not all(c in "-.0123456789" for c in t):                # cannot happen for finite |v| < 1
        raise ValueError(f"look component {v!r} has no fixed wire form")
    return t


def step_line(a: int, wire: list[float]) -> str:
    """The step message with a look, written by hand so no number takes exponent form. Same keys,
    order and separators as ``json.dumps({"cmd": "step", "a": a, "ads": False, "look": wire})``."""
    return ('{"cmd": "step", "a": %d, "ads": false, "look": [%s, %s]}\n'
            % (int(a), wire_number(wire[0]), wire_number(wire[1])))


def _new_audit() -> dict[str, Any]:
    return {"look_steps": 0, "look_dropped_on_verb": 0, "look_nonfinite": 0, "look_clamped": 0,
            "checked": 0, "yaw_err_max_deg": 0.0, "pitch_err_max_deg": 0.0, "mismatch": 0}


def check_look_tree(runtime: Any) -> str:
    """The look bridge must be in the tree before the opt in may launch. Returns its sha256."""
    if not runtime:
        raise RuntimeError(f"{SMOOTH_LOOK_KEY} needs a runtime tree holding the look bridge")
    f = Path(runtime) / "bridge" / "of_bridge.gd"
    if not f.is_file():
        raise FileNotFoundError(f"{SMOOTH_LOOK_KEY}: no bridge at {f}")
    h = LH.sha256_bytes(f.read_bytes())
    if h != LH.LOOK_BRIDGE_SHA256:
        raise RuntimeError(f"{SMOOTH_LOOK_KEY}: {f} has sha256 {h[:12]}..., not the look bridge "
                           f"{LH.LOOK_BRIDGE_SHA256[:12]}... (a frozen bridge would silently drop "
                           "every look, so this launch is refused)")
    return h


def _load_bridge_env() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ufa_openfire_env", BRIDGE_ENV)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {BRIDGE_ENV}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _port_pair_free(port: int) -> bool:
    for kind, p in ((socket.SOCK_STREAM, port), (socket.SOCK_DGRAM, 30000 + port % 10000)):
        s = socket.socket(socket.AF_INET, kind)
        try:
            s.bind(("127.0.0.1", p))
        except OSError:
            return False
        finally:
            s.close()
    return True


def _vec(v: list[float]) -> list[float]:
    """Godot (x, y-up, z) -> canonical (x, y, z-up)."""
    return [float(v[0]), -float(v[2]), float(v[1])]


def items_from_pickups(pickups: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """adapter_fixes group items: ``extra.items`` rows from the bridge's ``pickups`` list.

    of_bridge.gd lists the NEAREST 8 nodes of the game's ``pickup`` group, sorted by
    distance, each with the game's own ``kind`` (pickup.gd: health, grenade, ammo, weapon),
    Godot position, ``available`` and ``rs`` (the node's ``respawn_time`` export). The
    bridge sends no node id, so the id is the kind plus the horizontal position rounded to
    0.5 m. Pickups do not move sideways (a settle only drops them onto the floor), so the id
    is stable for the episode. A repeated id gets a ``#n`` suffix so the list stays unique.
    The list is partial by design of the frozen bridge (8 nearest), which is disclosed."""
    rows: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for p in pickups or []:
        if not isinstance(p, dict) or not isinstance(p.get("pos"), (list, tuple)):
            continue
        kind = str(p.get("kind"))
        x, z = float(p["pos"][0]), float(p["pos"][2])
        base = f"{kind}@{round(x * 2) / 2:g},{round(z * 2) / 2:g}"
        n = seen.get(base, 0)
        seen[base] = n + 1
        rs = p.get("rs")
        av = p.get("available")
        rows.append(item_row(base if n == 0 else f"{base}#{n}", kind, _vec(p["pos"]),
                             None if av is None else bool(av),
                             respawn_s=float(rs) if isinstance(rs, (int, float)) and not isinstance(rs, bool) else None))
    return rows


class OpenFireAdapter(Adapter):
    name = "openfire"
    tier = "T1"
    engine = "godot4"

    def __init__(self) -> None:
        self._mod: ModuleType | None = None
        self._env: Any = None
        self._procs: ProcessGroup | None = None
        self.config: dict[str, Any] = {}
        self._latch = False
        self._prev: dict[str, Any] | None = None
        self._last_raw: dict[str, Any] | None = None
        self._tick0 = 0
        self._boot: tuple[list, list] | None = None
        self._fix: frozenset[str] = frozenset()   # adapter_fixes groups, empty = census behaviour
        self._smooth = False                      # smooth_look opt in, off = census behaviour
        self._look_bridge_sha: str | None = None
        #: smooth look tally for the launch (adapter attribute). With the key on, a copy of it and of
        #: the current episode's tally is also published as ``extra.look_audit`` (fix pass P1-8).
        self.look_audit: dict[str, Any] = {}
        self._ep_audit: dict[str, Any] = {}

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self._smooth = smooth_look_on(config)
        self.look_audit = _new_audit()
        self._ep_audit = _new_audit()
        self.config = {"mode": "tdm", "map": "res://maps/arena.tscn", "bots": 6, "skill": 1.0,
                       "verb_policy": "core_first", "port_block": PORT_BLOCK,
                       "connect_timeout": 120.0, "log_path": None, **(config or {})}
        if not self._mod:
            self._mod = _load_bridge_env()
        # ufa/bugs rollout (2026-11-09). "runtime" points this adapter's own copy of the
        # frozen bridge module at a game tree (the frozen tooling's own RUNTIME rebinding,
        # as bridges/openfire/arcade/arcade_env.py does, in this process only). "ufa_bugs"
        # (private ids) is translated by "bug_numbers" into the frozen private numbers and handed
        # to the frozen OpenFireEnv(private=...), the frozen tooling's only setting route.
        # "s3_raw" puts the bridge's raw state in extra.s3_raw, with the reset state's
        # instrument notes and private events prepended to the first step (as arcade_lane.py
        # does), so the frozen detectors can be run over the stream. With none of these
        # keys the adapter behaves exactly as before.
        bugs: list[int] = []
        ids = list(self.config.get("ufa_bugs") or [])
        if ids:
            if not self.config.get("runtime"):
                raise RuntimeError("ufa_bugs needs a runtime tree")
            nums = self.config.get("bug_numbers") or {}
            missing = [i for i in ids if str(i) not in nums]
            if missing:
                raise RuntimeError(f"no frozen bug number for {missing}")
            bugs = [int(nums[str(i)]) for i in ids]
        if self._smooth:
            self._look_bridge_sha = check_look_tree(self.config.get("runtime"))
        if self.config.get("runtime"):
            self._mod.RUNTIME = Path(self.config["runtime"])
        if not Path(self._mod.GODOT).exists():
            raise FileNotFoundError(f"Godot binary missing: {self._mod.GODOT}")
        if not (Path(self._mod.RUNTIME) / "bridge" / "of_bridge.gd").exists():
            raise FileNotFoundError(f"runtime tree has no bridge: {self._mod.RUNTIME} "
                                    "(see bridges/openfire/README.md, patchctl apply)")
        lo, hi = self.config["port_block"]
        port = next((p for p in range(lo, hi) if _port_pair_free(p)), None)
        if port is None:
            raise RuntimeError(f"no free OpenFire port pair in [{lo}, {hi})")
        self._procs = ProcessGroup(label=self.name)
        # Construct in two steps so the Godot Popen is reachable (and killed by PID)
        # even when the bridge's own constructor raises on a connect timeout.
        cls = self._mod.OpenFireEnv
        env = cls.__new__(cls)
        env._proc = None
        try:
            env.__init__(
                port=port, seed=int(seed), mode=self.config["mode"], map_path=self.config["map"],
                bots=int(self.config["bots"]), skill=float(self.config["skill"]),
                action_repeat=8, bugs=tuple(bugs), log_path=self.config["log_path"], quiet=True,
                connect_timeout=float(self.config["connect_timeout"]))
        finally:
            if getattr(env, "_proc", None) is not None:
                self._procs.adopt(env._proc)
        self._env = env
        self._env.reset()          # first reset only reads the boot state (no rebuild)
        self.port = port

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._env.reset(int(seed))          # rebuilds the world with this seed
        self._boot = ([dict(e) for e in raw.get("instr") or []], [dict(e) for e in raw.get("bug_events") or []])
        self._latch = False                       # the bridge clears its latches on reset
        self._prev = None
        self._tick0 = int(raw.get("tick", 0))     # canonical tick counts from the reset obs
        obs = self._to_canonical(raw, [make_event("round_start", 0, detail={"seed": int(seed)})])
        if self._smooth:
            self._ep_audit = _new_audit()
            self._publish_audit(obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = self.map_action(action)
        if a == VERB["crouch"]:
            self._latch = not self._latch
        wire = self._look_wire(action, a)
        prev = self._prev
        if wire is None:
            raw = self._env.step(a)               # the frozen wire, unchanged
        else:
            # the frozen OpenFireEnv.step sends only "a" and "ads"; the look bridge reads one
            # more field. Same socket file, same framing (one line, flushed) and same lockstep
            # read as the frozen _send and _recv. The line is written by hand (step_line) so that
            # no number takes the exponent form json.dumps would give it (review P1-1).
            self._env._f.write(step_line(a, wire).encode())
            self._env._f.flush()
            raw = self._env._recv()
            self._env.last = raw
        obs = self._to_canonical(raw, [])
        if wire is not None:
            self._audit_look(prev, raw.get("self") or {}, wire)
        if self._smooth:
            self._publish_audit(obs)
        obs["extra"]["openfire_action"] = a
        if self.config.get("s3_raw"):
            r = dict(raw)
            if self._boot is not None:
                r["instr"] = self._boot[0] + list(raw.get("instr") or [])
                r["bug_events"] = self._boot[1] + list(raw.get("bug_events") or [])
                self._boot = None
            obs["extra"]["s3_raw"] = r
        return obs, obs["events"]

    # ------------------------------------------------------------------ smooth look
    def _bump(self, key: str, n: int = 1) -> None:
        for au in (self.look_audit, self._ep_audit):
            au[key] = au.get(key, 0) + n

    def _peak(self, key: str, v: float) -> None:
        for au in (self.look_audit, self._ep_audit):
            au[key] = max(au.get(key, 0.0), v)

    def _publish_audit(self, obs: dict[str, Any]) -> None:
        """Key on only. The round driver writes every observation into its stream rows and the last
        one as ``final_obs`` (driver.py RecordingLayer.step and finish), so the episode's own tally
        and the launch's running tally are on record with the episode."""
        obs["extra"]["look_audit"] = {"episode": dict(self._ep_audit), "launch": dict(self.look_audit)}

    def _look_wire(self, action: Action, a: int) -> list[float] | None:
        """The ``look`` field for this step, or None (frozen wire). Only with the opt in on."""
        look = getattr(action, "look", None)
        if not self._smooth or look is None:
            return None
        wire = look_rate(look)
        if wire is None:
            try:
                fin = all(math.isfinite(float(v)) for v in look)
            except (TypeError, ValueError):
                fin = False
            if not fin:
                self._bump("look_nonfinite")
            return None
        if a >= 50:
            self._bump("look_dropped_on_verb")
            return None
        if math.hypot(float(look[0]), float(look[1])) > LH.LOOK_CAP_DEG_S * ACTION_REPEAT / LH.TICK_HZ + 1e-9:
            self._bump("look_clamped")
        self._bump("look_steps")
        return wire

    def _audit_look(self, prev: Mapping[str, Any] | None, s: Mapping[str, Any], wire: list[float]) -> None:
        """Realised view change against 8 x the commanded per tick rate, on steps where the body
        was alive before and after (a death, a respawn or a vehicle seat breaks the relation).
        Pitch is compared after the body's own +-0.80 rad clamp. A tally, never a raise."""
        if not prev or not prev.get("alive", True) or not s.get("alive", True):
            return
        try:
            dy = math.remainder(float(s.get("yaw", 0.0)) - float(prev.get("yaw", 0.0)), math.tau)
            p0, p1 = float(prev.get("pitch", 0.0)), float(s.get("pitch", 0.0))
        except (TypeError, ValueError):
            return
        ey = abs(math.degrees(math.remainder(dy - wire[0] * ACTION_REPEAT, math.tau)))
        want_p = max(-BODY_PITCH_CLAMP, min(BODY_PITCH_CLAMP, p0 + wire[1] * ACTION_REPEAT))
        ep = abs(math.degrees(p1 - want_p))
        self._bump("checked")
        self._peak("yaw_err_max_deg", ey)
        self._peak("pitch_err_max_deg", ep)
        if ey > 0.01 or ep > 0.01:
            self._bump("mismatch")

    def close(self) -> None:
        if self._env is not None:
            try:
                self._env.close()        # polite close, then the bridge's own taskkill /T
            except Exception:
                pass
            self._env = None
        if self._procs is not None:
            self._procs.close()          # anything still alive is killed by PID
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.crouched": "authoritative", "self.armor": "absent",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative",
                 "events.kill": "authoritative", "events.death": "authoritative",
                 "events.damage_taken": "authoritative", "events.weapon_fired": "derived",
                 "events.hit": "derived", "events.respawn": "derived",
                 "events.damage_dealt": "absent"},
            speed="lockstep", determinism="none", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=1.6, target_height=1.15, look=bool(self._smooth), aspect=1280 / 720,
            turn_deg={"slow": math.degrees(0.16), "fast": math.degrees(0.48)},
            notes=("actors = LOS-visible ENEMIES within 120 m only (the bridge's server raycast); "
                   "teammates and hidden enemies are absent, so los is always true. "
                   "One Discrete(58) id per step: verbs cost a step (verb_policy). reload unsupported "
                   "(empty-trigger reload). fov derived from settings.gd default and weapon_db zoom_fov. "
                   "Not bit-deterministic: Stage 3 G2 found 4 of 5 relaunches identical and in-process "
                   "resets not identical (bridges/openfire/runs/g2_determinism.json). "
                   "look=False: the frozen bridge takes one Discrete(58) id per step, no continuous view input. "
                   "target_height 1.15 = of_bridge.gd TORSO_Y. "
                   "No screenshot: the host runs --headless (dummy renderer)."))
        if fix_on(self._fix, "items"):
            caps["obs"]["extra.items"] = "authoritative"   # bridge pickups, nearest 8 (of_bridge.gd)
        if self._smooth:
            caps["notes"] = caps["notes"].replace(
                "look=False: the frozen bridge takes one Discrete(58) id per step, no continuous view input. ",
                "look=True (smooth_look): the look bridge takes a per tick yaw and pitch rate beside a core "
                "id and the body integrates it over the step's 8 ticks, jointly capped at 400 deg/s. ")
            caps[SMOOTH_LOOK_KEY] = {"on": True, "bridge_sha256": self._look_bridge_sha or LH.LOOK_BRIDGE_SHA256,
                                     "cap_deg_s": LH.LOOK_CAP_DEG_S, "ticks_per_step": ACTION_REPEAT,
                                     "pitch_clamp_deg": round(math.degrees(BODY_PITCH_CLAMP), 4),
                                     "verbs_carry_look": False}
        return mark_caps(caps, self._fix)

    # ------------------------------------------------------------------ mapping
    def map_action(self, a: Action) -> int:
        """Canonical action -> one OpenFire Discrete(58) id."""
        # smooth look on and a real look requested: the look replaces turn and pitch (contract:
        # with look set, turn and pitch are 0), and a look step is not an idle step.
        looking = self._smooth and look_rate(getattr(a, "look", None)) is not None
        core = a.move * 10 + (0 if looking else a.turn) * 2 + a.fire
        verbs: list[int] = []
        if bool(a.crouch) != self._latch:
            verbs.append(VERB["crouch"])
        if a.pitch and not looking:
            verbs.append(VERB["pitch_up"] if a.pitch == 1 else VERB["pitch_down"])
        if a.jump:
            verbs.append(VERB["jump"])
        if a.use:
            verbs.append(VERB["use"])
        if a.next_weapon:
            verbs.append(VERB["next_weapon"])
        if verbs and ((core == 0 and not looking) or self.config.get("verb_policy") == "verb_first"):
            return verbs[0]
        return core

    def _to_canonical(self, raw: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        s = raw.get("self") or {}
        tick = int(raw.get("tick", 0)) - self._tick0
        weapon = s.get("weapon") or None
        alive = bool(s.get("alive", True))
        fov = ZOOM_FOV.get(weapon or "", BASE_FOV) if s.get("ads") else BASE_FOV
        for e in raw.get("events") or []:
            kind = e.get("e")
            if kind == "kill":
                events.append(make_event("kill", tick, source="self", amount=float(e.get("n", 1))))
            elif kind == "death":
                events.append(make_event("death", tick, target="self", amount=float(e.get("n", 1))))
            elif kind == "damage_taken":
                events.append(make_event("damage_taken", tick, target="self", amount=float(e.get("d", 0.0)),
                                         detail="attacker_unattributed: bot fire, grenade, fall or hazard (hp delta)"))
        prev = self._prev
        if prev is not None:
            fired = int(s.get("shots_fired", 0)) - int(prev.get("shots_fired", 0))
            if fired > 0:
                events.append(make_event("weapon_fired", tick, source="self", amount=float(fired),
                                         detail=weapon))
            hits = int(s.get("shots_hit", 0)) - int(prev.get("shots_hit", 0))
            if hits > 0:
                events.append(make_event("hit", tick, source="self", amount=float(hits), detail=weapon))
            if alive and not prev.get("alive", True):
                events.append(make_event("respawn", tick, target="self"))
        done = bool(raw.get("done"))
        reason = None
        if done:
            reason = "match_end" if not raw.get("match_active", True) else "max_steps"
            events.append(make_event("round_end", tick, detail=reason))
        self._prev = s
        self._last_raw = raw
        more: dict[str, Any] = {}
        if fix_on(self._fix, "items"):
            more["items"] = items_from_pickups(raw.get("pickups"))
        actors = [{"id": int(e["id"]), "kind": "bot", "team": int(e.get("team", 0)),
                   "pos": _vec(e["pos"]), "hp": float(e.get("hp", 0.0)), "alive": True,
                   "hostile": True, "los": True} for e in raw.get("enemies") or []]
        return {
            "tick": tick, "game_time_s": tick / TICK_HZ,
            "self": {"pos": _vec(s.get("pos", [0, 0, 0])),
                     "yaw_deg": wrap_deg(math.degrees(float(s.get("yaw", 0.0))) + 90.0),
                     "pitch_deg": math.degrees(float(s.get("pitch", 0.0))),
                     "vel": _vec(s.get("vel", [0, 0, 0])), "hp": float(s.get("hp", 0.0)),
                     "hp_max": 100.0, "armor": None, "weapon": weapon,
                     "ammo_mag": int(s.get("mag", 0)), "ammo_reserve": int(s.get("reserve", 0)),
                     "alive": alive, "crouched": float(s.get("crouch", 0.0)) > 0.5,
                     "fov_deg": fov},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"fire_needs_release": (weapon or "") in SEMI_AUTO,
                      "eye_height_now": 1.6 + (1.05 - 1.6) * min(1.0, max(0.0, float(s.get("crouch", 0.0)))),
                      "engine_tick": raw.get("tick"), "mode": raw.get("mode"), "step": raw.get("step"), "episode": raw.get("episode"),
                      "team": s.get("team"), "kills": s.get("kills"), "deaths": s.get("deaths"),
                      "shots_fired": s.get("shots_fired"), "shots_hit": s.get("shots_hit"),
                      "grenades": s.get("grenades"), "slots": s.get("slots"),
                      "on_floor": s.get("on_floor"), "n_enemies_alive": raw.get("n_enemies_alive"),
                      "nearest_enemy_dist": raw.get("nearest_enemy_dist"),
                      "dom": raw.get("dom"), "dom_score": raw.get("dom_score"),
                      "pickups": raw.get("pickups"), "objective": raw.get("objective"),
                      "coverage_cells": raw.get("coverage_cells"),
                      "bug_events": raw.get("bug_events"), "bugs_armed": raw.get("bugs_armed"),
                      **more},
        }


ADAPTER_CLASS = OpenFireAdapter
