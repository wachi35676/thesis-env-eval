"""Apply or revert the UFA hook on a WORKING COPY of Turf War: Taipei (R48980).

The pristine clone under D:\\fps-slr\\games\\R48980-turf-war-taipei\\src is only read.
``apply`` copies it (without .git and the prebuilt dist) to
D:\\fps-slr\\adapters\\work\\R48980\\src, makes one source patch in the COPY and
builds the copy with the game's own vite config into ``dist-ufa``:

  * src/main.ts: the dev-only ``window.__lb`` handle (game, step, start) is also
    exposed when the URL carries ``?ufa``. Nothing else in the game changes.

The hook script itself (ufa_hook.js) is not baked into the build: the adapter
injects it with Page.addScriptToEvaluateOnNewDocument.

The game is started through its own ``?bench`` dev mode (a scripted solo
Elimination run that skips the Terms clickwrap, so Play is never clicked) plus
``?capture`` (no requestAnimationFrame loop; the hook steps frames on demand).

    python -m ufa.adapters.turf_war_taipei.hook.apply_hook apply|revert|status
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
PRISTINE = Path(r"D:\fps-slr\games\R48980-turf-war-taipei\src")
WORK = Path(r"D:\fps-slr\adapters\work\R48980")
WORK_SRC = WORK / "src"
DIST = WORK_SRC / "dist-ufa"
MAIN = Path("src") / "main.ts"
OLD = "  if (import.meta.env.DEV) Object.assign(window, { __lb:"
NEW = "  if (import.meta.env.DEV || params.has('ufa')) Object.assign(window, { __lb:"
# Second patch (behaviour-neutral): the body's own random draws (shot spread, recoil) read a dedicated stream when the
# hook defines window.__ufaPR, so cosmetic Math.random users (tracers, hit markers, names) cannot shift them.
PLAYER = Path("src") / "game" / "player.ts"
PR_OLD = "Math.random()"
PR_NEW = "(((globalThis as any).__ufaPR) || Math.random)()"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def apply() -> dict:
    mp = WORK / "hook_manifest.json"
    hook_sha = _sha((HERE / "ufa_hook.js").read_bytes())
    if (DIST / "index.html").exists() and mp.exists():
        m = json.loads(mp.read_text())
        if (m.get("main_patched_sha256") == _sha((WORK_SRC / MAIN).read_bytes())
                and m.get("player_patched_sha256") == _sha((WORK_SRC / PLAYER).read_bytes())):
            m["hook_sha256"] = hook_sha
            return m
    WORK.mkdir(parents=True, exist_ok=True)
    if WORK_SRC.exists():
        shutil.rmtree(WORK_SRC, ignore_errors=True)
    # robocopy keeps node_modules (which holds a vite/dist folder, so only top level dist is skipped)
    subprocess.run(["robocopy", str(PRISTINE), str(WORK_SRC), "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/MT:8",
                    "/XD", str(PRISTINE / ".git"), str(PRISTINE / "dist")], capture_output=True)
    main = WORK_SRC / MAIN
    raw = main.read_text(encoding="utf-8")
    if OLD not in raw:
        raise RuntimeError("anchor for the __lb patch not found in src/main.ts")
    main.write_text(raw.replace(OLD, NEW, 1), encoding="utf-8")
    player = WORK_SRC / PLAYER
    praw = player.read_text(encoding="utf-8")
    n_pr = praw.count(PR_OLD)
    if n_pr == 0:
        raise RuntimeError("no Math.random() in src/game/player.ts")
    player.write_text(praw.replace(PR_OLD, PR_NEW), encoding="utf-8")
    vite = WORK_SRC / "node_modules" / ".bin" / "vite.exe"
    r = subprocess.run([str(vite), "build", "--outDir", "dist-ufa", "--emptyOutDir"], cwd=str(WORK_SRC),
                       capture_output=True, text=True)
    if r.returncode != 0 or not (DIST / "index.html").exists():
        raise RuntimeError("vite build failed: " + (r.stdout + r.stderr)[-1500:])
    m = {"pristine": str(PRISTINE), "work": str(WORK_SRC),
         "pristine_main_sha256": _sha((PRISTINE / MAIN).read_bytes()),
         "main_patched_sha256": _sha(main.read_bytes()),
         "patch": {"file": "src/main.ts", "old": OLD.strip(), "new": NEW.strip()},
         "pristine_player_sha256": _sha((PRISTINE / PLAYER).read_bytes()),
         "player_patched_sha256": _sha(player.read_bytes()),
         "player_patch": {"file": "src/game/player.ts", "old": PR_OLD, "new": PR_NEW, "occurrences": n_pr},
         "hook_sha256": hook_sha}
    mp.write_text(json.dumps(m, indent=1))
    return m


def revert() -> None:
    if WORK_SRC.exists():
        shutil.rmtree(WORK_SRC, ignore_errors=True)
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
