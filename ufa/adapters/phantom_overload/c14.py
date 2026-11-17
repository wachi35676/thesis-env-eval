"""Contract 1.4 for Phantom Overload (uid R55855, fix group ``contract_1_4``, off by default).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: ``CharacterBody3D.is_on_floor()`` of the player, already sent by
  hook/ufa_hook.gd as ``player.on_floor``. Sampled at the step boundary (after the step's 8 ticks).
* ``extra.move_state.wall_contact``: ``CharacterBody3D.is_on_wall()`` of the player, read by the c14
  hook (``hook/ufa_hook_c14.gd``, which extends ufa_hook.gd and only reads). It is the engine's result
  of the player's ``move_and_slide`` (Player.gd line 149). Same step boundary sampling.
* ``extra.move_state.on_ladder``: null. The game has no ladder.
* ``episode.outcome``: "lost" when the game itself kills the player: Player.gd ``die()`` (lines 199 to
  219) sets ``dead``, then ``start_rapture`` (lines 221 to 227) starts a timer whose timeout calls
  Main.gd ``show_death_screen()`` (lines 97 to 104, the "Dead" screen). The hook sends ``player.dead``. Every
  other end is "unknown": the game is an endless survival run with NO victory state, and
  ``fell_out_of_world`` and ``max_steps`` are the adapter's own ends (ruling 2).
* Not claimed: zone, objective, streak, buys, dropped_by (the game has none of them). Zoom and drop
  are declared False: the camera fov is set only from ``Globals.fov`` (Player.gd lines 234 to 235),
  which only the settings menu slider changes (Main.gd line 50), so it is constant within a run and
  the game has no zoom or aim input; there is no drop input.

The c14 hook needs the extra script in the game folder Godot runs from (``-s res://...``). To keep the
SHARED working copy (``hook.apply.GAME``) byte identical, a headless group-on launch runs from a
private copy ``C14_ROOT/game`` made from it (or, with config ``tree``, from that tree in place, refused
when it lies inside the shared work folder). A RENDER launch (the Xvfb screenshot path, which plays
from the WSL mirror of the shared copy) does not use the c14 hook at all: ``wall_contact`` is then null
and ``private_copy`` records why.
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
GROUP = "contract_1_4"
#: Private copies for group-on launches, OUTSIDE the shared work folder, so no tree another job
#: hashes or plays from gains or changes a file.
C14_ROOT = Path(r"D:\fps-slr\adapters\work-c14\R55855")

CLAIMS = {
    "extra.move_state": ("on_ground from CharacterBody3D.is_on_floor() (ufa_hook.gd player.on_floor), "
                         "wall_contact from CharacterBody3D.is_on_wall() (hook/ufa_hook_c14.gd; null on "
                         "the render path), on_ladder null (no ladder in the game). Sampled at the step "
                         "boundary"),
    "episode.outcome": ("lost when Player.gd die() sets dead (its own death screen, Main.gd "
                        "show_death_screen), unknown at every other end (endless run, no victory state)"),
}

#: The hook file a group-on game folder carries beyond the shared copy (left out of its digest).
C14_FILES = (C14_HOOK.name,)


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def _sync(src: Path, dst: Path) -> None:
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        dst.write_bytes(src.read_bytes())


def tree_digest(root: Path, skip: tuple[str, ...] = ()) -> dict[str, Any]:
    """sha256 over the sorted relative paths and contents of every file under ``root`` (the c14 hook
    file named in ``skip`` left out), and the file count."""
    h = hashlib.sha256()
    n = 0
    for f in sorted(x for x in Path(root).rglob("*") if x.is_file()):
        rel = f.relative_to(root).as_posix()
        if rel in skip:
            continue
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(f.read_bytes()).digest())
        n += 1
    return {"sha256": h.hexdigest(), "files": n}


def prepare(adapter: Any, game_dir: Path, hook_script: str, shared_game: Path) -> tuple[Path, str]:
    """The game folder and the ``-s`` script for a headless group-on launch.

    * Default launch (``game_dir`` is the shared working copy): run from the private copy
      ``C14_ROOT/game``. At EVERY launch the private copy (the c14 hook left out) is hashed against the
      shared copy. When they differ the private copy is deleted and copied again, and the launch is
      refused if they still differ. Both hashes (and whether a recopy happened) are recorded in
      ``adapter._c14_copy`` and published in ``capabilities()["contract_1_4"]["private_copy"]``.
    * Config ``tree`` (a private game copy of the caller): the c14 hook is added in place, but a tree
      inside the shared work folder (``hook.apply.WORK``: the shared copy and any tree other jobs hash
      or play from) is REFUSED, so no such tree ever gains a file.
    """
    shared_game = Path(shared_game)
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
            raise ValueError(f"contract_1_4: config tree {gd} lies inside the shared work folder {work}; "
                             "the c14 hook would add a file to a tree other jobs use. Copy it elsewhere.")
        rec.update(tree=str(gd), in_place=True)
    _sync(C14_HOOK, gd / C14_HOOK.name)
    rec["base_script"] = hook_script
    rec["hook"] = C14_HOOK.name
    rec["hook_sha256"] = hashlib.sha256(C14_HOOK.read_bytes()).hexdigest()
    adapter._c14_copy = rec
    return gd, "res://" + C14_HOOK.name


def render_record(adapter: Any) -> None:
    """A render launch plays from the WSL mirror of the shared copy with the base hook only."""
    adapter._c14_copy = {"render": True, "hook": None,
                         "note": "render path: base hook from the shared copy's mirror, wall_contact null"}


def caps(c: dict[str, Any], adapter: Any = None) -> dict[str, Any]:
    c = mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                      notes=("Phantom Overload: move_state and outcome only. No zoom (the fov is the "
                             "settings value, constant within a run, no zoom input), no drop."))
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
    elif bool(p.get("dead")):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
