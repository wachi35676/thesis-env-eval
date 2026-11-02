"""Set up (or remove) the NZ:P UFA working copy. Never touches any pristine or frozen tree.

    python ufa/adapters/nazi_zombies_portable/hook/apply.py apply
    python ufa/adapters/nazi_zombies_portable/hook/apply.py revert
    python ufa/adapters/nazi_zombies_portable/hook/apply.py status

The T1 hook is the guarded lockstep bridge the project already built and proved for NZ:P
(`bridges/nzp/`, FTEQW f937b9d, patch `hook/fteqw-f937b9d-nzp-bridge-hl2.patch`, a copy of the frozen
file). No new engine patch is written here: this script only COPIES, read only, from

    /root/nzp-build/bridge-bin/fteqw-sv64.bridge-hl2  bridge server (dedicated, -DNZP_BRIDGE)
    /root/nzp-build/fteqw/engine/release/fteqw64      stock client, built unpatched from the same
                                                      FTEQW commit, used only for the screenshot
    D:/thesis-archive/wave-survival/nzp/game/nzp      NZ:P data pack plus progs built from QuakeC
                                                      6ed6305 (pristine: no armed variant is copied)

into the working copy D:/fps-slr/adapters/work/N0305/{bin,game}.

To rebuild the bridge from source instead of copying: `runtime/nzp/build_bridge_hl2.sh bridge`
in the repository (see bridges/nzp/HARNESS.md).
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

WORK = Path(r"D:\fps-slr\adapters\work\N0305")
GAME_SRC = Path(r"D:\thesis-archive\wave-survival\nzp\game")
BIN_SRC = {"fteqw-sv64.bridge": "/root/nzp-build/bridge-bin/fteqw-sv64.bridge-hl2",
           "fteqw64": "/root/nzp-build/fteqw/engine/release/fteqw64"}


def wsl(cmd: str) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", cmd],
                       capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise RuntimeError(f"wsl failed: {cmd}\n{r.stdout}\n{r.stderr}")
    return r.stdout


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def apply() -> None:
    (WORK / "bin").mkdir(parents=True, exist_ok=True)
    for name, src in BIN_SRC.items():
        wsl(f"cp -f {src} /mnt/d/fps-slr/adapters/work/N0305/bin/{name} && "
            f"chmod +x /mnt/d/fps-slr/adapters/work/N0305/bin/{name}")
    (WORK / "game").mkdir(exist_ok=True)
    shutil.copy2(GAME_SRC / "nzp.fmf", WORK / "game" / "nzp.fmf")
    if not (WORK / "game" / "nzp" / "qwprogs.dat").exists():
        shutil.copytree(GAME_SRC / "nzp", WORK / "game" / "nzp", dirs_exist_ok=True)
    status()


def revert() -> None:
    for d in ("bin", "game"):
        shutil.rmtree(WORK / d, ignore_errors=True)
    print("removed", WORK / "bin", WORK / "game")


def status() -> None:
    for p in (WORK / "bin" / "fteqw-sv64.bridge", WORK / "bin" / "fteqw64",
              WORK / "game" / "nzp" / "qwprogs.dat", WORK / "game" / "nzp" / "csprogs.dat"):
        print(p, sha(p) if p.exists() else "MISSING")


if __name__ == "__main__":
    {"apply": apply, "revert": revert, "status": status}[sys.argv[1] if len(sys.argv) > 1 else "status"]()
