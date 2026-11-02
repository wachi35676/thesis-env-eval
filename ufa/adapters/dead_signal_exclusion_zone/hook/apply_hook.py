"""Apply or revert the UFA hook on the WORKING COPY of Dead Signal: Exclusion Zone, then build.

    python apply_hook.py apply   [--work D:\\fps-slr\\adapters\\work\\R26875\\game]
    python apply_hook.py revert  [--work ...]
    python apply_hook.py build   [--work ...]     (npx vite build -> dist-ufa/)
    python apply_hook.py check   [--work ...]     (prints whether the hook is applied)

The pristine download (D:\\fps-slr\\games\\R26875-dead-signal-exclusion-zone\\src) is never
touched. The working copy is created from it by ``prepare`` if missing.

The patch is two lines in src/main.ts: an import of ./ufa_hook and, after the game object
is created, ``if (?ufa in URL) window.__UFA = installUfa(game)``. Without ?ufa the hook is
never called, so the patched build behaves exactly like the original.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R26875-dead-signal-exclusion-zone\src")
WORK = Path(r"D:\fps-slr\adapters\work\R26875\game")

IMPORT_LINE = "import { installUfa } from './ufa_hook'; // UFA hook\n"
ANCHOR = "  game.menus.showScreen('title');\n"
INSTALL = ("  if (new URLSearchParams(location.search).has('ufa')) "
           "(window as unknown as { __UFA: unknown }).__UFA = installUfa(game); // UFA hook\n")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def prepare(work: Path) -> None:
    if not work.exists():
        shutil.copytree(PRISTINE, work)


def apply(work: Path) -> None:
    prepare(work)
    shutil.copy2(HERE / "ufa_hook.ts", work / "src" / "ufa_hook.ts")
    main = work / "src" / "main.ts"
    s = main.read_text(encoding="utf8")
    if "UFA hook" not in s:
        s = s.replace("import { Game } from './core/Game';\n",
                      "import { Game } from './core/Game';\n" + IMPORT_LINE, 1)
        assert ANCHOR in s, "anchor not found in main.ts"
        s = s.replace(ANCHOR, ANCHOR + INSTALL, 1)
        main.write_text(s, encoding="utf8")
    print("applied; main.ts sha256", sha(main))


def revert(work: Path) -> None:
    shutil.copy2(PRISTINE / "src" / "main.ts", work / "src" / "main.ts")
    h = work / "src" / "ufa_hook.ts"
    if h.exists():
        h.unlink()
    print("reverted; main.ts sha256", sha(work / "src" / "main.ts"),
          "pristine", sha(PRISTINE / "src" / "main.ts"))


def build(work: Path) -> None:
    cmd = "npx vite build --outDir dist-ufa --emptyOutDir"
    r = subprocess.run(cmd, cwd=work, shell=True)
    if r.returncode:
        sys.exit(r.returncode)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("op", choices=["apply", "revert", "build", "check"])
    ap.add_argument("--work", default=str(WORK))
    a = ap.parse_args()
    work = Path(a.work)
    if a.op == "apply":
        apply(work)
    elif a.op == "revert":
        revert(work)
    elif a.op == "build":
        build(work)
    else:
        s = (work / "src" / "main.ts").read_text(encoding="utf8")
        print("applied" if "UFA hook" in s else "not applied")


if __name__ == "__main__":
    main()
