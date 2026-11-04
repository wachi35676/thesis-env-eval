"""Apply and revert the UFA working copy for Vortex Arena (uid R15601).

The pristine download is never edited:
  * PRISTINE_REL  : the official release (windows-client), used as the runtime.
  * PRISTINE_SRC  : the tag checkout v0.1.1-alpha (see below).
apply  : (1) copy the release to WORK/game, (2) copy the C# code (no data, no .git) to WORK/build,
         (3) add hook/NetGame.Ufa.cs and make two small insertions in game/net/NetGame.cs,
         (4) dotnet build the Godot host (Godot.NET.Sdk 4.6.3 from nuget.org), (5) copy the rebuilt
         VortexArena*.dll over the copy's assemblies. The game exe, engine and data stay untouched.
revert : delete WORK/game and WORK/build.

    python -m ufa.adapters.vortex_arena.hook.apply [apply|build|revert|status]
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

PRISTINE_REL = Path(r"D:\fps-slr\games\R15601-vortex-arena\dl\win\windows-client")
WORK = Path(r"D:\fps-slr\adapters\work\R15601")
# The release v0.1.1-alpha was built from tag v0.1.1-alpha (0acdbff). The pristine clone under games/ is a NEWER
# commit (c0abf9b, with Legacy/Modding/QuakeC projects the release does not have), so the source used for the
# rebuild is the tag checkout kept in the work folder (never edited, copied into WORK/build first).
PRISTINE_SRC = WORK / "src"
GAME = WORK / "game"
BUILD = WORK / "build"
HOOK_SRC = Path(__file__).resolve().parent / "NetGame.Ufa.cs"
DLL_DIR = GAME / "data_VortexArena_windows_x86_64"
OUT_DIR = BUILD / ".godot" / "mono" / "temp" / "bin" / "Debug"
DOTNET = r"C:\Program Files\dotnet\dotnet.exe"

EX_DIRS = {".git", "data", "planning", "maps-src", "screenshots", "docs", "tests", "_scratch", ".godot", "obj", "bin",
           ".github", ".claude", "ci", "modding-sdk"}

INS1_OLD = "        if (!_readyComplete)\n            return;\n\n        EnsureProcessCvarCache();"
INS1_NEW = "        if (!_readyComplete)\n            return;\n\n        UfaPreFrame();   // UFA hook (no-op unless UFA_PORT is set)\n\n        EnsureProcessCvarCache();"
INS2_OLD = "    private InputCommand SampleInput()\n    {\n"
INS2_NEW = "    private InputCommand SampleInput()\n    {\n        if (UfaSample(out InputCommand ufaCmd)) return ufaCmd;   // UFA hook\n"


def _copy_src() -> None:
    def ignore(d, names):
        base = Path(d)
        out = []
        for n in names:
            if base == PRISTINE_SRC and n in EX_DIRS:
                out.append(n)
            elif n in ("bin", "obj", ".godot", "tests"):
                out.append(n)
        return out
    shutil.copytree(PRISTINE_SRC, BUILD, ignore=ignore, dirs_exist_ok=True)


DAMAGE_OLD = "        if ((dhRemoved != 0f || daRemoved != 0f) && !forbidLoggingDamage)\n"
DAMAGE_NEW = ("        if (dhRemoved != 0f || daRemoved != 0f) VortexArena.Common.Framework.UfaProbe.Damage?.Invoke(attacker, targ, take + save, deathType);   // UFA probe\n"
              + DAMAGE_OLD)
KILL_OLD = "        if (victim.DeadState != DeadFlag.No)\n            return; // already dying/dead (e.g. re-entrant corpse damage)\n"
KILL_NEW = KILL_OLD + "        VortexArena.Common.Framework.UfaProbe.Killed?.Invoke(victim, attacker, deathType);   // UFA probe\n"
SHOT_OLD = "        if (range < 0f) range = CurrentMaxShotDistance;\n"
SHOT_NEW = ("        if ((actor.Flags & EntFlags.Client) != 0) VortexArena.Common.Framework.UfaProbe.Shot?.Invoke(actor);   // UFA probe\n"
            + SHOT_OLD)


RNG_OLD = "seed == 0 ? new Random() : new Random(seed);"
RNG_NEW = ("seed == 0 ? (VortexArena.Common.Framework.UfaProbe.Det ? VortexArena.Common.Framework.UfaProbe.Make() "
           ": new Random()) : new Random(seed);")


def _sub(f: Path, old: str, new: str, marker: str) -> None:
    t = f.read_text(encoding="utf-8")
    if marker not in t:
        assert t.count(old) == 1, f"insertion point not unique in {f.name}"
        t = t.replace(old, new)
        f.write_text(t, encoding="utf-8")


def patch() -> None:
    _sub(BUILD / "game" / "net" / "NetGame.cs", INS1_OLD, INS1_NEW, "UfaPreFrame")
    _sub(BUILD / "game" / "net" / "NetGame.cs", INS2_OLD, INS2_NEW, "UfaSample")
    com = BUILD / "src" / "VortexArena.Common" / "Gameplay"
    _sub(com / "Damage" / "DamageSystem.cs", DAMAGE_OLD, DAMAGE_NEW, "UfaProbe.Damage")
    _sub(com / "Damage" / "DamageSystem.cs", KILL_OLD, KILL_NEW, "UfaProbe.Killed")
    _sub(com / "Weapons" / "WeaponFiring.cs", SHOT_OLD, SHOT_NEW, "UfaProbe.Shot")
    bot = BUILD / "src" / "VortexArena.Server" / "Bot"
    _sub(bot / "BotAim.cs", RNG_OLD, RNG_NEW, "UfaProbe.Det")
    _sub(bot / "BotBrain.cs", RNG_OLD, RNG_NEW, "UfaProbe.Det")
    for f in (bot / "BotAim.cs", bot / "BotBrain.cs"):   # pass 2: reseedable bot Random (earlier builds used NextSeed)
        s = f.read_text(encoding="utf-8")
        old = "new Random(VortexArena.Common.Framework.UfaProbe.NextSeed())"
        if old in s:
            f.write_text(s.replace(old, "VortexArena.Common.Framework.UfaProbe.Make()"), encoding="utf-8")
    # pass 2 (determinism): two more unseeded Randoms that act on the bots' behaviour
    for f, o, n in ((bot / "BotNavigation.cs", "private readonly Random _kbRng = new();",
                     "private readonly Random _kbRng = VortexArena.Common.Framework.UfaProbe.Det ? VortexArena.Common.Framework.UfaProbe.Make() : new();"),
                    (com / "Weapons" / "Minelayer.cs", "Random.Shared.NextDouble()",
                     "(VortexArena.Common.Framework.UfaProbe.Det ? VortexArena.Common.Framework.UfaProbe.Shared : Random.Shared).NextDouble()")):
        s = f.read_text(encoding="utf-8")
        if o in s:
            f.write_text(s.replace(o, n), encoding="utf-8")
    shutil.copyfile(HOOK_SRC, BUILD / "game" / "net" / "NetGame.Ufa.cs")
    shutil.copyfile(HOOK_SRC.parent / "UfaProbe.cs", BUILD / "src" / "VortexArena.Common" / "UfaProbe.cs")


def build() -> int:
    cfg = WORK / "dev" / "nuget.config"
    p = subprocess.run([DOTNET, "build", "VortexArena.csproj", "-c", "Debug", "--nologo", "-v", "q",
                        "--configfile", str(cfg)], cwd=BUILD, capture_output=True, text=True)
    (WORK / "dev" / "build.log").write_text(p.stdout + "\n" + p.stderr, encoding="utf-8")
    print(p.stdout[-2000:], p.stderr[-2000:])
    if p.returncode == 0:
        for n in ("VortexArena", "VortexArena.Common", "VortexArena.Engine", "VortexArena.Formats",
                  "VortexArena.Net", "VortexArena.Server"):
            src = OUT_DIR / f"{n}.dll"
            if src.exists():
                shutil.copyfile(src, DLL_DIR / f"{n}.dll")
    return p.returncode


def apply(force: bool = False) -> None:
    if force:
        revert()
    WORK.mkdir(parents=True, exist_ok=True)
    if not (GAME / "VortexArena.exe").exists():
        # robocopy is much faster than shutil for 1.8 GB
        subprocess.run(["robocopy", str(PRISTINE_REL), str(GAME), "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"],
                       check=False)
    if not (BUILD / "VortexArena.csproj").exists():
        _copy_src()
    patch()
    rc = build()
    if rc != 0:
        raise SystemExit(f"build failed rc={rc}, see {WORK / 'dev' / 'build.log'}")


def revert() -> None:
    for d in (GAME, BUILD):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)


def status() -> dict:
    h = hashlib.sha256(HOOK_SRC.read_bytes()).hexdigest()[:16]
    dll = DLL_DIR / "VortexArena.dll"
    return {"game_present": (GAME / "VortexArena.exe").exists(), "build_present": (BUILD / "VortexArena.csproj").exists(),
            "hook_sha256_16": h, "dll_mtime": dll.stat().st_mtime if dll.exists() else None}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        apply("--force" in sys.argv)
    elif cmd == "build":
        if not (BUILD / "VortexArena.csproj").exists():
            _copy_src()
        patch(); build()
    elif cmd == "revert":
        revert()
    print(status())
