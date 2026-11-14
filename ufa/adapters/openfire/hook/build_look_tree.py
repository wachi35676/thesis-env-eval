"""Build the OpenFire smooth look tree as a NEW dated sibling of the Round 0 hook only tree.

    python ufa/adapters/openfire/hook/build_look_tree.py            # dry run, writes nothing
    python ufa/adapters/openfire/hook/build_look_tree.py --write    # builds the sibling

Steps. (1) Hash the source tree with the round driver's own rule (``hash_any``) and require
the root recorded in LAUNCH-SETTINGS.json. (2) Require its bridge to be the frozen bridge.
(3) Derive the new bridge from the frozen text (``look_hook.patched_bridge_text``) and
require it to equal the audited copy in ``hook/of_bridge.gd``. (4) With ``--write``: refuse
if the destination exists, copy the source tree whole, overwrite ``bridge/of_bridge.gd``
only, then hash source (must be unchanged) and destination, list every file that differs
and write ``<dst>.BUILD.json`` beside it. No game is started, nothing is downloaded and no
engine binary is built: Godot loads GDScript as source.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
TREES = Path("D:/fps-slr/adapters/work/R12912/bugs/rollout-2026-11-08/trees")
SRC = TREES / "hook_only-2026-11-14"
SRC_ROOT_SHA256 = "44df2f45ce5abbc44843bd2a13cc423091d2fd2dc940941d0a1fff6826590b7b"
DST = TREES / "hook_look-2026-11-15"
BRIDGE_REL = "bridge/of_bridge.gd"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _files(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def main(argv: list[str]) -> int:
    write = "--write" in argv
    lh = _load("of_look_hook", HERE.parent / "look_hook.py")
    hashing = _load("ufa_rounds_hashing", REPO / "ufa" / "coach" / "rounds" / "hashing.py")
    src_hash = hashing.hash_any(str(SRC))
    assert src_hash and src_hash["sha256"] == SRC_ROOT_SHA256, ("source tree root changed", src_hash)
    src_bridge = (SRC / BRIDGE_REL).read_bytes()
    assert hashlib.sha256(src_bridge).hexdigest() == lh.FROZEN_BRIDGE_SHA256, "source bridge is not frozen"
    new_text = lh.patched_bridge_text(src_bridge.decode("utf-8"))
    new_bytes = new_text.encode("utf-8")
    assert new_bytes == lh.LOOK_BRIDGE.read_bytes(), "derived bridge differs from hook/of_bridge.gd"
    assert hashlib.sha256(new_bytes).hexdigest() == lh.LOOK_BRIDGE_SHA256
    report = {"source": str(SRC), "source_root_sha256": SRC_ROOT_SHA256, "destination": str(DST),
              "bridge_before": lh.FROZEN_BRIDGE_SHA256, "bridge_after": lh.LOOK_BRIDGE_SHA256,
              "written": False}
    if write:
        assert not DST.exists(), f"{DST} exists; a dated tree is never rewritten"
        before = _files(SRC)
        shutil.copytree(SRC, DST, symlinks=True)
        (DST / BRIDGE_REL).write_bytes(new_bytes)
        after = _files(DST)
        diff = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        assert diff == [BRIDGE_REL], diff
        src_again = hashing.hash_any(str(SRC))
        assert src_again["sha256"] == SRC_ROOT_SHA256, "source tree changed during the build"
        dst_hash = hashing.hash_any(str(DST))
        report.update(written=True, files_differing=diff, destination_root=dst_hash,
                      source_root_after=src_again["sha256"], file_count=len(after))
        Path(str(DST) + ".BUILD.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
