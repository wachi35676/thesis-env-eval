"""Contract 1.4 for Godot Small FPS (fix group ``contract_1_4``, off by default).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: ``CharacterBody3D.is_on_floor()``, already sent by ufa_hook.gd as
  ``player.on_floor``. Sampled at the step boundary, so it flickers on flat ground (ADAPTER.md
  section 6: the controller is grounded on about 2 ticks in 8 at rest).
* ``extra.move_state.wall_contact``: ``CharacterBody3D.is_on_wall()``, read by the c14 hook
  (``hook/ufa_hook_c14.gd``, which extends ufa_hook.gd and only reads). Same step boundary sampling.
* ``extra.move_state.on_ladder``: null. The game has no ladder.
* ``episode.outcome``: "lost" when the game itself kills the player (Player.gd sets ``dead`` and shows
  its DeathScreen, ``player.dead``), else "unknown". The game has NO victory state: knocking every
  robot over is the adapter's own end (``all_robots_down``), so under ruling 5 it is "unknown".
  ``fell_out_of_world`` and ``max_steps`` are adapter ends, also "unknown".
* Not claimed: zone, objective, streak, buys, dropped_by (the game has none of them), and the zoom
  and drop actions (the camera fov is 75 and never changed by the game, and there is no drop input).

The c14 hook needs the extra script in the game folder Godot runs from. To keep the SHARED working
copy (``hook.apply.GAME``) byte identical, the group runs from a private copy ``C14_ROOT/game``
made from it (or, with config ``tree``, from that private tree, which bug tools own already).
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

HERE = Path(__file__).resolve().parent
C14_HOOK = HERE / "hook" / "ufa_hook_c14.gd"
C14_HOOK_OBSX = HERE / "hook" / "ufa_hook_obsx_c14.gd"
GROUP = "contract_1_4"
#: Private copies for group-on launches, OUTSIDE the shared work folder, so no tree another job
#: hashes or plays from gains or changes a file.
C14_ROOT = Path(r"D:\fps-slr\adapters\work-c14\R48774")

CLAIMS = {
    "extra.move_state": ("on_ground from CharacterBody3D.is_on_floor() (ufa_hook.gd player.on_floor), "
                         "wall_contact from CharacterBody3D.is_on_wall() (hook/ufa_hook_c14.gd), "
                         "on_ladder null (no ladder in the game). Sampled at the step boundary"),
    "episode.outcome": ("lost when Player.gd sets dead (its own DeathScreen), unknown at every other "
                        "end (the game has no victory state, all_robots_down is the adapter's end)"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def _sync(src: Path, dst: Path) -> None:
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        dst.write_bytes(src.read_bytes())


def prepare(game_dir: Path, hook_script: str, config: Mapping[str, Any], shared_game: Path) -> tuple[Path, str]:
    """The game folder and the ``-s`` script for a group-on launch. A private ``tree`` gets the c14
    hook added in place. The default launch runs from ``C14_ROOT/game``, a copy of the shared
    working copy, so the shared copy never gains a file."""
    obsx = bool(config.get("obsx"))
    if Path(game_dir).resolve() == Path(shared_game).resolve():
        private = C14_ROOT / "game"
        if not (private / "project.godot").exists():
            shutil.copytree(shared_game, private, dirs_exist_ok=True)
        for f in ("ufa_hook.gd", "ufa_hook_obsx.gd"):
            if (Path(shared_game) / f).exists():
                _sync(Path(shared_game) / f, private / f)
        rob = Path("Scripts") / "Robot.gd"
        _sync(Path(shared_game) / rob, private / rob)
        game_dir = private
    if obsx:
        _sync(C14_HOOK_OBSX, Path(game_dir) / C14_HOOK_OBSX.name)
        return Path(game_dir), "res://" + C14_HOOK_OBSX.name
    _sync(C14_HOOK, Path(game_dir) / C14_HOOK.name)
    return Path(game_dir), "res://" + C14_HOOK.name


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Godot Small FPS: move_state and outcome only. No zoom (fov fixed at 75), no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    p = raw.get("player") or {}
    obs["extra"]["move_state"] = {
        "on_ground": bool(p["on_floor"]) if "on_floor" in p else None,
        "wall_contact": bool(p["on_wall"]) if "on_wall" in p else None,
        "on_ladder": None,
    }
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif bool(p.get("dead")):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
