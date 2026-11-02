"""Apply (or revert) the UFA hook for BALLPOINT BREACH on a WORKING COPY.

    python ufa/adapters/ballpoint_breach/hook/apply_hook.py apply   # copy, patch, build
    python ufa/adapters/ballpoint_breach/hook/apply_hook.py revert  # delete the working copy
    python ufa/adapters/ballpoint_breach/hook/apply_hook.py check   # report state

The pristine clone under D:\\fps-slr\\games\\R52200-ballpoint-breach\\src is only READ.
The working copy is D:\\fps-slr\\adapters\\work\\R52200. The single source patch
(main.ts) exposes the Game instance on ``window.__UFA_GAME__`` ONLY when the page
URL carries ``?ufa=1``; without that flag the built game is behaviourally identical
to upstream. Everything else (seeded Math.random, virtual clock, manual frame
stepping, event taps) is injected at run time over the Chrome DevTools Protocol
by ``driver.mjs`` and never written into the game tree.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R52200-ballpoint-breach\src")
WORK = Path(r"D:\fps-slr\adapters\work\R52200")
MARK = "/* UFA-HOOK R52200 */"
PATCH = f"""
{MARK}
// Guarded UFA hook: a no-op unless the page URL carries ?ufa=1.
if (params.get('ufa') === '1') {{
  (window as unknown as {{ __UFA_GAME__: unknown }}).__UFA_GAME__ = game;
}}
"""


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def apply() -> None:
    if not (WORK / "package.json").exists():
        WORK.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PRISTINE, WORK, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".git", "dist"))
    main = WORK / "src" / "main.ts"
    text = main.read_text(encoding="utf-8")
    if MARK not in text:
        main.write_text(text.rstrip("\n") + "\n" + PATCH, encoding="utf-8")
    npx = "npx.cmd" if sys.platform == "win32" else "npx"
    # tsc --noEmit is skipped exactly as in the viability stage (upstream type errors).
    subprocess.run([npx, "vite", "build", "--logLevel", "warn"], cwd=WORK, check=True)
    print("built", WORK / "dist", "main.ts sha256", _sha(main),
          "pristine main.ts sha256", _sha(PRISTINE / "src" / "main.ts"))


def revert() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    print("removed", WORK)


def check() -> None:
    main = WORK / "src" / "main.ts"
    print("work exists:", WORK.exists(), "patched:", main.exists() and MARK in main.read_text("utf-8"),
          "dist:", (WORK / "dist" / "index.html").exists())


if __name__ == "__main__":
    {"apply": apply, "revert": revert, "check": check}[sys.argv[1] if len(sys.argv) > 1 else "check"]()
