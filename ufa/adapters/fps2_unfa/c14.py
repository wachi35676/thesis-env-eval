"""Contract 1.4 for unfa FPS ("FPS2 (unfa)", uid R16276, fix group ``contract_1_4``, off by default).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: ``KinematicBody.is_on_floor()`` of the player, already sent by
  hook/ufa_hook.gd as ``player.on_floor``. Sampled at the step boundary (after the step's 8 ticks).
* ``extra.move_state.wall_contact``: ``KinematicBody.is_on_wall()`` of the player, read by the c14 hook
  (``hook/ufa_hook_c14.gd``, which extends ufa_hook.gd and only reads). It is the engine's result of the
  player's last ``move_and_slide`` (Player.gd line 265 in walk mode). Same step boundary sampling.
* ``extra.move_state.on_ladder``: null. The game has no ladder.
* ``episode.outcome``: "lost" when the game itself kills the player: Character.gd ``kill()`` (lines
  60 to 71) emits ``died`` and sets ``state_alive`` false, ``death()`` (lines 28 to 32) plays the death
  animation, Player.gd ``damage()`` line 63 plays the Death sound, and Player.gd lines 202, 221 and 301
  stop all input. The death is final in the shipped game (ruling of 2026-11-17, no continuation):
  ``state_alive`` is set true only at its declaration (Character.gd line 20) and nothing in the game's
  .gd scripts respawns, revives, reloads or changes the scene (a search of every .gd file of the
  game for respawn, revive, reload_current_scene and change_scene finds nothing).
  The hook sends ``state_alive`` as ``player.alive``. Every other end is "unknown":
  the game has NO victory state (World.tscn, Test01.gd, HUD.gd and HUD.tscn hold none), so
  ``all_enemies_dead`` is the adapter's own end, and ``fell_out_of_world`` and ``max_steps`` are adapter
  ends too (ruling 2).
* Not claimed: zone, objective, streak, buys, dropped_by (the game has none of them). Zoom and drop
  are declared False: the camera fov is 90 in Player.tscn line 227 and no game script or animation
  track changes it, and there is no drop input.

The c14 hook needs the extra script and its base where Godot can resolve ``res://ufa_hook.gd``. The
shared working copy (``hook.apply.GAME``, with the hook beside it in ``hook.apply.WORK``) must stay
byte identical, so a group-on launch runs from a private copy ``C14_ROOT/game`` made from it (or, with
config ``game_root``, from that tree in place, refused when it lies inside the shared work folder).
The Godot runtime is 3.0.6, so the c14 hook calls the parent with ``._state()``, not ``super``.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

HERE = Path(__file__).resolve().parent
C14_HOOK = HERE / "hook" / "ufa_hook_c14.gd"
BASE_HOOK_NAME = "ufa_hook.gd"
GROUP = "contract_1_4"
#: Private copies for group-on launches, OUTSIDE the shared work folder, so no tree another job
#: hashes or plays from gains or changes a file.
C14_ROOT = Path(r"D:\fps-slr\adapters\work-c14\R16276")

CLAIMS = {
    "extra.move_state": ("on_ground from KinematicBody.is_on_floor() (ufa_hook.gd player.on_floor), "
                         "wall_contact from KinematicBody.is_on_wall() (hook/ufa_hook_c14.gd), "
                         "on_ladder null (no ladder in the game). Sampled at the step boundary"),
    "episode.outcome": ("lost when the game kills the player (Character.gd kill() sets state_alive false "
                        "and emits died, death animation and Death sound), unknown at every other end "
                        "(the game has no victory state, all_enemies_dead is the adapter's end)"),
}

#: The hook files a group-on game folder carries beyond the shared copy (left out of its digest).
C14_FILES = (BASE_HOOK_NAME, C14_HOOK.name)


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def _sync(src: Path, dst: Path) -> None:
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        dst.write_bytes(src.read_bytes())


def tree_digest(root: Path, skip: tuple[str, ...] = ()) -> dict[str, Any]:
    """sha256 over the sorted relative paths and contents of every file under ``root`` (the hook
    files named in ``skip`` left out), and the file count."""
    h = hashlib.sha256()
    n = 0
    for f in sorted(x for x in Path(root).rglob("*") if x.is_file()):
        rel = f.relative_to(root).as_posix()
        if rel in skip:
            continue
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(f.read_bytes()).digest())
        n += 1
    return {"sha256": h.hexdigest(), "files": n}


def prepare(adapter: Any, game_dir: Path, base_hook: Path, shared_game: Path) -> tuple[Path, str]:
    """The game folder and the ``-s`` script (an absolute path, as the base launch passes) for a
    group-on launch.

    * Default launch (``game_dir`` is the shared working copy): run from the private copy
      ``C14_ROOT/game``. At EVERY launch the private copy (the two hook files left out) is hashed
      against the shared copy. When they differ the private copy is deleted and copied again, and the
      launch is refused if they still differ. Both hashes (and whether a recopy happened) are recorded
      in ``adapter._c14_copy`` and published in ``capabilities()["contract_1_4"]["private_copy"]``.
    * Config ``game_root`` (a game tree of the caller): the two hook files are added in place, but a
      tree inside the shared work folder (``hook.apply.WORK``, which holds the shared copy, its hook
      and any tree other jobs hash or play from) is REFUSED, so no such tree ever gains a file.

    ``base_hook`` is the shared hook the group-off launch passes to ``-s``; its bytes are copied as
    ``res://ufa_hook.gd`` so the c14 hook's ``extends`` resolves to exactly that script.
    """
    shared_game = Path(shared_game)
    base_hook = Path(base_hook)
    gd = Path(game_dir)
    rec: dict[str, Any] = {"shared": str(shared_game)}
    if gd.resolve() == shared_game.resolve():
        private = C14_ROOT / "game"
        want = tree_digest(shared_game)
        have = tree_digest(private, C14_FILES) if (private / "project.godot").exists() else None
        rec.update(shared_digest=want, private_digest_before=have, recopied=False)
        if have != want:
            if private.exists():
                shutil.rmtree(private)
            private.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(shared_game, private)
            rec["recopied"] = True
            have = tree_digest(private, C14_FILES)
            if have != want:
                raise RuntimeError(f"contract_1_4: private copy {private} still differs from the shared copy")
        rec.update(private=str(private), private_digest=have)
        gd = private
    else:
        work = shared_game.parent.resolve()
        try:
            gd.resolve().relative_to(work)
            inside = True
        except ValueError:
            inside = False
        if inside:
            raise ValueError(f"contract_1_4: config game_root {gd} lies inside the shared work folder {work}; "
                             "the c14 hook would add files to a tree other jobs use. Copy it elsewhere.")
        rec.update(tree=str(gd), in_place=True)
    _sync(base_hook, gd / BASE_HOOK_NAME)
    _sync(C14_HOOK, gd / C14_HOOK.name)
    rec["base_hook_sha256"] = hashlib.sha256(base_hook.read_bytes()).hexdigest()
    rec["hook"] = C14_HOOK.name
    rec["hook_sha256"] = hashlib.sha256(C14_HOOK.read_bytes()).hexdigest()
    adapter._c14_copy = rec
    return gd, str(gd / C14_HOOK.name)


def caps(c: dict[str, Any], adapter: Any = None) -> dict[str, Any]:
    c = mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                      notes=("unfa FPS: move_state and outcome only. No zoom (camera fov 90, never "
                             "changed by the game), no drop."))
    c["contract_1_4"]["private_copy"] = getattr(adapter, "_c14_copy", None)
    return c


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
    elif "alive" in p and not bool(p["alive"]):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
