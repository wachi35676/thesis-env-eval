"""Apply (or revert) the Nexuiz UFA hook on a WORKING COPY. Never touches the pristine game.

    python ufa/adapters/nexuiz/hook/apply.py apply    # unpack, patch, build in WSL
    python ufa/adapters/nexuiz/hook/apply.py rebuild  # re-copy ufa_hook.c and rebuild only
    python ufa/adapters/nexuiz/hook/apply.py mirror   # copy binary and data to WSL ext4
    python ufa/adapters/nexuiz/hook/apply.py revert   # delete the working copy
    python ufa/adapters/nexuiz/hook/apply.py status

Pristine (read only):  D:/fps-slr/games/N0409-nexuiz/dl/nexuiz-252.zip
Working copy:          D:/fps-slr/adapters/work/N0409/{src,game}
Build tree:            /root/ufa-N0409-build in WSL (ext4, /mnt/d compiles far slower)

The edits are guarded by #ifdef UFA_HOOK, compiled in only by this build, and they act only
when UFA_PORT is set (ufa_armed). See ADAPTER.md.
"""
from __future__ import annotations

import io
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE_ZIP = Path(r"D:\fps-slr\games\N0409-nexuiz\dl\nexuiz-252.zip")
WORK = Path(r"D:\fps-slr\adapters\work\N0409")
ENGINE = WORK / "src" / "engine" / "darkplaces"
DATA = WORK / "game" / "data"
BUILD = "/root/ufa-N0409-build"
BINARY = WORK / "game" / "nexuiz-ufa-glx"
MIRROR = "/root/ufa-N0409-run"

G = b"#ifdef UFA_HOOK\n"
E = b"#endif\n"
EDITS = [
    ("host.c",
     b"\tHost_Init();\n\n\tcl_timer = 0;",
     b"\tHost_Init();\n\n" + G + b"\t{ extern void UFA_Init(void); UFA_Init(); }\n" + E + b"\n\tcl_timer = 0;"),
    ("host.c",
     b"\t\trealtime = Sys_DoubleTime();\n\n\t\tdeltarealtime = realtime - oldrealtime;\n",
     # realtime only times networking and edict reuse. Armed it steps by the dyadic 1/64 from a
     # whole number, so "freed one second ago" never turns on the rounding of the process's own
     # clock base. The frame budget that drives the simulation stays exactly 1/60.
     G + b"\t\t{\n\t\t\textern int ufa_armed;\n\t\t\textern void UFA_FrameBegin(void);\n"
     b"\t\t\tstatic int ufa_first = 1;\n"
     b"\t\t\tif (ufa_armed)\n\t\t\t{\n\t\t\t\tUFA_FrameBegin();\n"
     b"\t\t\t\trealtime = ufa_first ? floor(oldrealtime) + 1.0 : oldrealtime + 0.015625;\n"
     b"\t\t\t\tufa_first = 0;\n\t\t\t}\n"
     b"\t\t\telse\n\t\t\t\trealtime = Sys_DoubleTime();\n"
     b"\t\t\tdeltarealtime = ufa_armed ? 1.0 / 60.0 : realtime - oldrealtime;\n\t\t}\n#else\n"
     b"\t\trealtime = Sys_DoubleTime();\n\n\t\tdeltarealtime = realtime - oldrealtime;\n" + E),
    ("host.c",
     b"\t\t\t// send all messages to the clients\n\t\t\tSV_SendClientMessages();",
     G + b"\t\t\t{ extern void UFA_ServerFrameDone(void); UFA_ServerFrameDone(); }\n" + E +
     b"\t\t\t// send all messages to the clients\n\t\t\tSV_SendClientMessages();"),
    ("host.c",
     b"\t\t\tCL_UpdateScreen();\n\n\t\t\tif (host_speeds.integer)\n\t\t\t\ttime2",
     G + b"\t\t\t{ extern int ufa_norender; if (!ufa_norender) CL_UpdateScreen(); }\n#else\n"
     b"\t\t\tCL_UpdateScreen();\n" + E + b"\n\t\t\tif (host_speeds.integer)\n\t\t\t\ttime2"),
    # Client effects and the server share rand(). Armed, they use separate state, so what the
    # client happens to spawn can never move the server's stream.
    ("host.c",
     b"\t\tif (cls.state != ca_dedicated && (cl_timer > 0 || cls.timedemo || cl_maxfps.value < 1))\n",
     G + b"\t\t{ extern void UFA_RandClient(void); UFA_RandClient(); }\n" + E +
     b"\t\tif (cls.state != ca_dedicated && (cl_timer > 0 || cls.timedemo || cl_maxfps.value < 1))\n"),
    ("host.c",
     b"#if MEMPARANOIA\n\t\tMem_CheckSentinelsGlobal();\n#endif\n\n\t\t// if there is some time remaining",
     G + b"\t\t{ extern void UFA_RandServer(void); UFA_RandServer(); }\n" + E +
     b"#if MEMPARANOIA\n\t\tMem_CheckSentinelsGlobal();\n#endif\n\n\t\t// if there is some time remaining"),
    # PRVM_ED_CanAlloc compares edict free times (realtime) with prog->starttime: both must be
    # on the hook's clock, otherwise edict reuse, and so entity order, follows the wall clock.
    ("prvm_edict.c",
     b"\tmemset(prog,0,sizeof(prvm_prog_t));\n\tprog->starttime = Sys_DoubleTime();",
     b"\tmemset(prog,0,sizeof(prvm_prog_t));\n" + G +
     b"\t{ extern int ufa_armed; prog->starttime = ufa_armed ? realtime : Sys_DoubleTime(); }\n#else\n"
     b"\tprog->starttime = Sys_DoubleTime();\n" + E),
    ("prvm_edict.c",
     b"\tmemset(prog, 0, sizeof(prvm_prog_t));\n\tprog->starttime = Sys_DoubleTime();",
     b"\tmemset(prog, 0, sizeof(prvm_prog_t));\n" + G +
     b"\t{ extern int ufa_armed; prog->starttime = ufa_armed ? realtime : Sys_DoubleTime(); }\n#else\n"
     b"\tprog->starttime = Sys_DoubleTime();\n" + E),
    ("sv_main.c",
     b"\t// to prevent network timeouts\n\trealtime = Sys_DoubleTime();",
     b"\t// to prevent network timeouts\n" + G +
     b"\t{ extern int ufa_armed; if (!ufa_armed) realtime = Sys_DoubleTime(); }\n#else\n"
     b"\trealtime = Sys_DoubleTime();\n" + E),
]

MAKE = r"""set -e
mkdir -p {build}
cp -ru {src}/. {build}/
cp {src}/ufa_hook.c {build}/ufa_hook.c
cd {build}
grep -q ufa_hook.o makefile.inc || sed -i 's/^OBJ_COMMON= *\\$/OBJ_COMMON= ufa_hook.o \\/' makefile.inc
make -j6 cl-release DP_MAKE_TARGET=linux DP_FS_BASEDIR= \
  CFLAGS_EXTRA="-DUFA_HOOK -w -fcommon -std=gnu89" 2>&1 | tail -15
cp darkplaces-glx {bin}
ls -l {bin}
"""


def wsl_path(p: Path) -> str:
    s = str(p)
    return "/mnt/" + s[0].lower() + s[2:].replace("\\", "/")


def unpack() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(PRISTINE_ZIP) as z:
        for n in z.namelist():
            if n.startswith("Nexuiz/data/") and n.endswith(".pk3") and not (DATA / Path(n).name).exists():
                with z.open(n) as r, open(DATA / Path(n).name, "wb") as w:
                    shutil.copyfileobj(r, w)
        for inner, sub in (("Nexuiz/sources/enginesource20091001.zip", "engine"),
                           ("Nexuiz/sources/gamesource20091001.zip", "game")):
            dest = WORK / "src" / sub
            if dest.exists():
                shutil.rmtree(dest)
            with zipfile.ZipFile(io.BytesIO(z.read(inner))) as zz:
                zz.extractall(dest)


def patch() -> None:
    for rel, old, new in EDITS:
        p = ENGINE / rel
        b = p.read_bytes().replace(b"\r\n", b"\n")
        if old not in b:
            raise SystemExit(f"patch anchor not found in {rel}: {old[:40]!r}")
        p.write_bytes(b.replace(old, new, 1))


def build() -> None:
    shutil.copy2(HERE / "ufa_hook.c", ENGINE / "ufa_hook.c")
    script = MAKE.format(build=BUILD, src=wsl_path(ENGINE), bin=wsl_path(BINARY)).replace("\r\n", "\n")
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script],
                       capture_output=True, text=True, timeout=1500)
    print(r.stdout[-3500:], r.stderr[-1500:])
    if r.returncode != 0 or not BINARY.exists():
        raise SystemExit("build failed")


def mirror() -> None:
    src = wsl_path(WORK / "game")
    script = (f"set -e; mkdir -p {MIRROR}; cp -ru {src}/data {MIRROR}/; "
              f"cp {src}/nexuiz-ufa-glx {MIRROR}/; chmod +x {MIRROR}/nexuiz-ufa-glx; du -sh {MIRROR}")
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script],
                       capture_output=True, text=True, timeout=900)
    print(r.stdout, r.stderr)
    if r.returncode != 0:
        raise SystemExit("mirror failed")


def apply() -> None:
    unpack()
    patch()
    build()
    mirror()


def revert() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "rm", "-rf", BUILD, MIRROR])
    print("removed", WORK, BUILD, MIRROR)


def status() -> None:
    print({"work": WORK.exists(), "binary": BINARY.exists(), "data": DATA.exists()})


if __name__ == "__main__":
    {"apply": apply, "rebuild": build, "mirror": mirror, "revert": revert, "status": status}[sys.argv[1] if len(sys.argv) > 1 else "status"]()
