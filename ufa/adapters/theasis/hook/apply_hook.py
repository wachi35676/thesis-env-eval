r"""Apply or revert the UFA hook on a WORKING COPY of Theasis (uid R00162).

The pristine clone under D:\fps-slr\games\R00162-theasis\src is only read. ``apply``
creates D:\fps-slr\adapters\work\R00162\src containing:

  * dist/main.js   : the shipped webpack bundle with TWO textual patches
      1. ``this.enemyList=[]``  ->  ``window.__ufaG=this,this.enemyList=[]``  (exposes the Engine
         object: scene, camera, player, enemyList, collectibleList, hud);
      2. ``location.reload()``  ->  ``window.__ufaWon=1``  (the game reloads the page when all 19
         enemies are dead; the adapter needs the page to stay);
      3. the world-setup callback (collisions, skybox, water, enemies, weapons, pickups) is
         registered on ``onTasksDoneObservable`` instead of ``onTaskSuccessObservable``. As
         shipped it runs once per asset task and throws until the 31 MB level file has loaded, so
         how many times it runs (and so how many times enemies are registered to move each frame
         and how many weapon objects are pushed) depends on the order in which 18 asset files
         finish loading. Running it once, after all tasks, makes every load identical;
  * dist/index.html: ufa_init.js first in <head>, the pep.min.js CDN tag removed (pointer events
      are native in Chromium), ufa_hook.js after main.js;
  * assets/ is NOT copied (1.7 GB). The adapter's HTTP server serves /assets/ read-only
    from the pristine tree.

``revert`` deletes the working copy. hook_manifest.json records the sha256 of the pristine and
patched files.

    python -m ufa.adapters.theasis.hook.apply_hook apply|revert|status
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R00162-theasis\src")
WORK = Path(r"D:\fps-slr\adapters\work\R00162")
WORK_SRC = WORK / "src"
PEP = '<script src="https://code.jquery.com/pep/0.4.2/pep.min.js"></script>'
PATCHES = [("this.enemyList=[]", "window.__ufaG=this,this.enemyList=[]"),
           ("location.reload()", "window.__ufaWon=1"),
           ('s.onTaskSuccessObservable.add((function(s){t.getMeshByName("ground")',
            's.onTasksDoneObservable.add((function(s){t.getMeshByName("ground")')]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def build() -> tuple[bytes, bytes, bytes, bytes]:
    js_raw = (PRISTINE / "dist" / "main.js").read_bytes()
    js = js_raw.decode("utf-8")
    # UFA_THEASIS_SHIPPED_SETUP=1 keeps the shipped per-task world setup (diagnostic only, load-order dependent)
    patches = PATCHES[:2] if os.environ.get("UFA_THEASIS_SHIPPED_SETUP") == "1" else PATCHES
    for old, new in patches:
        if js.count(old) != 1:
            raise RuntimeError(f"patch anchor {old!r} occurs {js.count(old)} times, expected 1")
        js = js.replace(old, new, 1)
    html_raw = (PRISTINE / "dist" / "index.html").read_bytes()
    html = html_raw.decode("utf-8")
    if PEP not in html:
        raise RuntimeError("pep.min.js tag not found")
    html = html.replace(PEP, "", 1)
    init = (HERE / "ufa_init.js").read_text(encoding="utf-8")
    hook = (HERE / "ufa_hook.js").read_text(encoding="utf-8")
    h = html.find("<head>") + len("<head>")
    html = html[:h] + "\n<script>" + init + "</script>\n" + html[h:]
    m = '<script src="main.js"></script>'
    at = html.find(m)
    if at < 0:
        raise RuntimeError("main.js script tag not found")
    at += len(m)
    html = html[:at] + "\n<script>" + hook + "</script>\n" + html[at:]
    return js_raw, js.encode("utf-8"), html_raw, html.encode("utf-8")


def apply() -> dict:
    js_raw, js, html_raw, html = build()
    mp = WORK / "hook_manifest.json"
    d = WORK_SRC / "dist"
    if mp.exists() and (d / "main.js").exists() and (d / "index.html").exists():
        m = json.loads(mp.read_text())
        if (m.get("patched_html_sha256") == _sha(html) and m.get("patched_js_sha256") == _sha(js)
                and _sha((d / "index.html").read_bytes()) == _sha(html)
                and _sha((d / "main.js").read_bytes()) == _sha(js)):
            return m
    if WORK_SRC.exists():
        shutil.rmtree(WORK_SRC)
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.js").write_bytes(js)
    (d / "index.html").write_bytes(html)
    m = {"pristine": str(PRISTINE), "work": str(WORK_SRC),
         "pristine_main_js_sha256": _sha(js_raw), "patched_js_sha256": _sha(js),
         "pristine_html_sha256": _sha(html_raw), "patched_html_sha256": _sha(html),
         "init_sha256": _sha((HERE / "ufa_init.js").read_bytes()),
         "hook_sha256": _sha((HERE / "ufa_hook.js").read_bytes()),
         "assets": "served read-only from the pristine tree"}
    mp.write_text(json.dumps(m, indent=1))
    return m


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
