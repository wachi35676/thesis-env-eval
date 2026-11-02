r"""Apply or revert the UFA bridge on a WORKING COPY of Xo Beta's source.

Pristine: D:\fps-slr\games\R64399-xo-beta\src (only read). ``apply`` copies its
``src/``, ``tests/``, ``package.json`` and ``tsconfig.json`` to
D:\fps-slr\adapters\work\R64399\game, makes ``node_modules`` a directory
junction to the pristine one (read only use), and ADDS ``tests/ufa/ufa_bridge.ts``.
No game file is edited, so the hook is a no-op by construction. The manifest records
sha256 of every copied game file against the pristine one and the bridge's hash.

    python -m ufa.adapters.xo_beta.hook.apply_hook apply|revert|status
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R64399-xo-beta\src")
WORK = Path(r"D:\fps-slr\adapters\work\R64399")
GAME = WORK / "game"
COPY = ("src", "tests", "package.json", "tsconfig.json")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _files(root: Path, rels=COPY) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for r in rels:
        p = root / r
        if p.is_file():
            out[r] = p
        elif p.is_dir():
            for f in p.rglob("*"):
                if f.is_file():
                    out[f.relative_to(root).as_posix()] = f
    return out


def apply() -> dict:
    GAME.mkdir(parents=True, exist_ok=True)
    for r in COPY:
        s, d = PRISTINE / r, GAME / r
        if s.is_dir():
            if d.exists():
                shutil.rmtree(d)
            shutil.copytree(s, d)
        else:
            shutil.copy2(s, d)
    nm = GAME / "node_modules"
    if not nm.exists():
        subprocess.run(["cmd", "/c", "mklink", "/J", str(nm), str(PRISTINE / "node_modules")],
                       check=True, capture_output=True)
    (GAME / "tests" / "ufa").mkdir(parents=True, exist_ok=True)
    shutil.copy2(HERE / "ufa_bridge.ts", GAME / "tests" / "ufa" / "ufa_bridge.ts")
    pr, wk = _files(PRISTINE), _files(GAME)
    added = sorted(set(wk) - set(pr))
    changed = sorted(k for k in pr if k in wk and _sha(pr[k]) != _sha(wk[k]))
    missing = sorted(set(pr) - set(wk))
    m = {"pristine": str(PRISTINE), "files_compared": len(pr), "added": added,
         "changed": changed, "missing": missing,
         "bridge_sha256": _sha(GAME / "tests" / "ufa" / "ufa_bridge.ts")}
    (WORK / "hook_manifest.json").write_text(json.dumps(m, indent=1))
    if changed or missing or added != ["tests/ufa/ufa_bridge.ts"]:
        raise RuntimeError(f"working copy differs from pristine beyond the bridge: {m}")
    return m


def revert() -> None:
    nm = GAME / "node_modules"
    if nm.exists():
        os.rmdir(nm)  # removes the junction only, never the target
    if GAME.exists():
        shutil.rmtree(GAME)


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        print(json.dumps(apply(), indent=1))
    elif cmd == "revert":
        revert()
        print("reverted")
    else:
        mp = WORK / "hook_manifest.json"
        print(mp.read_text() if mp.exists() else "not applied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
