"""Apply (or revert) the LibreQuake UFA hook on a WORKING COPY. Never touches the pristine game.

    python ufa/adapters/librequake/hook/apply.py apply    # clone Ironwail, patch, build, copy data
    python ufa/adapters/librequake/hook/apply.py revert   # delete the working copy
    python ufa/adapters/librequake/hook/apply.py status

Pristine (read only):  D:/fps-slr/games/R00045-librequake/game/full/id1/pak{0,1}.pak
Working copy:          D:/fps-slr/adapters/work/R00045/{ironwail,data}

The engine is Ironwail, the one the viability stage ran, built for Linux from its own
source at a pinned commit because the viability stage used the win64 binary and this
adapter runs under Xvfb in WSL. Every edit sits under #ifdef UFA_HOOK:
  * Quake/main_sdl.c  after Host_Init, if UFA_PORT is set run UFA_Main() (lockstep TCP server)
  * Quake/host.c      skip SCR_UpdateScreen while ufa_norender (0 when disarmed)
  * Quake/cl_tent.c   when armed, skip the per-frame srand(cl.time) so the reset seed governs
                      the rand() stream that QuakeC random() and monster moves read
  * Quake/pr_exec.c   at a QuakeC call, tap the T_Damage function for attacker attribution
  * Quake/Makefile    add ufa_hook.o and -DUFA_HOOK
With UFA_PORT unset the binary runs the stock real-time loop.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE_ID1 = Path(r"D:\fps-slr\games\R00045-librequake\game\full\id1")
WORK = Path(r"D:\fps-slr\adapters\work\R00045")
WORK_SRC = WORK / "ironwail"
WORK_DATA = WORK / "data"
BINARY = WORK_SRC / "Quake" / "ironwail"
REPO = "https://github.com/andrei-drexler/ironwail.git"
COMMIT = "08d578136ff43d7d1ef38e636dfbfd3e844be7cd"

EDITS = [
    ("Quake/main_sdl.c",
     b"\tHost_Init();\n",
     b"\tHost_Init();\n\n#ifdef UFA_HOOK\n"
     b"\t{\t/* UFA T1 hook: armed only when UFA_PORT is set, otherwise a no-op */\n"
     b"\t\textern qboolean UFA_Active (void);\n\t\textern void UFA_Main (void);\n"
     b"\t\tif (UFA_Active ()) {\n\t\t\tUFA_Main ();\n\t\t\treturn 0;\n\t\t}\n\t}\n#endif\n"),
    ("Quake/host.c",
     b"\tSCR_UpdateScreen ();\n\n\tCL_RunParticles ();",
     b"#ifdef UFA_HOOK\n\t{\t/* UFA T1 hook: skip drawing in lockstep mode; 0 when disarmed */\n"
     b"\t\textern qboolean ufa_norender;\n\t\tif (!ufa_norender)\n\t\t\tSCR_UpdateScreen ();\n\t}\n"
     b"#else\n\tSCR_UpdateScreen ();\n#endif\n\n\tCL_RunParticles ();"),
    ("Quake/cl_tent.c",
     b"\tsrand ((int) (cl.time * 1000)); //johnfitz -- freeze beams when paused\n",
     b"#ifdef UFA_HOOK\n\t{\t/* UFA T1 hook: the reset seed governs rand() when armed */\n"
     b"\t\textern qboolean UFA_Active (void);\n\t\tif (!UFA_Active ())\n"
     b"\t\t\tsrand ((int) (cl.time * 1000));\n\t}\n"
     b"#else\n\tsrand ((int) (cl.time * 1000)); //johnfitz -- freeze beams when paused\n#endif\n"),
    ("Quake/pr_exec.c",
     b"\t\tnewf = &qcvm->functions[OPA->function];\n\t\tif (newf->first_statement < 0)\n",
     b"\t\tnewf = &qcvm->functions[OPA->function];\n#ifdef UFA_HOOK\n"
     b"\t\t{\t/* UFA T1 hook: attribution tap; ufa_tdamage_fn is NULL when disarmed */\n"
     b"\t\t\textern dfunction_t *ufa_tdamage_fn;\n\t\t\textern void UFA_OnTDamage (void);\n"
     b"\t\t\tif (newf == ufa_tdamage_fn)\n\t\t\t\tUFA_OnTDamage ();\n\t\t}\n#endif\n"
     b"\t\tif (newf->first_statement < 0)\n"),
    ("Quake/Makefile",
     b"SYSOBJ_MAIN= main_sdl.o\n",
     b"SYSOBJ_MAIN= main_sdl.o ufa_hook.o\nCFLAGS += -DUFA_HOOK\n"),
]

MAKE = ("cd {src}/Quake && make -j4 USE_CURL=0 USE_CODEC_MP3=0 USE_CODEC_VORBIS=0 "
        "DO_USERDIRS=0 2>&1 | tail -15")


def wsl_path(p: Path) -> str:
    s = str(p)
    return "/mnt/" + s[0].lower() + s[2:].replace("\\", "/")


def wsl(script: str, timeout: float = 1500) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--", "bash", "-lc", script],
                       capture_output=True, text=True, timeout=timeout)
    return (r.stdout or "") + (r.stderr or "")


def apply() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    src = wsl_path(WORK_SRC)
    if not WORK_SRC.exists():
        print(wsl(f"git clone {REPO} {src} && git -C {src} checkout -q {COMMIT}"))
    for rel, old, new in EDITS:
        f = WORK_SRC / rel
        data = f.read_bytes()
        if new in data:
            continue
        if old not in data:
            old = old.replace(b"\n", b"\r\n")
            new = new.replace(b"\n", b"\r\n")
        if data.count(old) != 1:
            raise SystemExit(f"edit target not unique or missing in {rel}: {old[:50]!r}")
        f.write_bytes(data.replace(old, new))
    shutil.copy2(HERE / "ufa_hook.c", WORK_SRC / "Quake" / "ufa_hook.c")
    print(wsl(MAKE.format(src=src)))
    (WORK_DATA / "id1").mkdir(parents=True, exist_ok=True)
    for name in ("pak0.pak", "pak1.pak"):
        dst = WORK_DATA / "id1" / name
        if not dst.exists():
            shutil.copy2(PRISTINE_ID1 / name, dst)
    print("binary:", BINARY, BINARY.exists())


def revert() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    print("removed", WORK)


def status() -> None:
    print("binary", BINARY, BINARY.exists())
    print("data", WORK_DATA, (WORK_DATA / "id1" / "pak0.pak").exists())


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    {"apply": apply, "revert": revert, "status": status}[cmd]()
