"""Apply step: build the WORKING COPY of Vitrix and drop the driver beside it.

The pristine download (D:/fps-slr/games/R26588-vitrix/src) is only read. The working copy is
pristine plus the pure-Python ``vitrix_engine`` 4.2.0 package (taken from the official release
zip's bundled venv, GPL/MIT as stated upstream) plus ``vitrix/ufa_driver.py``. No game file is
edited: the driver executes singleplayer.py from memory with a few text substitutions.

    python apply.py            # create or refresh the working copy
    python apply.py --revert   # delete the working copy
"""
from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R26588-vitrix\src")
ENGINE_SRC = Path(r"D:\fps-slr\games\R26588-vitrix\dl\lin\python-env\lib\python3.10\site-packages\vitrix_engine")
WORK = Path(r"D:\fps-slr\adapters\work\R26588\game")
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
    shutil.copytree(ENGINE_SRC, WORK / "vitrix_engine", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(HERE / "driver.py", WORK / "vitrix" / "ufa_driver.py")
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
