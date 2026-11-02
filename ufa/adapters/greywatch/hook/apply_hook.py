"""Apply or revert the UFA hook on a WORKING COPY of Greywatch's built client.

The pristine tree under D:\\fps-slr\\games\\R40000-greywatch\\src is only read.
``apply`` copies its production build ``dist/`` (built from source in the
earlier stage at commit b49f3b40) to D:\\fps-slr\\adapters\\work\\R40000\\dist and
patches only the copy's ``index.html``:

  * ufa_init.js is inserted as the first script in <head> (seeded Math.random,
    map preference, no service worker);
  * ufa_hook.js is inserted as a classic script just before </head>. It only
    defines ``window.__ufa``; it attaches to the game through the game's own
    debug handle ``window.__celshock`` once the module has booted.

``revert`` deletes the working copy. ``hook_manifest.json`` records sha256 of
the pristine page, the patched page and both hook files.

    python -m ufa.adapters.greywatch.hook.apply_hook apply|revert|status
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R40000-greywatch\src\dist")
WORK = Path(r"D:\fps-slr\adapters\work\R40000")
WORK_DIST = WORK / "dist"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def patched_html() -> tuple[bytes, bytes]:
    raw = (PRISTINE / "index.html").read_bytes()
    html = raw.decode("utf-8")
    init = (HERE / "ufa_init.js").read_text(encoding="utf-8")
    hook = (HERE / "ufa_hook.js").read_text(encoding="utf-8")
    h = html.find("<head>")
    e = html.find("</head>")
    if h < 0 or e < 0:
        raise RuntimeError("<head> or </head> not found")
    html = html[:e] + "<script>\n" + hook + "\n</script>\n" + html[e:]
    h += len("<head>")
    html = html[:h] + "\n<script>\n" + init + "\n</script>\n" + html[h:]
    return raw, html.encode("utf-8")


def apply() -> dict:
    raw, out = patched_html()
    manifest_path = WORK / "hook_manifest.json"
    cur = WORK_DIST / "index.html"
    if manifest_path.exists() and cur.exists():
        m = json.loads(manifest_path.read_text())
        if m.get("patched_sha256") == _sha(out) and _sha(cur.read_bytes()) == _sha(out):
            return m
    if not (WORK_DIST / "assets").exists():
        if WORK_DIST.exists():
            shutil.rmtree(WORK_DIST)
        WORK.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PRISTINE, WORK_DIST)
    cur.write_bytes(out)
    m = {"pristine": str(PRISTINE), "work": str(WORK_DIST),
         "pristine_sha256": _sha(raw), "patched_sha256": _sha(out),
         "init_sha256": _sha((HERE / "ufa_init.js").read_bytes()),
         "hook_sha256": _sha((HERE / "ufa_hook.js").read_bytes())}
    manifest_path.write_text(json.dumps(m, indent=1))
    return m


def revert() -> None:
    if WORK_DIST.exists():
        shutil.rmtree(WORK_DIST)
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
