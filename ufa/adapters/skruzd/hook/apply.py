"""Apply and revert the skruzd hook on a WORKING COPY.

    python apply.py apply    copy the pristine game, patch the copy, build the hook
    python apply.py revert   delete the working copy

The pristine folder under D:\\fps-slr\\games is only ever read. Three things differ in the
copy:
  * skruzd.exe imports SHELUFA.DLL in place of SHELL32.DLL, a name of the same length;
  * skruzd.exe is marked as a GUI program, so it never opens a console window;
  * data/config/sound.cfg selects the shipped null sound driver, so nothing plays.
Without UFA_HOOK_PORT in the environment the DLL only forwards the three shell calls.
"""
from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R63117-skruzd\bin\skruzd_1.0")
WORK = Path(r"D:\fps-slr\adapters\work\R63117")
GAME = WORK / "game"
BUILD = WORK / "build"
HERE = Path(__file__).resolve().parent
SKIP = {"src"}


def _wsl(p: Path) -> str:
    s = str(p).replace("\\", "/")
    return f"/mnt/{s[0].lower()}{s[2:]}"


def build() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    subprocess.run(["wsl.exe", "-d", "Ubuntu", "--", "bash", _wsl(HERE / "build.sh"), _wsl(BUILD)],
                   check=True)


def patch_exe(src: Path, dst: Path) -> None:
    d = bytearray(src.read_bytes())
    i = d.find(b"SHELL32.DLL\0")
    if i < 0:
        raise RuntimeError("SHELL32.DLL import name not found")
    d[i:i + 11] = b"SHELUFA.DLL"
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    subsystem = pe + 24 + 68
    if struct.unpack_from("<H", d, subsystem)[0] != 3:
        raise RuntimeError("unexpected subsystem")
    struct.pack_into("<H", d, subsystem, 2)
    dst.write_bytes(d)


def apply(rebuild: bool = False) -> Path:
    if not (GAME / "skruzd.exe").exists():
        shutil.copytree(PRISTINE, GAME, dirs_exist_ok=True,
                        ignore=lambda d, names: [n for n in names if n in SKIP])
        patch_exe(PRISTINE / "skruzd.exe", GAME / "skruzd.exe")
        cfg = (PRISTINE / "data" / "config" / "sound.cfg").read_text(encoding="latin-1")
        cfg += "\nSndSys.Driver = crystalspace.sndsys.software.driver.null\n"
        (GAME / "data" / "config" / "sound.cfg").write_text(cfg, encoding="latin-1")
    if rebuild or not (BUILD / "SHELUFA.DLL").exists():
        build()
    shutil.copy2(BUILD / "SHELUFA.DLL", GAME / "SHELUFA.DLL")
    return GAME


def revert() -> None:
    if GAME.exists():
        shutil.rmtree(GAME)
    if BUILD.exists():
        shutil.rmtree(BUILD)


if __name__ == "__main__":
    if sys.argv[1:] == ["revert"]:
        revert()
    else:
        print(apply(rebuild=sys.argv[1:] == ["rebuild"]))
