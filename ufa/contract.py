"""The canonical UFA contract: cadence, action, observation (ADAPTER-DESIGN.md section 2).

Standard library only. Every adapter, the coach, the reflex policy and the
human-like layer read and write exactly these structures.

Coordinate frame (every adapter converts into it):
  * right-handed, z is UP; x and y span the ground plane;
  * ``yaw_deg`` is the heading in the x-y plane, measured counter-clockwise
    (seen from above) from +x, wrapped to (-180, 180]; turning LEFT increases it;
  * ``pitch_deg`` is positive when looking UP, 0 is level;
  * ``tick`` (engine ticks) and ``game_time_s`` count from the episode's reset
    observation (0 there), so two runs with one seed are comparable;
  * positions in metres when the game's scale is known, otherwise game units
    (the adapter reports which in ``capabilities()["units"]``).
"""
from __future__ import annotations

import math
import operator
import random
from dataclasses import dataclass
from typing import Any, Mapping

# ----------------------------------------------------------------- cadence

CONTROL_HZ: float = 7.5
STEP_S: float = 1.0 / 7.5          # 133.3 ms of game time per control step

TURN_SLOW_DEG: float = 9.2         # yaw per step, turn 1 and 2
TURN_FAST_DEG: float = 27.5        # yaw per step, turn 3 and 4
PITCH_STEP_DEG: float = 9.2        # pitch per step, pitch 1 and 2

# ----------------------------------------------------------------- action

MOVE_NONE, MOVE_FORWARD, MOVE_BACK, MOVE_LEFT, MOVE_RIGHT = range(5)
TURN_NONE, TURN_LEFT_SLOW, TURN_RIGHT_SLOW, TURN_LEFT_FAST, TURN_RIGHT_FAST = range(5)
PITCH_NONE, PITCH_UP, PITCH_DOWN = range(3)

#: Field name -> number of values, in encoding order (first = most significant).
ACTION_FIELDS: dict[str, int] = {
    "move": 5,
    "turn": 5,
    "pitch": 3,
    "fire": 2,
    "jump": 2,
    "crouch": 2,
    "reload": 2,
    "use": 2,
    "next_weapon": 2,
    "aim": 2,
}

N_ACTIONS: int = math.prod(ACTION_FIELDS.values())     # 9600

#: Fields added after contract 1.0. ``Action.to_dict`` omits them while they are at
#: their default, so a game hook written against 1.0 never sees an unknown key.
POST_1_0_FIELDS: tuple[str, ...] = ("aim",)

#: Largest |component| a continuous ``look`` may carry before any cap (sanity bound).
LOOK_MAX_ABS_DEG: float = 360.0

#: Signed yaw change in degrees per step for each turn value (+ = left).
TURN_DEG: dict[int, float] = {
    TURN_NONE: 0.0,
    TURN_LEFT_SLOW: TURN_SLOW_DEG,
    TURN_RIGHT_SLOW: -TURN_SLOW_DEG,
    TURN_LEFT_FAST: TURN_FAST_DEG,
    TURN_RIGHT_FAST: -TURN_FAST_DEG,
}
#: Signed pitch change in degrees per step for each pitch value (+ = up).
PITCH_DEG: dict[int, float] = {PITCH_NONE: 0.0, PITCH_UP: PITCH_STEP_DEG,
                               PITCH_DOWN: -PITCH_STEP_DEG}


@dataclass(frozen=True)
class Action:
    """One control step's input. Semantics per field:

    move, turn, pitch : see the constants above (held for the whole step).
    fire              : trigger held for the step.
    crouch            : crouched while 1 (a HELD state; toggle-style games latch it).
    jump, reload, use, next_weapon : pressed during this step (edge-style).
    aim               : 1 asks the core aim macro (``ufa.aim.AimMacro``) to turn toward
                        the nearest perceivable target and decide the trigger. It is
                        RESOLVED by the core (``UfaEnv`` or ``HumanLikeLayer``) and is
                        always 0 by the time an action reaches an adapter.
    look              : optional continuous view change for this step, a pair
                        ``(dyaw_deg, dpitch_deg)`` (+ = left, + = up), default None.
                        It is OUTSIDE the Discrete encoding. When set, ``turn`` and
                        ``pitch`` must be 0. An adapter that declares
                        ``capabilities()["look"]`` applies it as an angular RATE spread
                        evenly over the step's engine ticks, never as one snap
                        (Stage 3H ruling R10). An adapter that does not declare it is
                        never sent a look: the core converts it to discrete turns.
    A field the game cannot express is a no-op and listed as unsupported.
    """

    move: int = 0
    turn: int = 0
    pitch: int = 0
    fire: int = 0
    jump: int = 0
    crouch: int = 0
    reload: int = 0
    use: int = 0
    next_weapon: int = 0
    aim: int = 0
    look: tuple[float, float] | None = None

    def __post_init__(self) -> None:
        for name, n in ACTION_FIELDS.items():
            v = getattr(self, name)
            try:
                iv = operator.index(v)          # accepts int, bool and numpy ints
            except TypeError:
                raise ValueError(f"Action.{name}={v!r} is not an integer") from None
            if not 0 <= iv < n:
                raise ValueError(f"Action.{name}={v!r} outside 0..{n - 1}")
            object.__setattr__(self, name, int(iv))
        lk = self.look
        if lk is not None:
            try:
                dy, dp = (float(x) for x in lk)
            except (TypeError, ValueError):
                raise ValueError(f"Action.look={lk!r} is not a (dyaw_deg, dpitch_deg) pair") from None
            if not (math.isfinite(dy) and math.isfinite(dp)):
                raise ValueError(f"Action.look={lk!r} is not finite")
            if abs(dy) > LOOK_MAX_ABS_DEG or abs(dp) > LOOK_MAX_ABS_DEG:
                raise ValueError(f"Action.look={lk!r} exceeds {LOOK_MAX_ABS_DEG} deg per step")
            if self.turn != 0 or self.pitch != 0:
                raise ValueError("Action.look is set, so turn and pitch must be 0")
            object.__setattr__(self, "look", (dy, dp))

    # -- dict form
    def to_dict(self) -> dict[str, Any]:
        """Plain dict, JSON-serialisable.

        The nine contract 1.0 fields are always present. ``aim`` is present only
        when 1 and ``look`` only when set (as ``[dyaw_deg, dpitch_deg]``), so a game
        hook written against contract 1.0 keeps receiving exactly the 1.0 shape.
        """
        d: dict[str, Any] = {}
        for k in ACTION_FIELDS:
            v = int(getattr(self, k))
            if k in POST_1_0_FIELDS and v == 0:
                continue
            d[k] = v
        if self.look is not None:
            d["look"] = [float(self.look[0]), float(self.look[1])]
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Action":
        """Build from a dict; missing fields are 0 (look None), unknown keys raise."""
        unknown = set(d) - set(ACTION_FIELDS) - {"look"}
        if unknown:
            raise ValueError(f"unknown action fields: {sorted(unknown)}")
        kw: dict[str, Any] = {k: int(v) for k, v in d.items() if k != "look"}
        if d.get("look") is not None:
            kw["look"] = tuple(d["look"])
        return cls(**kw)

    # -- flat Discrete(N_ACTIONS) form
    def encode(self) -> int:
        """Mixed-radix index in [0, N_ACTIONS); ``move`` is most significant.

        ``look`` is not part of the encoding (it is continuous) and is dropped.
        """
        idx = 0
        for name, n in ACTION_FIELDS.items():
            idx = idx * n + int(getattr(self, name))
        return idx

    @classmethod
    def decode(cls, idx: int) -> "Action":
        """Inverse of :meth:`encode` (``look`` is None)."""
        idx = int(idx)
        if not 0 <= idx < N_ACTIONS:
            raise ValueError(f"action index {idx} outside 0..{N_ACTIONS - 1}")
        vals: dict[str, int] = {}
        for name, n in reversed(list(ACTION_FIELDS.items())):
            idx, vals[name] = divmod(idx, n)
        return cls(**vals)

    # -- convenience
    @classmethod
    def random(cls, rng: random.Random) -> "Action":
        """Uniform over every discrete field independently (the random arm); no look."""
        return cls(**{k: rng.randrange(n) for k, n in ACTION_FIELDS.items()})

    @classmethod
    def noop(cls) -> "Action":
        return cls()

    def is_noop(self) -> bool:
        return self.encode() == 0 and self.look is None

    def replace(self, **kw: Any) -> "Action":
        d: dict[str, Any] = {k: getattr(self, k) for k in ACTION_FIELDS}
        d["look"] = self.look
        d.update(kw)
        return Action(**d)


# ----------------------------------------------------------------- observation

EVENT_TYPES: tuple[str, ...] = (
    "damage_dealt", "damage_taken", "kill", "death", "respawn", "pickup",
    "weapon_fired", "hit", "objective", "round_start", "round_end",
    "level_change", "error",
)
EV_DAMAGE_DEALT, EV_DAMAGE_TAKEN, EV_KILL, EV_DEATH, EV_RESPAWN, EV_PICKUP, \
    EV_WEAPON_FIRED, EV_HIT, EV_OBJECTIVE, EV_ROUND_START, EV_ROUND_END, \
    EV_LEVEL_CHANGE, EV_ERROR = EVENT_TYPES

ACTOR_KINDS: tuple[str, ...] = ("bot", "enemy_ai", "npc", "player")
EVENT_KEYS: tuple[str, ...] = ("type", "tick", "source", "target", "amount", "detail")

#: self fields that must be present AND non-null.
SELF_REQUIRED: tuple[str, ...] = ("pos", "yaw_deg", "pitch_deg", "hp", "alive")
#: self fields that must be present but may be null when the game has no such value.
SELF_NULLABLE: tuple[str, ...] = ("vel", "hp_max", "armor", "weapon", "ammo_mag",
                                  "ammo_reserve", "crouched", "fov_deg")
ACTOR_REQUIRED: tuple[str, ...] = ("id", "kind", "pos", "alive")
ACTOR_NULLABLE: tuple[str, ...] = ("team", "hp", "hostile", "los")


def make_event(type: str, tick: int, source: Any = None, target: Any = None,
               amount: float | None = None, detail: Any = None) -> dict[str, Any]:
    """Build one canonical event dict (raises on a type outside the closed list)."""
    if type not in EVENT_TYPES:
        raise ValueError(f"event type {type!r} not in EVENT_TYPES")
    return {"type": type, "tick": int(tick), "source": source, "target": target,
            "amount": amount, "detail": detail}


def empty_obs() -> dict[str, Any]:
    """A schema-valid skeleton an adapter can fill in."""
    return {
        "tick": 0, "game_time_s": 0.0,
        "self": {"pos": [0.0, 0.0, 0.0], "yaw_deg": 0.0, "pitch_deg": 0.0,
                 "vel": None, "hp": 0.0, "hp_max": None, "armor": None,
                 "weapon": None, "ammo_mag": None, "ammo_reserve": None,
                 "alive": True, "crouched": None, "fov_deg": None},
        "actors": [], "events": [],
        "episode": {"done": False, "reason": None},
        "extra": {},
    }


def wrap_deg(a: float) -> float:
    """Wrap an angle to (-180, 180]."""
    a = math.fmod(a, 360.0)
    if a <= -180.0:
        a += 360.0
    elif a > 180.0:
        a -= 360.0
    return a


def _is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _is_vec3(x: Any) -> bool:
    return isinstance(x, (list, tuple)) and len(x) == 3 and all(_is_num(v) for v in x)


def validate_obs(obs: Any) -> list[str]:
    """Return a list of schema problems; an empty list means the obs is valid."""
    p: list[str] = []
    if not isinstance(obs, dict):
        return ["obs is not a dict"]
    for k in ("tick", "game_time_s", "self", "actors", "events", "episode", "extra"):
        if k not in obs:
            p.append(f"missing top-level key {k!r}")
    if "tick" in obs and not (isinstance(obs["tick"], int) and not isinstance(obs["tick"], bool)):
        p.append("tick must be int")
    if "game_time_s" in obs and not _is_num(obs["game_time_s"]):
        p.append("game_time_s must be a finite number")

    s = obs.get("self")
    if not isinstance(s, dict):
        p.append("self must be a dict")
    else:
        for k in SELF_REQUIRED:
            if s.get(k) is None:
                p.append(f"self.{k} missing or null")
        for k in SELF_NULLABLE:
            if k not in s:
                p.append(f"self.{k} missing (use null when unknown)")
        if s.get("pos") is not None and not _is_vec3(s["pos"]):
            p.append("self.pos must be [x, y, z] finite numbers")
        if s.get("vel") is not None and not _is_vec3(s["vel"]):
            p.append("self.vel must be [x, y, z] or null")
        for k in ("yaw_deg", "pitch_deg", "hp", "hp_max", "armor", "fov_deg"):
            if s.get(k) is not None and not _is_num(s[k]):
                p.append(f"self.{k} must be a finite number")
        if _is_num(s.get("yaw_deg")) and not -180.0 <= s["yaw_deg"] <= 180.0:
            p.append("self.yaw_deg outside [-180, 180]")
        if _is_num(s.get("pitch_deg")) and not -90.0 <= s["pitch_deg"] <= 90.0:
            p.append("self.pitch_deg outside [-90, 90]")
        if _is_num(s.get("fov_deg")) and not 0.0 < s["fov_deg"] < 180.0:
            p.append("self.fov_deg outside (0, 180)")
        for k in ("ammo_mag", "ammo_reserve"):
            if s.get(k) is not None and not (isinstance(s[k], int) and not isinstance(s[k], bool)):
                p.append(f"self.{k} must be int or null")
        for k in ("alive", "crouched"):
            if s.get(k) is not None and not isinstance(s[k], bool):
                p.append(f"self.{k} must be bool")
        if s.get("weapon") is not None and not isinstance(s["weapon"], str):
            p.append("self.weapon must be str or null")

    acts = obs.get("actors")
    if not isinstance(acts, list):
        p.append("actors must be a list")
    else:
        for i, a in enumerate(acts):
            if not isinstance(a, dict):
                p.append(f"actors[{i}] is not a dict")
                continue
            for k in ACTOR_REQUIRED:
                if a.get(k) is None:
                    p.append(f"actors[{i}].{k} missing or null")
            for k in ACTOR_NULLABLE:
                if k not in a:
                    p.append(f"actors[{i}].{k} missing (use null when unknown)")
            if a.get("kind") is not None and a["kind"] not in ACTOR_KINDS:
                p.append(f"actors[{i}].kind {a['kind']!r} not in {ACTOR_KINDS}")
            if a.get("pos") is not None and not _is_vec3(a["pos"]):
                p.append(f"actors[{i}].pos must be [x, y, z]")
            if a.get("hp") is not None and not _is_num(a["hp"]):
                p.append(f"actors[{i}].hp must be a number or null")
            for k in ("alive", "hostile", "los"):
                if a.get(k) is not None and not isinstance(a[k], bool):
                    p.append(f"actors[{i}].{k} must be bool or null")

    evs = obs.get("events")
    if not isinstance(evs, list):
        p.append("events must be a list")
    else:
        for i, e in enumerate(evs):
            if not isinstance(e, dict):
                p.append(f"events[{i}] is not a dict")
                continue
            for k in EVENT_KEYS:
                if k not in e:
                    p.append(f"events[{i}] missing key {k!r}")
            if e.get("type") not in EVENT_TYPES:
                p.append(f"events[{i}].type {e.get('type')!r} not in EVENT_TYPES")
            if e.get("amount") is not None and not _is_num(e["amount"]):
                p.append(f"events[{i}].amount must be a number or null")

    ep = obs.get("episode")
    if not isinstance(ep, dict):
        p.append("episode must be a dict")
    else:
        if not isinstance(ep.get("done"), bool):
            p.append("episode.done must be bool")
        if "reason" not in ep:
            p.append("episode.reason missing (null while running)")
    if "extra" in obs and not isinstance(obs["extra"], dict):
        p.append("extra must be a dict")
    return p
