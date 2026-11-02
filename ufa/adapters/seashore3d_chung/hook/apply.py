"""Apply and revert the seashore3d_chung hook on a WORKING COPY.

    python apply.py apply    copy the pristine game, install the proxy DLL
    python apply.py revert   delete the working copy

The pristine folder under D:\\fps-slr\\games is only ever read.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R62067-seashore3d-chung\bin\seashore3D_chung")
WORK = Path(r"D:\fps-slr\adapters\work\R62067")
GAME = WORK / "game"
BUILD = WORK / "build"
HERE = Path(__file__).resolve().parent
#: hook.c reads the exe's globals at fixed addresses, so the exe is pinned.
EXE_SHA256 = "f453bf40fe7456074635f007540b7347f15daea1694d28e7128830ab78d2d160"

#: 1-based ini lines. The dino mode is the shipped "dino" entry of the game's own
#: selector, saved as igirl=8. "half" (ttest=1) is the shipped option that loads
#: 60 sea frames instead of 97. Neither adds anything to the game.
IGIRL_LINE = 8
TTEST_LINE = 21


def _wsl(p: Path) -> str:
    s = str(p).replace("\\", "/")
    return f"/mnt/{s[0].lower()}{s[2:]}"


def build() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    subprocess.run(["wsl.exe", "-d", "Ubuntu", "--", "bash", _wsl(HERE / "build.sh"),
                    _wsl(PRISTINE / "loadobj_chung.dll"), _wsl(BUILD)], check=True)


def canonical_ini() -> bytes:
    """The shipped ini with the dino mode selected. It is also the save file, so it
    is restored before every launch."""
    lines = (PRISTINE / "seashore3D_chung.ini").read_bytes().split(b"\n")
    for no, val in ((IGIRL_LINE, b" 8"), (TTEST_LINE, b" 1")):
        lines[no - 1] = val + (b"\r" if lines[no - 1].endswith(b"\r") else b"")
    return b"\n".join(lines)


def apply(rebuild: bool = False) -> Path:
    have = hashlib.sha256((PRISTINE / "seashore3D_chung.exe").read_bytes()).hexdigest()
    if have != EXE_SHA256:
        raise RuntimeError(f"seashore3D_chung.exe hash {have} is not the pinned one")
    if not (GAME / "loadobj_chung_orig.dll").exists():
        shutil.copytree(PRISTINE, GAME, dirs_exist_ok=True)
        shutil.move(GAME / "loadobj_chung.dll", GAME / "loadobj_chung_orig.dll")
    if rebuild or not (BUILD / "loadobj_chung.dll").exists():
        build()
    shutil.copy2(BUILD / "loadobj_chung.dll", GAME / "loadobj_chung.dll")
    (GAME / "seashore3D_chung.ini").write_bytes(canonical_ini())
    return GAME


def revert() -> None:
    if GAME.exists():
        shutil.rmtree(GAME)


if __name__ == "__main__":
    if sys.argv[1:] == ["revert"]:
        revert()
    else:
        print(apply(rebuild="--rebuild" in sys.argv[1:]))
