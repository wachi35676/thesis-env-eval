"""Create (apply) or delete (revert) the Arena working copy.

    python -m ufa.adapters.arena.hook.apply_work apply|revert|status

The hook edits NO game file: it imports the game's own modules from the working
copy and resolves two browser-only imports through hook/loader.mjs. The working
copy exists so that later guarded bug patches (INJECTION.md) land there and never
in the pristine clone under D:\\fps-slr\\games\\R38791-arena\\src.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R38791-arena\src")
WORK_ROOT = Path(r"D:\fps-slr\adapters\work\R38791")
WORK = WORK_ROOT / "src"
IGNORE = shutil.ignore_patterns(".git", ".claude")


def apply() -> Path:
    """Copy the pristine source (with its node_modules) into the working copy once."""
    if not (WORK / "server" / "room.js").exists():
        WORK_ROOT.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PRISTINE, WORK, ignore=IGNORE, dirs_exist_ok=True)
    return WORK


def revert() -> None:
    """Delete the working copy (the pristine clone is never touched)."""
    if WORK.exists():
        shutil.rmtree(WORK)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        print(apply())
    elif cmd == "revert":
        revert()
        print("reverted")
    else:
        print("present" if (WORK / "server" / "room.js").exists() else "absent", WORK)
