"""Apply and revert the irr_chung hook on a WORKING COPY.

    python apply.py apply    copy the pristine game, install the proxy DLL
    python apply.py revert   delete the working copy

The pristine folder under D:\\fps-slr\\games is only ever read.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R61954-irr-chung\bin\irr_chung")
WORK = Path(r"D:\fps-slr\adapters\work\R61954")
GAME = WORK / "game"
BUILD = WORK / "build"
HERE = Path(__file__).resolve().parent

#: 1-based ini line of the weapon flag. The shipped save has the weapon put away
#: (0), so a body could not fire until it pressed W; viewmouse (line 8) is already 1.
WEAPON_LINE = 7


def _wsl(p: Path) -> str:
    s = str(p).replace("\\", "/")
    return f"/mnt/{s[0].lower()}{s[2:]}"


def build() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    subprocess.run(["wsl.exe", "-d", "Ubuntu", "--", "bash", _wsl(HERE / "build.sh"),
                    _wsl(PRISTINE / "my_irr_wrapper.dll"), _wsl(BUILD)], check=True)


def canonical_ini() -> bytes:
    """The shipped ini with the weapon drawn. It is also the save game, so it is
    restored before every launch."""
    lines = (PRISTINE / "irr_chung.ini").read_bytes().split(b"\n")
    lines[WEAPON_LINE - 1] = b" 1"
    return b"\n".join(lines)


def apply() -> Path:
    if not (GAME / "my_irr_wrapper_orig.dll").exists():
        shutil.copytree(PRISTINE, GAME, dirs_exist_ok=True)
        shutil.move(GAME / "my_irr_wrapper.dll", GAME / "my_irr_wrapper_orig.dll")
    if not (BUILD / "my_irr_wrapper.dll").exists():
        build()
    shutil.copy2(BUILD / "my_irr_wrapper.dll", GAME / "my_irr_wrapper.dll")
    (GAME / "irr_chung.ini").write_bytes(canonical_ini())
    return GAME


def revert() -> None:
    if GAME.exists():
        shutil.rmtree(GAME)


if __name__ == "__main__":
    if sys.argv[1:] == ["revert"]:
        revert()
    else:
        print(apply())
