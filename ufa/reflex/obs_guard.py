"""Audit condition C1 (R1-AUDIT-VERDICT-2026-11-15.md): an observation key allowlist, enforced at
EVERY step of every R-1 episode, and the launch config check. Standard library only.

* OpenArena: every event ``detail`` key must be one of ``OA_DETAIL_KEYS`` and every ``extra`` key one
  of ``OA_EXTRA_KEYS``, the keys of the 72 pristine H8 go check streams from the same default
  runtime (the auditor's lists, copied verbatim). The auditor asked for the first 200 steps; R-1
  checks every step, which is stricter.
* AssaultCube: no allowlist exists yet. The first AssaultCube unit records the key sets (top level,
  ``self``, ``extra``, actor and event ``detail`` keys) of its first episode into
  ``<run root>/ac-keys-for-auditor.json`` and stops; every AssaultCube unit then waits until the
  auditor's answer is filed as ``AC_ALLOW_PATH`` (the same five sets, as lists).
* Every game: refuse any observation that holds, at any depth, a key named in the oracle
  observation key list of ROUNDS-REGISTRATION.md section 7 (``ORACLE_KEYS``, the list the round
  driver uses).
* Every game: the launch config must equal the plan file's ``launch_config`` for that game.

A violation raises ``ObsKeyViolation``; the worker then stops the unit, holds it, keeps the stream
under a ``.refused`` name and names the key, never its value.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

REPO = Path(__file__).resolve().parents[2]
#: ROUNDS-REGISTRATION.md section 7 rule 1, ``ufa/coach/rounds/driver.py`` ORACLE_KEYS
ORACLE_KEYS: frozenset[str] = frozenset(("bugs_obs", "bug_obs", "ufa_bugs", "bugs_bits", "bugs_masks", "bug_numbers"))
#: R1-AUDIT-VERDICT-2026-11-15.md C1, OpenArena
OA_DETAIL_KEYS: frozenset[str] = frozenset(("item_id", "kind", "listed", "map", "mod", "seed"))
OA_EXTRA_KEYS: frozenset[str] = frozenset((
    "acc_hits", "acc_shots", "deaths", "eye_height_now", "holdable", "items", "items_static", "items_up", "kills",
    "map", "onground", "powerups_mask", "pw_invis_ms", "pw_quad_ms", "rays", "rec_overflow", "respawn_latch",
    "score", "server_time_ms", "team", "team_kills_step", "weapon_state", "weapons_mask"))
#: The auditor's AssaultCube answer, filed by the steward. Until it exists AssaultCube units wait.
AC_ALLOW_PATH = REPO / "docs" / "fps-expansion" / "reflex-explore" / "R1-AC-KEYS-ALLOWED.json"
KEY_SETS = ("top", "self", "extra", "actor", "detail")


class ObsKeyViolation(RuntimeError):
    pass


def oracle_keys_in(obj: Any, depth: int = 0) -> list[str]:
    """Every key of ``obj``, at any depth, that is an oracle observation key name."""
    out: list[str] = []
    if depth > 12:
        return out
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if k in ORACLE_KEYS:
                out.append(str(k))
            out += oracle_keys_in(v, depth + 1)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out += oracle_keys_in(v, depth + 1)
    return out


def key_sets(obs: Mapping[str, Any]) -> dict[str, set[str]]:
    ks: dict[str, set[str]] = {k: set() for k in KEY_SETS}
    ks["top"].update(obs.keys())
    ks["self"].update((obs.get("self") or {}).keys())
    ks["extra"].update((obs.get("extra") or {}).keys())
    for a in obs.get("actors") or []:
        if isinstance(a, Mapping):
            ks["actor"].update(a.keys())
    for e in obs.get("events") or []:
        d = e.get("detail") if isinstance(e, Mapping) else None
        if isinstance(d, Mapping):
            ks["detail"].update(d.keys())
    return ks


def load_ac_allowlist(path: Path = AC_ALLOW_PATH) -> dict[str, frozenset[str]] | None:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not all(isinstance(d.get(k), list) for k in KEY_SETS):
        return None
    return {k: frozenset(d[k]) for k in KEY_SETS}


def recorded_outside(record: Mapping[str, Any] | None, allow: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    """Audit C1 for AssaultCube, the record only episode. The first AssaultCube episode runs before any
    allowlist exists, so nothing checked its keys. Once the auditor's answer is filed, the key sets that
    episode recorded (``ac-keys-for-auditor.json``) must lie inside it; otherwise that episode, and every
    AssaultCube unit after it, is refused. A missing or malformed record counts as outside."""
    ks = (record or {}).get("key_sets") if isinstance(record, Mapping) else None
    if not isinstance(ks, Mapping):
        return {"record": ["missing or malformed key_sets"]}
    out: dict[str, list[str]] = {}
    for k in KEY_SETS:
        allowed = allow.get(k)
        if allowed is None:
            continue
        bad = sorted(set(ks.get(k) or []) - set(allowed))
        if bad:
            out[k] = bad
    return out


class ObsGuard:
    """Per launch. ``check(obs)`` on every observation (the reset one included)."""

    def __init__(self, game: str, *, allow: Mapping[str, Iterable[str]] | None = None, record_only: bool = False) -> None:
        self.game = game
        self.record_only = record_only
        self.seen: dict[str, set[str]] = {k: set() for k in KEY_SETS}
        self.steps = 0
        if allow is not None:
            self.allow = {k: frozenset(v) for k, v in allow.items()}
        elif game == "openarena":
            self.allow = {"detail": OA_DETAIL_KEYS, "extra": OA_EXTRA_KEYS}
        elif game == "assaultcube":
            ac = load_ac_allowlist()
            self.allow = ac or {}
            if ac is None and not record_only:
                raise ObsKeyViolation("AssaultCube has no auditor allowlist yet (R1-AC-KEYS-ALLOWED.json)")
        else:
            self.allow = {}                       # the stand in and tests: oracle names only

    def check(self, obs: Mapping[str, Any]) -> None:
        self.steps += 1
        bad = oracle_keys_in(obs)
        if bad:
            raise ObsKeyViolation(f"oracle observation key in an observation: {sorted(set(bad))}")
        ks = key_sets(obs)
        for k, v in ks.items():
            self.seen[k] |= v
            allowed = self.allow.get(k)
            if allowed is not None and not self.record_only:
                out = v - allowed
                if out:
                    raise ObsKeyViolation(f"{self.game}: {k} key(s) outside the auditor's allowlist: {sorted(out)}")

    def record(self) -> dict[str, list[str]]:
        return {k: sorted(v) for k, v in self.seen.items()}


def check_launch_config(game: str, config: Mapping[str, Any], plan_config: Mapping[str, Any]) -> None:
    """Audit C1, last sentence: the launch config must equal the plan file's for the game."""
    if dict(config) != dict(plan_config):
        raise ObsKeyViolation(f"{game}: the launch config differs from the plan file's launch_config")
    bad = oracle_keys_in(config) + [k for k in config if "bug" in str(k).lower()]
    if bad:
        raise ObsKeyViolation(f"{game}: the launch config names a bug or oracle key: {sorted(set(bad))}")
