"""Apply or revert the UFA hook on a WORKING COPY of Sandstorm / Cla-Go (uid R49872).

The pristine clone under D:\\fps-slr\\games\\R49872-sandstorm-cla-go\\src is only
read. ``apply`` copies it (without .git and the docs images) to
D:\\fps-slr\\adapters\\work\\R49872\\src and patches the copy's index.html:

  * ufa_init.js is inserted as the first script in <head> (lockstep rAF, seeded
    Math.random, virtual performance.now);
  * ufa_hook.js is inserted inline right after the js/main.js script tag.

The game is static, vendors three.js itself (lib/three.min.js) and needs no
download. ``revert`` deletes the working copy.

    python -m ufa.adapters.sandstorm_cla_go.hook.apply_hook apply|revert|status
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R49872-sandstorm-cla-go\src")
WORK = Path(r"D:\fps-slr\adapters\work\R49872")
WORK_SRC = WORK / "src"
ANCHOR = '<script src="js/main.js"></script>'


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def patched_html() -> tuple[bytes, bytes]:
    raw = (PRISTINE / "index.html").read_bytes()
    html = raw.decode("utf-8")
    init = (HERE / "ufa_init.js").read_text(encoding="utf-8")
    hook = (HERE / "ufa_hook.js").read_text(encoding="utf-8")
    if ANCHOR not in html:
        raise RuntimeError("main.js script tag not found")
    html = html.replace(ANCHOR, ANCHOR + "\n<script>" + hook + "</script>", 1)
    h = html.find("<head>")
    if h < 0:
        raise RuntimeError("<head> not found")
    h += len("<head>")
    html = html[:h] + "\n<script>" + init + "</script>\n" + html[h:]
    return raw, html.encode("utf-8")


def apply() -> dict:
    raw, out = patched_html()
    manifest_path = WORK / "hook_manifest.json"
    if WORK_SRC.exists() and manifest_path.exists():
        m = json.loads(manifest_path.read_text())
        cur = WORK_SRC / "index.html"
        if m.get("patched_sha256") == _sha(out) and cur.exists() and _sha(cur.read_bytes()) == _sha(out):
            return m
    if WORK_SRC.exists():
        shutil.rmtree(WORK_SRC)
    WORK.mkdir(parents=True, exist_ok=True)
    shutil.copytree(PRISTINE, WORK_SRC, ignore=shutil.ignore_patterns(".git", "docs"))
    (WORK_SRC / "index.html").write_bytes(out)
    m = {"pristine": str(PRISTINE), "work": str(WORK_SRC),
         "pristine_sha256": _sha(raw), "patched_sha256": _sha(out),
         "init_sha256": _sha((HERE / "ufa_init.js").read_bytes()),
         "hook_sha256": _sha((HERE / "ufa_hook.js").read_bytes())}
    manifest_path.write_text(json.dumps(m, indent=1))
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
