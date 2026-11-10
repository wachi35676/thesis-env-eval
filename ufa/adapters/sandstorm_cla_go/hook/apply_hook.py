"""Apply or revert the UFA hook on a WORKING COPY of Sandstorm / Cla-Go (uid R49872).

The pristine clone under D:\\fps-slr\\games\\R49872-sandstorm-cla-go\\src is only
read. ``apply`` copies it (without .git and the docs images) to
D:\\fps-slr\\adapters\\work\\R49872\\src and patches the copy's index.html:

  * ufa_init.js is inserted as the first script in <head> (lockstep rAF, seeded
    Math.random, virtual performance.now);
  * ufa_hook.js is inserted inline right after the js/main.js script tag.

The game is static, vendors three.js itself (lib/three.min.js) and needs no
download. ``revert`` deletes the working copy.

Hook variants (2026-11-07, rulings E4 and E5). ``variant="base"`` (the default, used by
every caller that passes no variant) is exactly the behaviour above: ufa_hook.js into
``src``. ``variant="gates"`` serves ufa_hook_gates.js (ufa_hook.js plus the E4
observation-only records) from its OWN hook-only copy ``src-gates`` with its own manifest,
so building or launching the gates variant never reads or rewrites ``src``, the copy the
option D pre-test trains on.

    python -m ufa.adapters.sandstorm_cla_go.hook.apply_hook apply|revert|status [variant]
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

# variant -> (hook file in this folder, hook-only copy, manifest file)
VARIANTS = {
    "base": ("ufa_hook.js", WORK_SRC, WORK / "hook_manifest.json"),
    "gates": ("ufa_hook_gates.js", WORK / "src-gates", WORK / "hook_manifest_gates.json"),
}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _variant(variant: str | None) -> tuple[str, Path, Path]:
    v = "base" if variant is None else str(variant)
    if v not in VARIANTS:
        raise ValueError(f"unknown hook variant {variant!r} (known: {sorted(VARIANTS)})")
    return VARIANTS[v]


def work_src(variant: str | None = None) -> Path:
    """The hook-only copy of a variant (``src`` for the default)."""
    return _variant(variant)[1]


def patched_html(variant: str | None = None) -> tuple[bytes, bytes]:
    hook_file = _variant(variant)[0]
    raw = (PRISTINE / "index.html").read_bytes()
    html = raw.decode("utf-8")
    init = (HERE / "ufa_init.js").read_text(encoding="utf-8")
    hook = (HERE / hook_file).read_text(encoding="utf-8")
    if ANCHOR not in html:
        raise RuntimeError("main.js script tag not found")
    html = html.replace(ANCHOR, ANCHOR + "\n<script>" + hook + "</script>", 1)
    h = html.find("<head>")
    if h < 0:
        raise RuntimeError("<head> not found")
    h += len("<head>")
    html = html[:h] + "\n<script>" + init + "</script>\n" + html[h:]
    return raw, html.encode("utf-8")


def apply(variant: str | None = None) -> dict:
    hook_file, work_src_v, manifest_path = _variant(variant)
    raw, out = patched_html(variant)
    if work_src_v.exists() and manifest_path.exists():
        m = json.loads(manifest_path.read_text())
        cur = work_src_v / "index.html"
        if m.get("patched_sha256") == _sha(out) and cur.exists() and _sha(cur.read_bytes()) == _sha(out):
            return m
    if work_src_v.exists():
        shutil.rmtree(work_src_v)
    WORK.mkdir(parents=True, exist_ok=True)
    shutil.copytree(PRISTINE, work_src_v, ignore=shutil.ignore_patterns(".git", "docs"))
    (work_src_v / "index.html").write_bytes(out)
    m = {"pristine": str(PRISTINE), "work": str(work_src_v),
         "pristine_sha256": _sha(raw), "patched_sha256": _sha(out),
         "init_sha256": _sha((HERE / "ufa_init.js").read_bytes()),
         "hook_sha256": _sha((HERE / hook_file).read_bytes())}
    if variant is not None and variant != "base":
        m["variant"] = str(variant)
    manifest_path.write_text(json.dumps(m, indent=1))
    return m


def sync_page(root: Path, variant: str | None = None) -> None:
    """Bug tools: make the hook page of a build copy (patched or sabotage, written by the
    ufa/bugs patch controller from the hook-only copy) equal to the hook-only page. The
    page carries no cause (causes live in js/), so it is always the hook-only page."""
    root = Path(root)
    if not (root / "js").is_dir():
        raise RuntimeError(f"build copy {root} is missing; mirror the hook-only copy and run "
                           f"'python -m ufa.bugs apply' first")
    src = (work_src(variant) / "index.html").read_bytes()
    dst = root / "index.html"
    if not dst.exists() or dst.read_bytes() != src:
        dst.write_bytes(src)


def mirror(root: Path, variant: str | None = None) -> dict:
    """Bug tools: copy the whole hook-only copy to a build copy (every file overwritten), so
    the patch controller can then rebuild the touched files. Returns a file count."""
    root = Path(root)
    apply(variant)
    for _, ws, _ in VARIANTS.values():
        if root.resolve() == ws.resolve():
            raise RuntimeError("refusing to mirror onto a hook-only copy")
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(work_src(variant), root)
    return {"root": str(root), "files": sum(1 for _ in root.rglob("*") if _.is_file())}


def revert(variant: str | None = None) -> None:
    _, ws, mp = _variant(variant)
    if ws.exists():
        shutil.rmtree(ws)
    if mp.exists():
        mp.unlink()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    var = sys.argv[2] if len(sys.argv) > 2 else None
    if cmd == "apply":
        print(json.dumps(apply(var), indent=1))
    elif cmd == "revert":
        revert(var)
        print("reverted")
    else:
        mp = _variant(var)[2]
        print(mp.read_text() if mp.exists() else "not applied")
