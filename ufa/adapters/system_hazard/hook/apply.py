"""Build the working copy of System Hazard and attach the UFA hook. Revert with --revert.

    python ufa/adapters/system_hazard/hook/apply.py [--revert]

Standard library plus the .NET SDK. The pristine folder is only read. Steps:
  1. copy the release from the pristine extraction into WORK (first run only);
  2. compile UfaHook.cs with the SDK's Roslyn against the game's own Managed assemblies;
  3. build hook/patcher (Mono.Cecil from NuGet, per project) and write a rewritten
     Assembly-CSharp.dll into WORK, see patcher/Program.cs;
  4. block outbound calls: every Unity service endpoint in the WORK copies of UnityPlayer.dll and
     globalgamemanagers is overwritten with a loopback address on the discard port.

--revert restores the release Assembly-CSharp.dll, UnityPlayer.dll and globalgamemanagers and
removes UfaHook.dll. Deleting WORK removes everything.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R00149-system-hazard\dl\x\GoldRelease")
WORK = Path(r"D:\fps-slr\adapters\work\R00149")
GAME = WORK / "game"
EXE = GAME / "SystemHazard_Gold.exe"
DATA = GAME / "SystemHazard_Gold_Data"
MANAGED = DATA / "Managed"
PRI_MANAGED = PRISTINE / "SystemHazard_Gold_Data" / "Managed"
CSC = Path(r"C:\Program Files\dotnet\sdk\9.0.203\Roslyn\bincore\csc.dll")
PATCHER = WORK / "dev" / "patcher" / "bin" / "patcher.dll"

# full URLs: replaced with a same length loopback URL
URLS = [b"https://api.uca.cloud.unity3d.com/v1/events",
        b"https://cdp.cloud.unity3d.com/v1/events",
        b"https://config.uca.cloud.unity3d.com",
        b"https://perf-events.cloud.unity3d.com/api/events/crashes",
        b"https://perf-events.cloud.unity3d.com/symbolicate",
        b"http://msdl.microsoft.com/download/symbols"]
# bare host names in the legacy networking layer: replaced with 127.0.0.1 and NUL padding
HOSTS = [b"connectiontester.unity3d.com", b"facilitator.unity3d.com",
         b"masterserver.unity3d.com", b"proxy.unity3d.com"]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def block_network(name: Path, pristine: Path) -> dict[str, int]:
    b = pristine.read_bytes()
    hits: dict[str, int] = {}
    for u in URLS:
        n = b.count(u)
        if n:
            scheme = b"http://" if u.startswith(b"http://") else b"https://"
            new = (scheme + b"127.0.0.1:9/").ljust(len(u), b"x")
            b = b.replace(u, new)
            hits[u.decode()] = n
    for h in HOSTS:
        n = b.count(h)
        if n:
            b = b.replace(h, b"127.0.0.1".ljust(len(h), b"\0"))
            hits[h.decode()] = n
    name.write_bytes(b)
    return hits


def copy_game() -> None:
    if EXE.exists():
        return
    shutil.copytree(PRISTINE, GAME)


def compile_hook() -> None:
    refs = [p for p in PRI_MANAGED.glob("*.dll")]
    out = MANAGED / "UfaHook.dll"
    rsp = WORK / "dev" / "ufahook.rsp"
    lines = ["-target:library", "-nostdlib+", "-noconfig", "-optimize+", "-deterministic",
             "-langversion:7.3", "-nowarn:CS0436,CS1701,CS1702", f'-out:"{out}"']
    lines += [f'-r:"{p}"' for p in refs]
    lines.append(f'"{HERE / "UfaHook.cs"}"')
    rsp.write_text("\n".join(lines), encoding="utf-8")
    r = subprocess.run(["dotnet", str(CSC), f"@{rsp}"], capture_output=True, text=True)
    if r.returncode != 0:
        errs = [ln for ln in r.stdout.splitlines() if ": error" in ln]
        sys.exit("csc failed:\n" + "\n".join(errs[:30] or r.stdout.splitlines()[:30]))


def build_patcher() -> None:
    src = HERE / "patcher"
    if PATCHER.exists() and PATCHER.stat().st_mtime > (src / "Program.cs").stat().st_mtime:
        return
    r = subprocess.run(["dotnet", "build", str(src / "patcher.csproj"), "-c", "Release", "-v", "q",
                        "--nologo"], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("patcher build failed:\n" + r.stdout[-1500:])


def patch_game() -> str:
    tmp = WORK / "dev" / "Assembly-CSharp.patched.dll"
    r = subprocess.run(["dotnet", str(PATCHER), str(PRI_MANAGED / "Assembly-CSharp.dll"),
                        str(MANAGED / "UfaHook.dll"), str(PRI_MANAGED), str(tmp)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("patch failed:\n" + r.stdout[-1500:] + r.stderr[-1500:])
    shutil.copy2(tmp, MANAGED / "Assembly-CSharp.dll")
    return r.stdout


def revert() -> None:
    shutil.copy2(PRI_MANAGED / "Assembly-CSharp.dll", MANAGED / "Assembly-CSharp.dll")
    shutil.copy2(PRISTINE / "UnityPlayer.dll", GAME / "UnityPlayer.dll")
    shutil.copy2(PRISTINE / "SystemHazard_Gold_Data" / "globalgamemanagers", DATA / "globalgamemanagers")
    (MANAGED / "UfaHook.dll").unlink(missing_ok=True)


def ensure(verbose: bool = False) -> Path:
    """Idempotent: rebuild when a hook source is newer than the installed DLL."""
    copy_game()
    dll = MANAGED / "UfaHook.dll"
    newest = max((HERE / "UfaHook.cs").stat().st_mtime, (HERE / "patcher" / "Program.cs").stat().st_mtime)
    if not dll.exists() or dll.stat().st_mtime < newest:
        compile_hook()
        build_patcher()
        out = patch_game()
        hits = block_network(GAME / "UnityPlayer.dll", PRISTINE / "UnityPlayer.dll")
        hits2 = block_network(DATA / "globalgamemanagers",
                              PRISTINE / "SystemHazard_Gold_Data" / "globalgamemanagers")
        if verbose:
            print(out)
            print("UnityPlayer.dll endpoints blocked:", hits)
            print("globalgamemanagers endpoints blocked:", hits2)
    return EXE


if __name__ == "__main__":
    if "--revert" in sys.argv:
        revert()
        print("reverted")
    else:
        exe = ensure(verbose=True)
        print(exe, "Assembly-CSharp sha256", sha(MANAGED / "Assembly-CSharp.dll"))
        print("pristine sha256", sha(PRI_MANAGED / "Assembly-CSharp.dll"))
