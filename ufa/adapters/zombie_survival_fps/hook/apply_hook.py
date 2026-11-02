"""Apply or revert the UFA hook on the WORKING COPY of Zombie Survival FPS (R31169).

    python apply_hook.py apply    [--work D:\\fps-slr\\adapters\\work\\R31169\\game]
    python apply_hook.py revert   [--work ...]
    python apply_hook.py check    [--work ...]

The pristine download (D:\\fps-slr\\games\\R31169-zombie-survival-fps\\src) is never touched,
and script.js is NEVER edited: the patch only changes index.html, in the working copy:

  * the three CDN <script> tags (three.js r128, PointerLockControls, GLTFLoader) point at local
    copies in vendor/ (npm three@0.128.0, the same version the page loads), so the run is offline;
  * the two <link> tags that pull Font Awesome and Google Fonts are removed (cosmetic, and they
    block rendering when offline);
  * ufa_hook.js is loaded after three.js and before script.js.

The hook does nothing unless the URL carries ?ufa, so the patched page without that flag runs
the shipped script.js on the shipped three.js unchanged (apart from the offline fonts).

``revert`` restores index.html and removes vendor/ufa_hook.js from the working copy.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R31169-zombie-survival-fps\src")
WORK = Path(r"D:\fps-slr\adapters\work\R31169\game")
NPM_THREE = Path(r"D:\fps-slr\adapters\work\R31169\vendor-npm\node_modules\three")

SCRIPT_RE = re.compile(r'<script src="https://[^"]*(three\.min|PointerLockControls|GLTFLoader)[^"]*"></script>\s*')
LINK_RE = re.compile(r'<link\s+rel="preconnect"[^>]*/>\s*|<link\s+href="https://fonts\.googleapis[^>]*rel="stylesheet"\s*/>\s*|'
                     r'<link\s+rel="stylesheet"\s+href="https://cdnjs[^>]*/>\s*', re.S)
LOCAL = ('<script src="vendor/three.min.js"></script>\n'
         '    <script src="vendor/PointerLockControls.js"></script>\n'
         '    <script src="vendor/GLTFLoader.js"></script>\n'
         '    <script src="vendor/ufa_hook.js"></script>\n    ')


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def apply(work: Path) -> None:
    if not work.exists():
        shutil.copytree(PRISTINE, work, ignore=shutil.ignore_patterns(".git"))
    (work / "vendor").mkdir(exist_ok=True)
    for src in (NPM_THREE / "build" / "three.min.js",
                NPM_THREE / "examples" / "js" / "controls" / "PointerLockControls.js",
                NPM_THREE / "examples" / "js" / "loaders" / "GLTFLoader.js"):
        shutil.copy2(src, work / "vendor" / src.name)
    shutil.copy2(HERE / "ufa_hook.js", work / "vendor" / "ufa_hook.js")
    html = (PRISTINE / "index.html").read_text(encoding="utf8")
    html, n_links = LINK_RE.subn("", html)
    first = SCRIPT_RE.search(html)
    assert first, "CDN script tags not found in index.html"
    html, n_scripts = SCRIPT_RE.subn("", html)
    html = html.replace('<script src="script.js"></script>', LOCAL + '<script src="script.js"></script>', 1)
    assert "vendor/ufa_hook.js" in html
    (work / "index.html").write_text(html, encoding="utf8")
    shutil.copy2(PRISTINE / "script.js", work / "script.js")
    print(f"applied: removed {n_links} <link>, replaced {n_scripts} CDN <script>")
    print("script.js sha256", sha(work / "script.js"), "pristine", sha(PRISTINE / "script.js"))
    print("index.html sha256", sha(work / "index.html"), "pristine", sha(PRISTINE / "index.html"))


def revert(work: Path) -> None:
    shutil.copy2(PRISTINE / "index.html", work / "index.html")
    shutil.copy2(PRISTINE / "script.js", work / "script.js")
    shutil.rmtree(work / "vendor", ignore_errors=True)
    print("reverted; index.html sha256", sha(work / "index.html"), "pristine", sha(PRISTINE / "index.html"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("op", choices=["apply", "revert", "check"])
    ap.add_argument("--work", default=str(WORK))
    a = ap.parse_args()
    work = Path(a.work)
    if a.op == "apply":
        apply(work)
    elif a.op == "revert":
        revert(work)
    else:
        s = (work / "index.html").read_text(encoding="utf8")
        print("applied" if "ufa_hook" in s else "not applied")
        print("script.js identical to pristine:", sha(work / "script.js") == sha(PRISTINE / "script.js"))


if __name__ == "__main__":
    main()
