"""Apply step: build the WORKING COPY of Sandbox (Ursina) and drop the driver beside it.

The pristine download (D:/fps-slr/games/R26578-sandbox-ursina/src) is only read. No game
source file is edited: the driver executes main.py from memory with a few text
substitutions (see driver.py), so the working copy equals pristine plus ``ufa_driver.py``.
The copy exists because the game writes highscores/highscore.json.

    python apply.py            # create or refresh the working copy
    python apply.py --revert   # delete the working copy
"""
from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R26578-sandbox-ursina\src")
WORK = Path(r"D:\fps-slr\adapters\work\R26578\game")
HERE = Path(__file__).resolve().parent


def _rm(p: Path) -> None:
    def _w(fn, path, exc):
        os.chmod(path, stat.S_IWRITE)
        fn(path)
    shutil.rmtree(p, onerror=_w)


def apply() -> Path:
    if WORK.exists():
        _rm(WORK)
    shutil.copytree(PRISTINE, WORK, ignore=shutil.ignore_patterns(".git"))
    shutil.copy2(HERE / "driver.py", WORK / "ufa_driver.py")
    return WORK


def revert() -> None:
    if WORK.exists():
        _rm(WORK)


if __name__ == "__main__":
    if "--revert" in sys.argv:
        revert()
        print("reverted")
    else:
        print("applied", apply())
