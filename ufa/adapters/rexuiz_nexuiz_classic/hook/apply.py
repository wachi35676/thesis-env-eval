"""Apply (or revert) the Rexuiz UFA hook on a WORKING COPY. Never touches the pristine game.

    python ufa/adapters/rexuiz_nexuiz_classic/hook/apply.py apply    # copy, patch, build, mirror
    python ufa/adapters/rexuiz_nexuiz_classic/hook/apply.py rebuild  # re-copy ufa_hook.c, rebuild
    python ufa/adapters/rexuiz_nexuiz_classic/hook/apply.py mirror   # copy binary and data to ext4
    python ufa/adapters/rexuiz_nexuiz_classic/hook/apply.py revert   # delete the working copy
    python ufa/adapters/rexuiz_nexuiz_classic/hook/apply.py status

Pristine (read only):  D:/fps-slr/games/R64445-rexuiz/{src/DarkPlacesRM,game/data}
Working copy:          D:/fps-slr/adapters/work/R64445/src/engine  (patched engine source)
Build tree:            /root/ufa-R64445-build in WSL (ext4)
Run tree:              /root/ufa-R64445-run in WSL (ext4), data plus the hooked binary

The edits are guarded by #ifdef UFA_HOOK, compiled in only by this build, and they act only
when UFA_PORT is set (ufa_armed). See ADAPTER.md.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE_ENGINE = Path(r"D:\fps-slr\games\R64445-rexuiz\src\DarkPlacesRM")
PRISTINE_DATA = Path(r"D:\fps-slr\games\R64445-rexuiz\game\data")
WORK = Path(r"D:\fps-slr\adapters\work\R64445")
ENGINE = WORK / "src" / "engine"
BUILD = "/root/ufa-R64445-build"
MIRROR = "/root/ufa-R64445-run"

G = b"#ifdef UFA_HOOK\n"
E = b"#endif\n"
EDITS = [
    ("host.c",
     b"\tHost_Init();\n\thost_dirtytime = Sys_DirtyTime();\n#endif\n\n#ifndef __EMSCRIPTEN__\n\tfor (;;)",
     b"\tHost_Init();\n" + G + b"\t{ extern void UFA_Init(void); UFA_Init(); }\n" + E +
     b"\thost_dirtytime = Sys_DirtyTime();\n#endif\n\n#ifndef __EMSCRIPTEN__\n\tfor (;;)"),
    # Armed, the hook owns the clock. The frame budget is exactly sys_ticrate, so one budget is
    # one server frame. realtime only times networking and edict reuse. It steps by the dyadic
    # 1096/32768, so "freed one second ago" never turns on a rounding of the clock.
    ("host.c",
     b"\t\trealtime += deltacleantime;\n\t\thost_dirtytime = dirtytime;\n",
     G + b"\t\t{\n\t\t\textern int ufa_armed;\n\t\t\textern void UFA_FrameBegin(void);\n"
     b"\t\t\tif (ufa_armed)\n\t\t\t{\n\t\t\t\tUFA_FrameBegin();\n"
     b"\t\t\t\tdeltacleantime = (double)sys_ticrate.value;\n\t\t\t\trealtime += 0.033447265625;\n\t\t\t}\n"
     b"\t\t\telse\n\t\t\t\trealtime += deltacleantime;\n\t\t}\n#else\n"
     b"\t\trealtime += deltacleantime;\n" + E + b"\t\thost_dirtytime = dirtytime;\n"),
    ("host.c",
     b"\t\t\t// send all messages to the clients\n\t\t\tSV_SendClientMessages();",
     G + b"\t\t\t{ extern void UFA_ServerFrameDone(void); UFA_ServerFrameDone(); }\n" + E +
     b"\t\t\t// send all messages to the clients\n\t\t\tSV_SendClientMessages();"),
    ("host.c",
     b"\t\t\tCL_UpdateScreen();\n\t\t\tR_TimeReport(\"render\");",
     G + b"\t\t\t{ extern int ufa_norender; if (!ufa_norender) CL_UpdateScreen(); }\n#else\n"
     b"\t\t\tCL_UpdateScreen();\n" + E + b"\t\t\tR_TimeReport(\"render\");"),
    # Client effects and the server share xrand(). Armed, they use separate state, so what the
    # client happens to spawn can never move the server's stream.
    ("host.c",
     b"\t\tif (cls.state != ca_dedicated && (cl_timer > 0 || cls.timedemo ||",
     G + b"\t\t{ extern void UFA_RandClient(void); UFA_RandClient(); }\n" + E +
     b"\t\tif (cls.state != ca_dedicated && (cl_timer > 0 || cls.timedemo ||"),
    ("host.c",
     b"#if MEMPARANOIA\n\t\tMem_CheckSentinelsGlobal();\n#else",
     G + b"\t\t{ extern void UFA_RandServer(void); UFA_RandServer(); }\n" + E +
     b"#if MEMPARANOIA\n\t\tMem_CheckSentinelsGlobal();\n#else"),
    # sv_random_seed only calls srand(); every game random number comes from xrand().
    ("random.c",
     b"int32_t xrand(void) {",
     G + b"static xorplus128_t ufa_st[2];\nstatic int ufa_fl[2];\nstatic uint32_t ufa_nx[2];\n"
     b"static int ufa_cur = -1;\n"
     b"void UFA_Xrand_Select(int which) {\n"
     b"    if (which == ufa_cur) return;\n"
     b"    if (ufa_cur >= 0) { ufa_st[ufa_cur] = xp_rand_state; ufa_fl[ufa_cur] = xp_rand_flags; ufa_nx[ufa_cur] = xp_rand_next; }\n"
     b"    xp_rand_state = ufa_st[which]; xp_rand_flags = ufa_fl[which]; xp_rand_next = ufa_nx[which];\n"
     b"    ufa_cur = which;\n}\n"
     b"static uint64_t ufa_mix(uint64_t *x) {\n"
     b"    uint64_t z = (*x += UINT64_C(0x9E3779B97F4A7C15));\n"
     b"    z = (z ^ (z >> 30)) * UINT64_C(0xBF58476D1CE4E5B9);\n"
     b"    z = (z ^ (z >> 27)) * UINT64_C(0x94D049BB133111EB);\n"
     b"    return z ^ (z >> 31);\n}\n"
     b"void UFA_Xrand_Seed(unsigned long long seed) {\n"
     b"    int i; uint64_t x = seed;\n"
     b"    for (i = 0; i < 2; i++) { ufa_st[i].state[0] = ufa_mix(&x); ufa_st[i].state[1] = ufa_mix(&x); ufa_fl[i] = 0; ufa_nx[i] = 0; }\n"
     b"    ufa_cur = -1; UFA_Xrand_Select(0);\n}\n"
     b"unsigned UFA_Xrand_Hash(void) {\n"
     b"    return (unsigned)(xp_rand_state.state[0] ^ (xp_rand_state.state[1] >> 7) ^ xp_rand_next);\n}\n" + E +
     b"\nint32_t xrand(void) {"),
    # No downloads from a test run: a file not already on disk stays missing. A pack in
    # dlcache still loads through the shipped "curl --pak" path, which returns before this point.
    ("libcurl.c",
     b"\t\t// if we get here, we actually want to download... so first verify the\n",
     # The menu starts its server list fetch inside Host_Init, before ufa_armed is set, so this
     # test reads the environment.
     G + b"\t\tif (getenv(\"UFA_PORT\")) { if (curl_mutex) Thread_UnlockMutex(curl_mutex); return false; }\n" + E +
     b"\t\t// if we get here, we actually want to download... so first verify the\n"),
    ("makefile.inc", b"OBJ_CL= \\\n", b"OBJ_CL= ufa_hook.o \\\n"),
]

MAKE = r"""set -e
mkdir -p {build}
cp -ru {src}/. {build}/
cp {src}/ufa_hook.c {build}/ufa_hook.c
cd {build}
make -j6 sdl-release DP_MAKE_TARGET=linux DP_LINK_OPUS=dlopen DP_LINK_OGGVORBIS=dlopen \
  DP_LIBMICROHTTPD=no DP_LINK_VPX=no CFLAGS_EXTRA="-DUFA_HOOK -w -fcommon" 2>&1 | grep -E "error|Error|undefined|Leaving directory" | tail -25
mkdir -p {mirror}
cp darkplaces-rm-sdl {mirror}/rexuiz-ufa-sdl
chmod +x {mirror}/rexuiz-ufa-sdl
ls -l {mirror}/rexuiz-ufa-sdl
"""


def wsl_path(p: Path) -> str:
    s = str(p)
    return "/mnt/" + s[0].lower() + s[2:].replace("\\", "/")


def wsl(script: str, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script.replace("\r\n", "\n")],
                          capture_output=True, text=True, timeout=timeout)


def copy_source() -> None:
    if ENGINE.exists():
        shutil.rmtree(ENGINE)
    ENGINE.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(PRISTINE_ENGINE, ENGINE, ignore=shutil.ignore_patterns(".git", "*.o"))


def patch() -> None:
    for rel, old, new in EDITS:
        p = ENGINE / rel
        b = p.read_bytes().replace(b"\r\n", b"\n")
        if old not in b:
            raise SystemExit(f"patch anchor not found in {rel}: {old[:48]!r}")
        p.write_bytes(b.replace(old, new, 1))


def build() -> None:
    shutil.copy2(HERE / "ufa_hook.c", ENGINE / "ufa_hook.c")
    r = wsl(MAKE.format(build=BUILD, src=wsl_path(ENGINE), mirror=MIRROR), 1500)
    print(r.stdout[-3500:], r.stderr[-1500:])
    if r.returncode != 0:
        raise SystemExit("build failed")


def mirror() -> None:
    src = wsl_path(PRISTINE_DATA)
    script = (f"set -e; mkdir -p {MIRROR}/data; cp -ru {src}/. {MIRROR}/data/; "
              f"rm -f {MIRROR}/data/qcshot.cfg; du -sh {MIRROR}")
    r = wsl(script, 900)
    print(r.stdout, r.stderr)
    if r.returncode != 0:
        raise SystemExit("mirror failed")


def apply() -> None:
    copy_source()
    patch()
    build()
    mirror()


def revert() -> None:
    if ENGINE.parent.exists():
        shutil.rmtree(ENGINE.parent)
    wsl(f"rm -rf {BUILD} {MIRROR}", 120)
    print("removed", ENGINE.parent, BUILD, MIRROR)


def status() -> None:
    r = wsl(f"test -x {MIRROR}/rexuiz-ufa-sdl && echo binary-ok; du -sh {MIRROR}", 60)
    print({"source": ENGINE.exists()}, r.stdout)


if __name__ == "__main__":
    {"apply": apply, "rebuild": build, "mirror": mirror, "revert": revert,
     "status": status}[sys.argv[1] if len(sys.argv) > 1 else "status"]()
