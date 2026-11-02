"""Apply / revert the UFA hook for Battle of Bottles on a WORKING COPY.

The pristine clone (D:/fps-slr/games/R63380-battle-of-bottles/src) is never touched.
The working copy is made from the viability stage's imported tree (``work/``, which
already holds the ``.import`` cache produced by the official Godot 3.4.4 editor),
minus that stage's ``_viab.gd`` autoload, plus ``ufa_hook.gd`` registered as an
autoload. No game script is modified. The hook is inert unless ``UFA_PORT`` is set.

    python ufa/adapters/battle_of_bottles/hook/apply.py apply   [--force]
    python ufa/adapters/battle_of_bottles/hook/apply.py revert
    python ufa/adapters/battle_of_bottles/hook/apply.py status
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = Path(r"D:\fps-slr\games\R63380-battle-of-bottles\work")
WORK = Path(r"D:\fps-slr\adapters\work\R63380\game")
HOOK = HERE / "ufa_hook.gd"
GODOT_ROOT = "/mnt/d/fps-slr/adapters/work/R63380"
MIRROR = "/root/ufa-work/R63380"     # ext4 mirror: the game loads in seconds from here


def _wsl(script: str) -> None:
    subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], check=True)


def mirror() -> None:
    _wsl(f"mkdir -p {MIRROR}/xdg && rsync -a --delete {GODOT_ROOT}/game/ {MIRROR}/game/ "
         f"&& cp {GODOT_ROOT}/godot/Godot_v3.4.4-stable_x11.64 {MIRROR}/ "
         f"&& chmod +x {MIRROR}/Godot_v3.4.4-stable_x11.64")
    print("mirrored to", MIRROR)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def apply(force: bool = False) -> None:
    if WORK.exists() and force:
        shutil.rmtree(WORK)
    if not WORK.exists():
        shutil.copytree(SOURCE, WORK, ignore=shutil.ignore_patterns("_viab.gd", ".git"))
    proj = WORK / "project.godot"
    lines = [ln for ln in proj.read_text(encoding="utf-8").splitlines()
             if not ln.startswith("Viab=") and not ln.startswith("UfaHook=")]
    i = lines.index("[autoload]")
    j = i + 1
    while j < len(lines) and lines[j].strip() and not lines[j].startswith("["):
        j += 1
    lines.insert(j, 'UfaHook="*res://ufa_hook.gd"')
    proj.write_text("\n".join(lines) + "\n", encoding="utf-8")
    shutil.copy2(HOOK, WORK / "ufa_hook.gd")
    print("applied:", WORK, "hook sha256", _sha(WORK / "ufa_hook.gd"))
    mirror()


def revert() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    print("reverted (working copy removed):", WORK)
    _wsl(f"rm -rf {MIRROR}")


def status() -> None:
    hook = WORK / "ufa_hook.gd"
    print("working copy:", WORK, "exists" if WORK.exists() else "missing")
    if hook.exists():
        print("hook in sync:", _sha(hook) == _sha(HOOK))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    {"apply": lambda: apply("--force" in sys.argv), "revert": revert, "status": status}[cmd]()
