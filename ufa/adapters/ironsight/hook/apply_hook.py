"""Build the hooked WORKING COPY of IRONSIGHT (uid R00918).

The pristine clone under D:\\fps-slr\\games\\R00918-ironsight\\src is only read.
``apply`` copies it to D:\\fps-slr\\adapters\\work\\R00918\\src (without .git and
dist), adds src/ufa_hook.ts, patches src/main.ts with one import and one call, and
runs ``vite build`` there. ``revert`` deletes the working copy. A manifest records
the sha256 of the pristine and patched main.ts and of the hook.

    python -m ufa.adapters.ironsight.hook.apply_hook apply|revert|status
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R00918-ironsight\src")
WORK = Path(r"D:\fps-slr\adapters\work\R00918")
WORK_SRC = WORK / "src"
DIST = WORK_SRC / "dist"
ANCHOR = "installSoak(engine);"
IMPORT_ANCHOR = "import { installSoak } from '@/engine/soak';"
NODE = r"C:\Program Files\nodejs\node.exe"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def patched_main() -> tuple[bytes, bytes]:
    raw = (PRISTINE / "src" / "main.ts").read_bytes()
    txt = raw.decode("utf-8")
    for a in (ANCHOR, IMPORT_ANCHOR):
        if txt.count(a) != 1:
            raise RuntimeError(f"anchor not unique in main.ts: {a}")
    txt = txt.replace(IMPORT_ANCHOR, IMPORT_ANCHOR + "\nimport { installUfa } from '@/ufa_hook';")
    txt = txt.replace(ANCHOR, ANCHOR + "\n  installUfa(engine);")
    return raw, txt.encode("utf-8")


def apply() -> dict:
    raw, out = patched_main()
    hook = (HERE / "ufa_hook.ts").read_bytes()
    mp = WORK / "hook_manifest.json"
    want = {"pristine": str(PRISTINE), "work": str(WORK_SRC), "pristine_main_sha256": _sha(raw),
            "patched_main_sha256": _sha(out), "hook_sha256": _sha(hook)}
    if mp.exists() and json.loads(mp.read_text()) == want and (DIST / "index.html").exists():
        return want
    WORK.mkdir(parents=True, exist_ok=True)
    if not (WORK_SRC / "node_modules").exists():
        def top_only(d: str, names: list[str]) -> list[str]:
            return [n for n in names if n == ".git" or (Path(d) == PRISTINE and n == "dist")]
        shutil.copytree(PRISTINE, WORK_SRC, ignore=top_only, dirs_exist_ok=True)
    (WORK_SRC / "src" / "main.ts").write_bytes(out)
    (WORK_SRC / "src" / "ufa_hook.ts").write_bytes(hook)
    r = subprocess.run([NODE, "node_modules/vite/bin/vite.js", "build"], cwd=WORK_SRC,
                       capture_output=True, text=True, timeout=600)
    (WORK / "build.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(f"vite build failed, see {WORK / 'build.log'}")
    mp.write_text(json.dumps(want, indent=1))
    return want


def revert() -> None:
    if WORK_SRC.exists():
        shutil.rmtree(WORK_SRC)
    mp = WORK / "hook_manifest.json"
    if mp.exists():
        mp.unlink()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        print(json.dumps(apply(), indent=1))
    elif cmd == "revert":
        revert()
        print("reverted")
    else:
        mp = WORK / "hook_manifest.json"
        print(mp.read_text() if mp.exists() else "not applied")
