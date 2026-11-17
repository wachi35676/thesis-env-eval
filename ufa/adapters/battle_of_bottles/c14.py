"""Contract 1.4 for Battle of Bottles (R63380, Godot 3.4.4, fix group ``contract_1_4``, off by default).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: ``KinematicBody.is_on_floor()`` of the player (Player.gd line 1
  ``extends KinematicBody``; the game itself branches on it in ``process_movement``, lines 279 to 314),
  already sent by hook/ufa_hook.gd ``_obs`` as ``on_floor``. Sampled at the step boundary (after the
  step's 8 ticks).
* ``extra.move_state.wall_contact``: ``KinematicBody.is_on_wall()`` of the player (the game reads it
  itself for fall damage, Player.gd line 279), read by the c14 hook (``hook/ufa_hook_c14.gd``, which
  extends ufa_hook.gd and only reads) as ``on_wall``. It is the engine's result of the player's last
  ``move_and_slide`` (Player.gd line 314). Same step boundary sampling.
* ``extra.move_state.on_ladder``: null. The game has no ladder.
* ``extra.objective``: one row, kind ``wave``. ``count`` is ``Map3.current_wave`` exactly as the game
  holds it (Map3.gd line 9, ``current_wave = 1``, incremented in ``_on_WaveCooldown_timeout`` line 81
  right after the wave is queued), so it is the number of the NEXT wave to start, 1 before the first
  wave; no 1 is subtracted here. ``goal`` is null: the waves never end (Map3.gd ``_process`` starts the
  cooldown again whenever no zombie is left). ``timer_s`` is ``Timer.time_left`` of Map3's
  ``WaveCooldown`` (Map3.tscn, one shot, started in ``_ready`` and ``_process``), the seconds the game
  holds before it queues the next wave, read by the c14 hook as ``wave_timer_s`` and null while the
  timer is stopped. ``progress``, ``owner`` and ``state`` are null: the game keeps no ratio and no owner,
  and its ``wave_active`` flag is set both while the cooldown runs and while a wave is fought, so it
  names no state.
* Not claimed: ``episode.outcome``. The game has no end of its own: Player.gd ``die`` (lines 332 to 350)
  shows the death screen for 3 s and respawns the player, and the waves are endless, so every episode
  end is the adapter's (``max_steps``). Zone, streak, buys and dropped_by are not claimed either (the
  game keeps no named region, no streak, no shop, no drop).
* Zoom and drop are declared False (ruling 3). The game HAS a zoom input: Player.gd lines 221 to 238 hold
  ``zoom`` to set ``target_fov`` to ZOOM_FOV 30 (SCOPE_FOV 5 with a scope gun), and line 132 lerps
  ``camera.fov`` towards it every frame; the hook already sends ``camera.fov`` as ``self.fov_deg``. That
  is a game batch item (a live fov proof under ruling 6, and a hook path to hold the input). There is no
  drop input in the game.

The c14 hook must be the game's ``UfaHook`` autoload, which project.godot names. The shared working
copy (``WORK/game``) must stay byte identical and the game runs from an ext4 mirror inside WSL, so a
group-on launch makes a PRIVATE copy ``C14_ROOT/<name>`` on D: whose project.godot differs from the
source in exactly the autoload line, adds the c14 hook beside the shared hook, and runs it from its own
mirror ``C14_MIRROR_ROOT/<name>`` through the adapter's existing ``tree`` and ``mirror`` path
(``sync_build``), never from the shared mirror. A config ``tree`` of the caller is copied the same way
(never written to), and is refused when it lies inside the shared work folder.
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
C14_ROOT = Path(r"D:\fps-slr\adapters\work-c14\R63380")
#: Their own ext4 mirrors inside WSL, never the shared mirror ``/root/ufa-work/R63380``.
C14_MIRROR_ROOT = "/root/ufa-work-c14/R63380"
#: The autoload line apply.py writes into project.godot, and the one the private copy carries.
AUTOLOAD_BASE = b'UfaHook="*res://ufa_hook.gd"'
AUTOLOAD_C14 = b'UfaHook="*res://ufa_hook_c14.gd"'
#: Files the private copy carries differently from its source (left out of the tree digest;
#: project.godot is checked separately against the source with exactly one line replaced).
C14_FILES = ("project.godot", C14_HOOK.name)

CLAIMS = {
    "extra.move_state": ("on_ground from KinematicBody.is_on_floor() (ufa_hook.gd on_floor), "
                         "wall_contact from KinematicBody.is_on_wall() (hook/ufa_hook_c14.gd on_wall), "
                         "on_ladder null (no ladder in the game). Sampled at the step boundary"),
    "extra.objective": ("one wave row: count is Map3.current_wave as the game holds it, the number of the "
                        "NEXT wave to start (1 before the first wave); goal null (endless waves); timer_s "
                        "is Map3 WaveCooldown Timer.time_left (hook/ufa_hook_c14.gd wave_timer_s), null "
                        "while the timer is stopped; progress, owner and state null"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def tree_digest(root: Path, skip: tuple[str, ...] = ()) -> dict[str, Any]:
    """sha256 over the sorted relative paths and contents of every file under ``root`` (the files
    named in ``skip`` left out), and the file count."""
    h = hashlib.sha256()
    n = 0
    for f in sorted(x for x in Path(root).rglob("*") if x.is_file()):
        rel = f.relative_to(root).as_posix()
        if rel in skip:
            continue
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(f.read_bytes()).digest())
        n += 1
    return {"sha256": h.hexdigest(), "files": n}


def private_project(src: bytes) -> bytes:
    """The private copy's project.godot: the source bytes with the one UfaHook autoload line pointed
    at the c14 hook. Refused unless the source carries that line exactly once."""
    if src.count(AUTOLOAD_BASE) != 1 or AUTOLOAD_C14 in src:
        raise RuntimeError("contract_1_4: project.godot does not carry the UfaHook autoload line exactly once")
    return src.replace(AUTOLOAD_BASE, AUTOLOAD_C14)


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def prepare(adapter: Any, shared_game: Path) -> dict[str, Any]:
    """Point a group-on launch at a private copy and its own mirror (``adapter.config`` keys ``tree``
    and ``mirror``), so the adapter's existing ``sync_build`` path runs it.

    * Source: the shared working copy ``shared_game``, or the caller's config ``tree``. A caller tree
      inside the shared work folder (``shared_game.parent``) is REFUSED; any other is only read.
    * At EVERY launch the private copy (project.godot and the c14 hook left out) is hashed against the
      source, and its project.godot is compared with the source's with exactly the autoload line
      replaced. On any difference the private copy is deleted and copied again, and the launch is
      refused if it still differs. Both hashes, whether a recopy happened, and the caller's own tree and
      mirror are recorded in ``adapter._c14_copy`` and published in
      ``capabilities()["contract_1_4"]["private_copy"]``.
    """
    cfg = adapter.config
    shared_game = Path(shared_game)
    rec: dict[str, Any] = {"shared": str(shared_game)}
    if cfg.get("tree"):
        src = Path(cfg["tree"])
        work = shared_game.parent
        if _inside(src, work):
            raise ValueError(f"contract_1_4: config tree {src} lies inside the shared work folder {work}; "
                             "copy it elsewhere first.")
        name = "tree-" + _sha(str(src.resolve()).lower().encode("utf-8"))[:12]
        rec.update(tree=str(src), caller_mirror=cfg.get("mirror"))
    else:
        src = shared_game
        name = "game"
    if not (src / "project.godot").exists():
        raise FileNotFoundError(f"contract_1_4: no project.godot under {src}")
    private = C14_ROOT / name
    want = tree_digest(src, C14_FILES)
    src_proj = (src / "project.godot").read_bytes()
    want_proj = private_project(src_proj)

    def have() -> tuple[dict[str, Any] | None, bool]:
        if not (private / "project.godot").exists():
            return None, False
        return tree_digest(private, C14_FILES), (private / "project.godot").read_bytes() == want_proj

    before, proj_ok = have()
    rec.update(source_digest=want, private_digest_before=before, recopied=False,
               source_project_sha256=_sha(src_proj), private_project_sha256=_sha(want_proj))
    if before != want or not proj_ok:
        if private.exists():
            shutil.rmtree(private)
        private.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, private)
        (private / "project.godot").write_bytes(want_proj)
        rec["recopied"] = True
        after, proj_ok = have()
        if after != want or not proj_ok:
            raise RuntimeError(f"contract_1_4: private copy {private} still differs from {src}")
    dst = private / C14_HOOK.name
    if not dst.exists() or dst.read_bytes() != C14_HOOK.read_bytes():
        dst.write_bytes(C14_HOOK.read_bytes())
    rec.update(private=str(private), private_digest=tree_digest(private, C14_FILES),
               mirror=f"{C14_MIRROR_ROOT}/{name}", hook=C14_HOOK.name,
               hook_sha256=_sha(C14_HOOK.read_bytes()))
    cfg["tree"] = str(private)
    cfg["mirror"] = rec["mirror"]
    adapter._c14_copy = rec
    return rec


def caps(c: dict[str, Any], adapter: Any = None) -> dict[str, Any]:
    c = mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                      notes=("Battle of Bottles: move_state and the wave objective only. outcome not "
                             "claimed (the game respawns the player and its waves never end, so every "
                             "end is the adapter's). No zoom declared (the game's zoom input with a live "
                             "camera fov is a game batch item), no drop in the game."))
    c["contract_1_4"]["private_copy"] = getattr(adapter, "_c14_copy", None)
    return c


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    def flag(k: str) -> bool | None:
        return bool(raw[k]) if raw.get(k) is not None else None

    obs["extra"]["move_state"] = {"on_ground": flag("on_floor"), "wall_contact": flag("on_wall"),
                                  "on_ladder": None}
    wave, ts = raw.get("wave"), raw.get("wave_timer_s")
    obs["extra"]["objective"] = [{
        "id": "wave", "kind": "wave", "progress": None,
        "timer_s": float(ts) if ts is not None else None, "owner": None, "state": None,
        "count": int(wave) if wave is not None else None, "goal": None,
    }]
    return obs
