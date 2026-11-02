"""Build the working copy of Red Planet Rampage and attach the UFA hook. Revert with --revert.

    python ufa/adapters/red_planet_rampage/hook/apply.py [--revert]

Standard library only. Steps:
  1. extract the official v0.5.3 release zip into WORK (the pristine folder is only read);
  2. compile UfaHook.cs against the game's own Managed assemblies with the Roslyn compiler
     that ships in the .NET SDK, into WORK/game/.../Managed/UfaHook.dll;
  3. add UfaHook.dll to ScriptingAssemblies.json and UfaBoot.Init to
     RuntimeInitializeOnLoads.json.

Assembly-CSharp.dll is not touched. --revert restores the two JSON files and removes the
DLL; deleting WORK removes everything. No steam_appid.txt is placed beside the exe, so
SteamAPI.Init fails and the game takes its own non-Steam path.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ZIP = Path(r"D:\fps-slr\games\R46026-red-planet-rampage\dl\RedPlanetRampage_v0.5.3_Windows.zip")
WORK = Path(r"D:\fps-slr\adapters\work\R46026")
GAME = WORK / "game"
EXE = GAME / "Red Planet Rampage.exe"
DATA = GAME / "Red Planet Rampage_Data"
MANAGED = DATA / "Managed"
CSC = Path(r"C:\Program Files\dotnet\sdk\9.0.203\Roslyn\bincore\csc.dll")
ENTRY = {"assemblyName": "UfaHook", "nameSpace": "", "className": "UfaBoot",
         "methodName": "Init", "loadTypes": 1, "isUnityClass": False}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def extract() -> None:
    if EXE.exists():
        return
    GAME.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ZIP) as z:
        z.extractall(GAME)


def compile_hook() -> None:
    refs = [p for p in MANAGED.glob("*.dll") if p.name != "UfaHook.dll"]
    rsp = WORK / "ufahook.rsp"
    lines = ["-target:library", "-nostdlib+", "-noconfig", "-optimize+", "-deterministic",
             "-langversion:9.0", "-nowarn:CS0618,CS1701,CS1702", f'-out:"{MANAGED / "UfaHook.dll"}"']
    lines += [f'-r:"{p}"' for p in refs]
    lines.append(f'"{HERE / "UfaHook.cs"}"')
    rsp.write_text("\n".join(lines), encoding="utf-8")
    r = subprocess.run(["dotnet", str(CSC), f"@{rsp}"], capture_output=True, text=True)
    errs = [ln for ln in r.stdout.splitlines() if ": error" in ln]
    if r.returncode != 0:
        sys.exit("csc failed:\n" + "\n".join(errs[:30] or r.stdout.splitlines()[:30]))


def attach() -> None:
    sa = DATA / "ScriptingAssemblies.json"
    ri = DATA / "RuntimeInitializeOnLoads.json"
    for f in (sa, ri):
        bak = f.with_suffix(".json.orig")
        if not bak.exists():
            shutil.copy2(f, bak)
    d = json.loads((DATA / "ScriptingAssemblies.json.orig").read_text(encoding="utf-8"))
    d["names"].append("UfaHook.dll")
    d["types"].append(16)
    sa.write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
    r = json.loads((DATA / "RuntimeInitializeOnLoads.json.orig").read_text(encoding="utf-8"))
    r["root"].append(ENTRY)
    ri.write_text(json.dumps(r, separators=(",", ":")), encoding="utf-8")


def revert() -> None:
    for name in ("ScriptingAssemblies.json", "RuntimeInitializeOnLoads.json"):
        bak = DATA / (name + ".orig")
        if bak.exists():
            shutil.copy2(bak, DATA / name)
    (MANAGED / "UfaHook.dll").unlink(missing_ok=True)


def ensure() -> Path:
    """Idempotent: rebuild the hook when the source is newer than the DLL."""
    extract()
    dll = MANAGED / "UfaHook.dll"
    if not dll.exists() or dll.stat().st_mtime < (HERE / "UfaHook.cs").stat().st_mtime:
        compile_hook()
    attach()
    return EXE


if __name__ == "__main__":
    if "--revert" in sys.argv:
        revert()
        print("reverted")
    else:
        exe = ensure()
        print(exe, "Assembly-CSharp sha256", sha(MANAGED / "Assembly-CSharp.dll"))
