"""Apply (or revert) the AudioQuake UFA hook on a WORKING COPY. Never touches the pristine game.

    python ufa/adapters/audioquake/hook/apply.py apply    # copy source + data, patch, build in WSL
    python ufa/adapters/audioquake/hook/apply.py revert   # delete the working copy
    python ufa/adapters/audioquake/hook/apply.py status

Pristine (read only):  D:/fps-slr/games/R00305-audioquake/src/giants/zq-repo/zquake  (ZQuake source)
                       D:/fps-slr/games/R00305-audioquake/game/data                  (AudioQuake data)
Working copy:          D:/fps-slr/adapters/work/R00305/{zquake,data}

The patch is a set of guarded edits (all under #ifdef UFA_HOOK, compiled in only by this build):
  * source/sys_linux.c  main(): after Host_Init, if UFA_PORT is set run UFA_Main() (lockstep TCP server)
  * source/cl_main.c    CL_Frame(): skip SCR_UpdateScreen while ufa_norender (0 when disarmed);
                        the extratime accumulator becomes a global the hook resets per episode
  * source/cl_input.c   extramsec and pps_balance accumulators become globals (same reason)
  * Makefile            link source/ufa_hook.c into zquake-glx; `override CFLAGS += -DUFA_HOOK`
With UFA_PORT unset the binary runs the stock real-time loop (ufa_norender stays 0).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE_SRC = Path(r"D:\fps-slr\games\R00305-audioquake\src\giants\zq-repo\zquake")
PRISTINE_DATA = Path(r"D:\fps-slr\games\R00305-audioquake\game\data")
WORK = Path(r"D:\fps-slr\adapters\work\R00305")
WORK_SRC = WORK / "zquake"
WORK_DATA = WORK / "data"
BINARY = WORK_SRC / "release-x86_64" / "zquake-glx"

EDITS = [
    ("source/sys_linux.c",
     b"\tHost_Init (argc, argv, 16*1024*1024);",
     b"\tHost_Init (argc, argv, 16*1024*1024);\n\n#ifdef UFA_HOOK\n"
     b"\t{\t/* UFA T1 hook: armed only when UFA_PORT is set, otherwise a no-op */\n"
     b"\t\textern qbool UFA_Active (void);\n\t\textern void UFA_Main (void);\n"
     b"\t\tif (UFA_Active ()) {\n\t\t\tUFA_Main ();\n\t\t\treturn 0;\n\t\t}\n\t}\n#endif"),
    ("source/cl_main.c",
     b"\tSCR_RunConsole ();\r\n\tSCR_UpdateScreen ();",
     b"\tSCR_RunConsole ();\r\n#ifdef UFA_HOOK\n"
     b"\t{\t/* UFA T1 hook: skip drawing in lockstep mode; ufa_norender is 0 when disarmed */\n"
     b"\t\textern qbool ufa_norender;\n\t\tif (!ufa_norender)\n\t\t\tSCR_UpdateScreen ();\n\t}\n"
     b"#else\n\tSCR_UpdateScreen ();\n#endif"),
    ("Makefile",
     b"GLQWCL_X11_OBJS\t\t\t = \\\r\n\t\t$(BUILD_DIR)/glclient/vid_glx.o\r\n",
     b"GLQWCL_X11_OBJS\t\t\t = \\\r\n\t\t$(BUILD_DIR)/glclient/vid_glx.o \\\r\n"
     b"\t\t$(BUILD_DIR)/glclient/ufa_hook.o\r\n\r\n"
     b"$(BUILD_DIR)/glclient/ufa_hook.o : $(CLIENT_DIR)/ufa_hook.c\r\n\t$(DO_GL_CC)\r\n"),
    # Determinism: the client's frame-time accumulators are function statics that carry a
    # fractional phase from one episode to the next. When armed they are globals the hook
    # zeroes on reset; disarmed builds keep the stock statics.
    ("source/cl_input.c",
     b"\tstatic double\textramsec = 0;",
     b"#ifdef UFA_HOOK\n\textern double ufa_extramsec;\n#define extramsec ufa_extramsec\n#else\n"
     b"\tstatic double\textramsec = 0;\n#endif"),
    ("source/cl_input.c",
     b"\tstatic float\tpps_balance = 0;",
     b"#ifdef UFA_HOOK\n\textern float ufa_pps_balance;\n#define pps_balance ufa_pps_balance\n#else\n"
     b"\tstatic float\tpps_balance = 0;\n#endif"),
    ("source/cl_main.c",
     b"\tstatic double\textratime = 0.001;",
     b"#ifdef UFA_HOOK\n\textern double ufa_extratime;\n#define extratime ufa_extratime\n#else\n"
     b"\tstatic double\textratime = 0.001;\n#endif"),
]

MAKE = ('cd {src} && make -j8 gl_release BASE_GL_LDFLAGS="-lGL -lX11 -lXext -lXxf86vm" '
        'EXTRA_CFLAGS= CFLAGS_EXTRA= 2>&1 | tail -5')


def wsl_path(p: Path) -> str:
    s = str(p)
    return "/mnt/" + s[0].lower() + s[2:].replace("\\", "/")


def apply() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    if WORK_SRC.exists():
        shutil.rmtree(WORK_SRC)
    shutil.copytree(PRISTINE_SRC, WORK_SRC)
    if not WORK_DATA.exists():
        shutil.copytree(PRISTINE_DATA, WORK_DATA,
                        ignore=shutil.ignore_patterns("quake*.tga", "qcshot.cfg"))
    for rel, old, new in EDITS:
        p = WORK_SRC / rel
        b = p.read_bytes()
        if old not in b:
            raise SystemExit(f"patch anchor not found in {rel}")
        p.write_bytes(b.replace(old, new, 1))
    shutil.copy2(HERE / "ufa_hook.c", WORK_SRC / "source" / "ufa_hook.c")
    # UFA_HOOK is only defined for this build: append it to CFLAGS through the Makefile var
    mk = WORK_SRC / "Makefile"
    b = mk.read_bytes()
    # `override` is required: the gl_release target re-invokes make with CFLAGS on its command
    # line, which silently discards a plain `CFLAGS +=` and compiles the guarded edits out.
    b = b.replace(b"\r\n# linker flags", b"\r\noverride CFLAGS += -DUFA_HOOK\r\n\r\n# linker flags", 1)
    mk.write_bytes(b)
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c",
                        MAKE.format(src=wsl_path(WORK_SRC))], capture_output=True, text=True,
                       timeout=900)
    print(r.stdout[-2000:], r.stderr[-2000:])
    if not BINARY.exists():
        raise SystemExit("build failed")
    print("built", BINARY)


def revert() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    print("removed", WORK)


def status() -> None:
    print({"work": WORK.exists(), "binary": BINARY.exists(), "data": WORK_DATA.exists()})


if __name__ == "__main__":
    {"apply": apply, "revert": revert, "status": status}[sys.argv[1] if len(sys.argv) > 1 else "status"]()
