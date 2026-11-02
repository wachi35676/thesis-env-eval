"""Apply and revert the UFA working copy for Phantom Overload (uid R55855).

apply  : copy the pristine source project (``src/PhantomOverload``, including the
         ``.godot`` import cache made by the viability stage) to
         ``D:\\fps-slr\\adapters\\work\\R55855\\game``, then add ``ufa_hook.gd`` at the
         project root. No game file is modified: the hook is an extra script passed to
         Godot with ``-s res://ufa_hook.gd`` and referenced by nothing in the game.
revert : delete the working copy (and the WSL ext4 mirror, if any).

    python -m ufa.adapters.phantom_overload.hook.apply [apply|revert|status]
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R55855-phantom-overload\src\PhantomOverload")
WORK = Path(r"D:\fps-slr\adapters\work\R55855")
GAME = WORK / "game"
HOOK_SRC = Path(__file__).resolve().parent / "ufa_hook.gd"
HOOK_DST = GAME / "ufa_hook.gd"
MIRROR = "/root/ufa-work/R55855"      # ext4 mirror for the rendered (Xvfb) screenshot run


def apply(force: bool = False) -> Path:
    if force and GAME.exists():
        shutil.rmtree(GAME)
    if not (GAME / "project.godot").exists():
        WORK.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PRISTINE, GAME, ignore=shutil.ignore_patterns(".git"), dirs_exist_ok=True)
    if not HOOK_DST.exists() or HOOK_DST.read_bytes() != HOOK_SRC.read_bytes():
        shutil.copyfile(HOOK_SRC, HOOK_DST)
    return HOOK_DST


def mirror() -> None:
    """Copy the working copy to WSL ext4 (loading over /mnt/d is very slow)."""
    subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c",
                    f"mkdir -p {MIRROR}/xdg && rsync -a --delete /mnt/d/fps-slr/adapters/work/R55855/game/ "
                    f"{MIRROR}/game/"], check=True)


def revert() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    try:
        subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", f"rm -rf {MIRROR}"],
                       check=False, timeout=60)
    except Exception:
        pass


def status() -> dict:
    h = hashlib.sha256(HOOK_DST.read_bytes()).hexdigest() if HOOK_DST.exists() else None
    return {"work": str(GAME), "game_present": (GAME / "project.godot").exists(),
            "hook_sha256": h,
            "hook_in_sync": bool(h) and HOOK_DST.read_bytes() == HOOK_SRC.read_bytes()}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        print(apply("--force" in sys.argv))
    elif cmd == "revert":
        revert()
    print(status())
