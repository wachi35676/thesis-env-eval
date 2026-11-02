"""Create (apply) or delete (revert) the Survive The Night working copy.

    python -m ufa.adapters.survive_the_night.hook.apply_work apply|revert|status

The hook edits NO game file: it imports the game's own ``server/`` and ``shared/`` modules from the
working copy. The working copy exists so that later guarded bug patches (INJECTION.md) land there and
never in the pristine clone under ``D:\\fps-slr\\games\\R26731-survive-the-night\\src``.

The copy leaves out ``node_modules``, ``dist`` (a built client), ``.git`` and image / model binaries:
the headless simulation does not import any of them. ``status`` prints a manifest hash of the copied
``server/`` + ``shared/`` trees so a patched copy can be told from a clean one.
"""
from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R26731-survive-the-night\src")
WORK_ROOT = Path(r"D:\fps-slr\adapters\work\R26731")
WORK = WORK_ROOT / "src"
IGNORE = shutil.ignore_patterns(".git", ".claude", "node_modules", "dist", "shots", "*.png", "*.glb", "*.jpg")


def apply() -> Path:
    """Copy the pristine source into the working copy once (a no-op when it exists)."""
    if not (WORK / "server" / "game.js").exists():
        WORK_ROOT.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PRISTINE, WORK, ignore=IGNORE, dirs_exist_ok=True)
    return WORK


def revert() -> None:
    """Delete the working copy (the pristine clone is never touched)."""
    if WORK.exists():
        shutil.rmtree(WORK)


def tree_hash(root: Path, subdirs=("server", "shared")) -> str:
    h = hashlib.sha256()
    for sub in subdirs:
        for p in sorted((root / sub).rglob("*")):
            if p.is_file():
                h.update(str(p.relative_to(root)).replace("\\", "/").encode())
                h.update(p.read_bytes())
    return h.hexdigest()


def is_pristine() -> bool:
    """True when the working copy's server/ and shared/ equal the pristine clone's."""
    return (WORK / "server").exists() and tree_hash(WORK) == tree_hash(PRISTINE)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        print(apply())
    elif cmd == "revert":
        revert()
        print("reverted")
    else:
        ok = (WORK / "server" / "game.js").exists()
        print("present" if ok else "absent", WORK, "pristine-equal" if ok and is_pristine() else "")
