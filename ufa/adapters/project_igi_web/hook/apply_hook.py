"""Apply or revert the UFA hook on a WORKING COPY of Project IGI Web (uid R00398).

The pristine tree D:\\fps-slr\\games\\R00398-project-igi-web\\src is only read.
``apply`` copies its source (without node_modules and dist) to
D:\\fps-slr\\adapters\\work\\R00398\\app, links node_modules, patches the copy:

  * src/main.ts: one inserted statement at the end of startGame() exposing
    window.__igi_raw = {engine, scene, camera, enemyAI, shoot, Ray, getGun};
  * index.html: ufa_init.js first in <head>, ufa_hook.js before </head>;

then runs ``npx vite build`` in the copy (no tsc step, dependencies unchanged).
``revert`` deletes the working copy. ``hook_manifest.json`` records hashes.

    python -m ufa.adapters.project_igi_web.hook.apply_hook apply|revert|status
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R00398-project-igi-web\src")
WORK = Path(r"D:\fps-slr\adapters\work\R00398")
APP = WORK / "app"
DIST = APP / "dist"

ANCHOR = 'console.log("Game Engine Started");'
INSERT = ('(window as any).__igi_raw = { engine: game.engine, scene, camera, enemyAI, shoot, Ray, '
          'getGun: () => gunMesh };\n    ')


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _patch_main(text: str) -> str:
    if text.count(ANCHOR) != 1:
        raise RuntimeError("anchor not found exactly once in src/main.ts")
    return text.replace(ANCHOR, INSERT + ANCHOR)


def _patch_html(html: str) -> str:
    init = (HERE / "ufa_init.js").read_text(encoding="utf-8")
    hook = (HERE / "ufa_hook.js").read_text(encoding="utf-8")
    h = html.find("<head>")
    e = html.find("</head>")
    if h < 0 or e < 0:
        raise RuntimeError("<head> not found")
    html = html[:e] + "<script>\n" + hook + "\n</script>\n" + html[e:]
    h += len("<head>")
    return html[:h] + "\n<script>\n" + init + "\n</script>\n" + html[h:]


def _rm_app() -> None:
    if APP.exists():
        subprocess.run(["cmd", "/c", "rmdir", str(APP / "node_modules")], capture_output=True)
        shutil.rmtree(APP, ignore_errors=True)


def apply(force: bool = False) -> dict:
    mp = WORK / "hook_manifest.json"
    main_raw = (PRISTINE / "src" / "main.ts").read_text(encoding="utf-8")
    html_raw = (PRISTINE / "index.html").read_text(encoding="utf-8")
    main_new, html_new = _patch_main(main_raw), _patch_html(html_raw)
    want = {"pristine_main_sha256": _sha(main_raw.encode()), "patched_main_sha256": _sha(main_new.encode()),
            "pristine_html_sha256": _sha(html_raw.encode()), "patched_html_sha256": _sha(html_new.encode())}
    if not force and mp.exists() and (DIST / "index.html").exists():
        m = json.loads(mp.read_text())
        if all(m.get(k) == v for k, v in want.items()):
            return m
    _rm_app()
    WORK.mkdir(parents=True, exist_ok=True)
    shutil.copytree(PRISTINE, APP, ignore=shutil.ignore_patterns("node_modules", "dist", ".git"))
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(APP / "node_modules"),
                        str(PRISTINE / "node_modules")], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("mklink failed: " + r.stdout + r.stderr)
    (APP / "src" / "main.ts").write_text(main_new, encoding="utf-8")
    (APP / "index.html").write_text(html_new, encoding="utf-8")
    b = subprocess.run("npx vite build", cwd=str(APP), shell=True, capture_output=True, text=True, timeout=600)
    if b.returncode != 0 or not (DIST / "index.html").exists():
        raise RuntimeError("vite build failed: " + b.stdout[-800:] + b.stderr[-800:])
    m = {**want, "work": str(APP),
         "init_sha256": _sha((HERE / "ufa_init.js").read_bytes()),
         "hook_sha256": _sha((HERE / "ufa_hook.js").read_bytes())}
    mp.write_text(json.dumps(m, indent=1))
    return m


def revert() -> None:
    _rm_app()
    mp = WORK / "hook_manifest.json"
    if mp.exists():
        mp.unlink()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        print(json.dumps(apply(force="--force" in sys.argv), indent=1))
    elif cmd == "revert":
        revert()
        print("reverted")
    else:
        mp = WORK / "hook_manifest.json"
        print(mp.read_text() if mp.exists() else "not applied")
