"""Apply or revert the UFA hook on a WORKING COPY of Ashworth Station.

The pristine clone under D:\\fps-slr\\games\\R41865-ashworth-station\\src is only
read. ``apply`` copies it (without .git) to D:\\fps-slr\\adapters\\work\\R41865\\src
and patches the copy's index.html:

  * ufa_init.js is inserted as the first script in <head> (lockstep rAF, seeded
    Math.random);
  * ufa_hook.js is inserted inside boot(), just before the final
    ``requestAnimationFrame(frame);`` (the same anchor the game's own test
    instrumentation, tests/instrument.mjs, uses).

``revert`` deletes the working copy. A manifest with sha256 of the pristine and
patched index.html is written beside the copy.

    python -m ufa.adapters.ashworth_station.hook.apply_hook apply|revert|status
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R41865-ashworth-station\src")
WORK = Path(r"D:\fps-slr\adapters\work\R41865")
WORK_SRC = WORK / "src"
ANCHOR = "requestAnimationFrame(frame);"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def patched_html() -> tuple[bytes, bytes]:
    raw = (PRISTINE / "index.html").read_bytes()
    html = raw.decode("utf-8")
    init = (HERE / "ufa_init.js").read_text(encoding="utf-8")
    hook = (HERE / "ufa_hook.js").read_text(encoding="utf-8")
    at = html.rfind(ANCHOR)
    if at < 0:
        raise RuntimeError("anchor requestAnimationFrame(frame); not found")
    html = html[:at] + hook + "\n" + html[at:]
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
    shutil.copytree(PRISTINE, WORK_SRC, ignore=shutil.ignore_patterns(".git"))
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
