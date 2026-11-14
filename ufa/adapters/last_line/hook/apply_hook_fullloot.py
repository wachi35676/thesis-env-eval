"""Build the opt in full loot harness of Last Line (uid R49685) into its OWN dated tree, 2026-11-15.

Used only when the adapter config key ``prelude_full_loot`` is true. The census build
(``apply_hook.apply``, D:\\fps-slr\\adapters\\work\\R49685) is never read for writing and never
rebuilt from here, and this module refuses to write into it or into any tree that
docs/fps-expansion/coach-v3/LAUNCH-SETTINGS.json pins.

``apply`` copies the pristine game ``src/`` tree (read only) to WORK\\src, adds
``src/ufa/harness.ts`` (the generated ``ufa_harness_fullloot.ts``, checked against
``fullloot_patch.render`` of the frozen census harness) and ``src/ufa/prelude_loot.ts``, and
bundles it with the pristine tree's own esbuild binary into WORK\\harness.mjs. No download and
no game process. A manifest with sha256 of each input and of the bundle is written beside it.

    python -m ufa.adapters.last_line.hook.apply_hook_fullloot apply|status
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from ufa.adapters.last_line.hook import apply_hook, fullloot_patch

HERE = Path(__file__).resolve().parent
PRISTINE = apply_hook.PRISTINE
ESBUILD = apply_hook.ESBUILD
WORK = Path(r"D:\fps-slr\adapters\work\R49685-fullloot-2026-11-15")
REPO = HERE.parents[3]
LAUNCH_SETTINGS = REPO / "docs" / "fps-expansion" / "coach-v3" / "LAUNCH-SETTINGS.json"


def bundle_path(work: Path | None = None) -> Path:
    return (work or WORK) / "harness.mjs"


def manifest_path(work: Path | None = None) -> Path:
    return (work or WORK) / "hook_manifest.json"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _norm(p: str | Path) -> str:
    return str(p).replace("\\", "/").rstrip("/").lower()


def frozen_roots() -> list[str]:
    """Every tree or file pinned by LAUNCH-SETTINGS.json, plus the census working copy."""
    roots = [_norm(apply_hook.WORK)]
    try:
        data = json.loads(LAUNCH_SETTINGS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return roots

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("root"), str):
                roots.append(_norm(o["root"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(data)
    return roots


def check_target(work: Path) -> None:
    """Refuse a target that is, contains, or lies inside a frozen tree."""
    w = _norm(work)
    for r in frozen_roots():
        if w == r or w.startswith(r + "/") or r.startswith(w + "/"):
            raise RuntimeError(f"refused: {work} overlaps the frozen tree {r}")


def harness_text() -> str:
    """The generated harness, which must equal render() of the frozen census harness."""
    want = fullloot_patch.render(fullloot_patch.census_text())
    got = fullloot_patch.STORED.read_bytes().decode("utf-8")
    if got != want:
        raise RuntimeError("ufa_harness_fullloot.ts differs from fullloot_patch.render of the census harness; "
                           "run python -m ufa.adapters.last_line.hook.fullloot_patch")
    return got


def apply(work: Path | None = None, pristine: Path | None = None, esbuild: Path | None = None) -> dict:
    work = Path(work or WORK)
    pristine = Path(pristine or PRISTINE)
    esbuild = Path(esbuild or ESBUILD)
    check_target(work)
    harness = harness_text().encode("utf-8")
    rules = fullloot_patch.RULES.read_bytes()
    want = {"pristine_tree_sha256": apply_hook._tree_sha(pristine / "src"),
            "census_harness_sha256": fullloot_patch.CENSUS_SHA256,
            "harness_sha256": _sha(harness), "prelude_loot_sha256": _sha(rules)}
    man, bun = manifest_path(work), bundle_path(work)
    if man.exists() and bun.exists():
        m = json.loads(man.read_text())
        if all(m.get(k) == v for k, v in want.items()) and m.get("bundle_sha256") == _sha(bun.read_bytes()):
            return m
    src = work / "src"
    if src.exists():
        shutil.rmtree(src)
    work.mkdir(parents=True, exist_ok=True)
    shutil.copytree(pristine / "src", src)
    (src / "ufa").mkdir(exist_ok=True)
    (src / "ufa" / "harness.ts").write_bytes(harness)
    (src / "ufa" / "prelude_loot.ts").write_bytes(rules)
    if not esbuild.exists():
        raise RuntimeError(f"esbuild binary not found at {esbuild}")
    r = subprocess.run([str(esbuild), str(src / "ufa" / "harness.ts"), "--bundle", "--platform=node",
                        "--format=esm", "--target=node22", f"--outfile={bun}", "--log-level=warning"],
                       capture_output=True, text=True, cwd=str(work))
    if r.returncode != 0:
        raise RuntimeError(f"esbuild failed: {r.stderr[:2000]}")
    m = {"pristine": str(pristine), "work": str(src), "bundle": str(bun), **want,
         "bundle_sha256": _sha(bun.read_bytes()), "work_tree_sha256": apply_hook._tree_sha(src),
         "variant": "prelude_full_loot", "date": "2026-11-15"}
    man.write_text(json.dumps(m, indent=1))
    return m


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        print(json.dumps(apply(), indent=1))
    else:
        mp = manifest_path()
        print(mp.read_text() if mp.exists() else "not built")
