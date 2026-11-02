"""Apply and revert the UFA working copy for unfa FPS (uid R16276).

apply  : copy the pristine source tree (read only) to D:\\fps-slr\\adapters\\work\\R16276\\game,
         skipping .git, Blender sources and the stale prebuilt pack/binary, then copy the
         hook script beside it. The game files themselves are NOT modified: the hook is an
         external SceneTree main loop passed with ``-s``.
revert : delete the working copy.

    python -m ufa.adapters.fps2_unfa.hook.apply [apply|revert|status]
"""
from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R16276-fps2-unfa\src")
WORK = Path(r"D:\fps-slr\adapters\work\R16276")
GAME = WORK / "game"
HOOK_SRC = Path(__file__).resolve().parent / "ufa_hook.gd"
HOOK_DST = WORK / "ufa_hook.gd"

SKIP_DIRS = {".git"}
SKIP_SUFFIX = (".blend", ".blend1", ".blend2", ".blend3")
SKIP_NAMES = {"unfa FPS.pck", "unfa FPS.x86_64", "Game.tar.gz"}


def _ignore(dirpath: str, names: list[str]) -> list[str]:
    return [n for n in names if n in SKIP_DIRS or n in SKIP_NAMES or n.endswith(SKIP_SUFFIX)]


def apply() -> Path:
    if not (GAME / "project.godot").exists():
        WORK.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PRISTINE, GAME, ignore=_ignore, dirs_exist_ok=True)
    if not HOOK_DST.exists() or HOOK_DST.read_bytes() != HOOK_SRC.read_bytes():
        shutil.copyfile(HOOK_SRC, HOOK_DST)
    return HOOK_DST


def revert() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)


def status() -> dict:
    h = hashlib.sha256(HOOK_DST.read_bytes()).hexdigest() if HOOK_DST.exists() else None
    return {"work": str(WORK), "game_present": (GAME / "project.godot").exists(), "hook_sha256": h}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "apply"
    if cmd == "apply":
        print(apply())
    elif cmd == "revert":
        revert()
    print(status())
