"""Apply (or revert) the ChaosEsque Anthology UFA hook on a WORKING COPY. Never touches the pristine game.

    python ufa/adapters/chaosesque_anthology/hook/apply.py apply    # unpack, patch, build in WSL
    python ufa/adapters/chaosesque_anthology/hook/apply.py rebuild  # re-copy ufa_hook.c and rebuild only
    python ufa/adapters/chaosesque_anthology/hook/apply.py repatch  # apply any missing edit, then rebuild
    python ufa/adapters/chaosesque_anthology/hook/apply.py revert   # delete the working copy and the WSL mirror
    python ufa/adapters/chaosesque_anthology/hook/apply.py status

Pristine (read only):  D:/fps-slr/games/R61943-chaosesque/dl/iso_subset (files range-read from the release ISO)
Working copy:          D:/fps-slr/adapters/work/R61943/src (patched engine source, the hook binary)
WSL mirror:            /root/ufa-R61943/{build,game} (ext4: the pk3s load slowly from /mnt/d)

The edits are guarded by #ifdef UFA_HOOK, compiled in only by this build, and they act only
when UFA_PORT is set (ufa_armed). See ADAPTER.md.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ISO = Path(r"D:\fps-slr\games\R61943-chaosesque\dl\iso_subset")
PRISTINE_ZIP = ISO / "darkplaces-AESCrypto-linux.zip"
WORK = Path(r"D:\fps-slr\adapters\work\R61943")
ENGINE = WORK / "src" / "darkplaces"
MIRROR = "/root/ufa-R61943"
BUILD = MIRROR + "/build"
GAME = MIRROR + "/game"
BINARY = GAME + "/chaosesque-ufa-glx"

G = b"#ifdef UFA_HOOK\n"
E = b"#endif\n"
EDITS = [
    # The hook owns the clock: armed, Sys_DirtyTime reads a counter that it advances by exactly
    # one server tick per loop iteration. Every wall-clock reader in the engine and the QuakeC
    # gettime() builtin go through this one function.
    ("sys_shared.c",
     b"double Sys_DirtyTime(void)\n{\n\t// first all the OPTIONAL timers\n",
     b"double Sys_DirtyTime(void)\n{\n" + G +
     b"\t{ extern int ufa_armed; extern double ufa_vtime; if (ufa_armed) return ufa_vtime; }\n" + E +
     b"\t// first all the OPTIONAL timers\n"),
    ("host.c",
     b"\tHost_Init();\n\n\trealtime = 0;\n",
     b"\tHost_Init();\n\n" + G + b"\t{ extern void UFA_Init(void); UFA_Init(); }\n" + E + b"\n\trealtime = 0;\n"),
    ("host.c",
     b"\t\tolddirtytime = host_dirtytime;\n\t\tdirtytime = Sys_DirtyTime();\n",
     G + b"\t\t{ extern int ufa_armed; extern void UFA_FrameBegin(void); if (ufa_armed) UFA_FrameBegin(); }\n" + E +
     b"\t\tolddirtytime = host_dirtytime;\n\t\tdirtytime = Sys_DirtyTime();\n"),
    # One iteration must be exactly one server frame. The physics loop runs while sv_timer > 0,
    # so a rounding residue of (vtime + tick) - vtime would run a second SV_Physics in the same
    # iteration. Armed, both accumulators are set here instead of integrating the clock.
    ("host.c",
     b"\t\tcl_timer += deltacleantime;\n\t\tsv_timer += deltacleantime;\n",
     b"\t\tcl_timer += deltacleantime;\n\t\tsv_timer += deltacleantime;\n" + G +
     b"\t\t{ extern int ufa_armed; if (ufa_armed) { cl_timer = sys_ticrate.value; sv_timer = sys_ticrate.value * 0.5; } }\n" + E),
    ("host.c",
     b"\t\t\t// send all messages to the clients\n\t\t\tSV_SendClientMessages();\n",
     G + b"\t\t\t{ extern void UFA_ServerFrameDone(void); UFA_ServerFrameDone(); }\n" + E +
     b"\t\t\t// send all messages to the clients\n\t\t\tSV_SendClientMessages();\n"),
    ("host.c",
     b"\t\t\tCL_UpdateScreen();\n\t\t\tR_TimeReport(\"render\");\n",
     G + b"\t\t\t{ extern int ufa_norender; if (!ufa_norender) CL_UpdateScreen(); }\n#else\n"
     b"\t\t\tCL_UpdateScreen();\n" + E + b"\t\t\tR_TimeReport(\"render\");\n"),
    # Client effects and the server share rand(). Armed, they use separate state, so what the
    # client happens to spawn can never move the server's stream.
    ("host.c",
     b"\t\tif (cls.state != ca_dedicated && (cl_timer > 0 || cls.timedemo || ((vid_activewindow",
     G + b"\t\t{ extern void UFA_RandClient(void); UFA_RandClient(); }\n" + E +
     b"\t\tif (cls.state != ca_dedicated && (cl_timer > 0 || cls.timedemo || ((vid_activewindow"),
    ("host.c",
     b"#if MEMPARANOIA\n\t\tMem_CheckSentinelsGlobal();\n#else\n",
     G + b"\t\t{ extern void UFA_RandServer(void); UFA_RandServer(); }\n" + E +
     b"#if MEMPARANOIA\n\t\tMem_CheckSentinelsGlobal();\n#else\n"),
]

SYNC = r"""set -e
mkdir -p {build} {game}/data
cp -ru {src}/. {build}/
cp {src}/ufa_hook.c {build}/ufa_hook.c
"""

MAKE = SYNC + r"""set -o pipefail
cd {build}
rm -f darkplaces-glx
grep -q ufa_hook.o makefile.inc || sed -i '0,/^OBJ_COMMON= *\\$/s//OBJ_COMMON= ufa_hook.o \\/' makefile.inc
grep -q ufa_hook.o makefile.inc
make -j6 cl-release DP_MAKE_TARGET=linux DP_FS_BASEDIR= CFLAGS_EXTRA="-DUFA_HOOK -w -fcommon -std=gnu89" 2>&1 | tail -12
cp darkplaces-glx {bin}
ls -l {bin}
sha256sum {bin}
"""

UNPACK = r"""set -e
mkdir -p {game}/data
cp -u "{iso}"/*.pk3 {game}/data/
ls -l {game}/data
"""


def wsl_path(p: Path) -> str:
    s = str(p)
    return "/mnt/" + s[0].lower() + s[2:].replace("\\", "/")


def run_wsl(script: str, timeout: float = 2400) -> None:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script.replace("\r\n", "\n")],
                       capture_output=True, text=True, timeout=timeout)
    print(r.stdout[-3500:], r.stderr[-1500:])
    if r.returncode != 0:
        raise SystemExit("WSL step failed")


def unpack() -> None:
    if ENGINE.exists():
        shutil.rmtree(ENGINE)
    ENGINE.parent.mkdir(parents=True, exist_ok=True)
    src = wsl_path(WORK / "src")
    run_wsl(f'cd "{src}" && unzip -q -o "{wsl_path(PRISTINE_ZIP)}"')
    run_wsl(UNPACK.format(game=GAME, iso=wsl_path(ISO)))


def compat() -> None:
    """Modern gcc: the old `typedef ALIGN(struct ...)` form leaves sizeof unpadded, so arrays of it
    are rejected. Place the alignment on the struct itself. No change of layout intent."""
    p = ENGINE / "dpsoftrast.c"
    b = p.read_bytes().replace(b"\r\n", b"\n")
    b = re.sub(rb"typedef ALIGN\(struct (\w+)\n\{(.*?)\n\}\n(\w+)\);",
               rb"typedef struct \1\n{\2\n} __attribute__((__aligned__(16)))\n\3;", b, flags=re.S)
    p.write_bytes(b)


def patch() -> None:
    compat()
    for rel, old, new in EDITS:
        p = ENGINE / rel
        b = p.read_bytes().replace(b"\r\n", b"\n")
        if new in b:          # idempotent: `repatch` adds only what is missing
            continue
        if old not in b:
            raise SystemExit(f"patch anchor not found in {rel}: {old[:40]!r}")
        p.write_bytes(b.replace(old, new, 1))


def build() -> None:
    shutil.copy2(HERE / "ufa_hook.c", ENGINE / "ufa_hook.c")
    run_wsl(MAKE.format(build=BUILD, game=GAME, src=wsl_path(ENGINE), bin=BINARY))


def apply() -> None:
    unpack()
    patch()
    build()


def revert() -> None:
    if (WORK / "src").exists():
        shutil.rmtree(WORK / "src")
    subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "rm", "-rf", MIRROR])
    print("removed", WORK / "src", MIRROR)


def status() -> None:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", f"ls -l {BINARY}; ls {GAME}/data | wc -l"],
                       capture_output=True, text=True)
    print({"source": ENGINE.exists()}, r.stdout, r.stderr)


if __name__ == "__main__":
    {"apply": apply, "rebuild": build, "repatch": lambda: (patch(), build()), "revert": revert,
     "status": status, "data": lambda: run_wsl(UNPACK.format(game=GAME, iso=wsl_path(ISO)))}[sys.argv[1] if len(sys.argv) > 1 else "status"]()
