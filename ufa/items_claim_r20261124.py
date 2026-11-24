"""The ``extra.items`` claim per build, dated erratum of 2026-11-24 (decision log H417, option C).

The adapters of cube_2_sauerbraten, blue_nebula, assaultcube, cube and inexor claim ``extra.items`` when the
launch config sets ``claim_items`` or the adapter fix group ``items`` is on (fix A1 of 2026-11-14,
``docs/fps-expansion/coach-v3/ADAPTER-FIXES-RECORD.md``). They write the key only when the hook's reply carries
``items``. The private rollout hook builds of 2026-11-08 send it in every observation. The repository hook
builds send none, so under the group the claim was false on those builds.

The ruling keeps the claim under the group on builds that send items, as A1 intended, and stops it on builds
known not to send them. Those builds are named below by the sha256 of the binary the launch runs (for inexor
the client, which writes the state reply). Every entry is read from a record named beside it, none is guessed.
A build that is not in the table keeps the claim of today. ``claim_items`` true keeps its meaning and always
claims. With the group off nothing here runs. The note is
``ufa/c14_pilot_runs/ITEMS-CLAIM-ERRATUM-2026-11-24.md``.

The build is told at launch from the binary the config already names, with no new input. A path under
``/mnt/<drive>`` is read and hashed from Windows directly. Any other path lies inside the WSL file system. It is
hashed with ``sha256sum`` only through a ``run_wsl`` the adapter passes from its own module, so every offline
test that stubs the adapter's ``run_wsl`` also stubs this call, and this module holds no WSL route of its own.
When no ``run_wsl`` is passed, or the hash cannot be read, the build counts as unknown and the claim of today
stays.
"""
from __future__ import annotations

import hashlib
import posixpath
import re
import shlex
from typing import Any, Callable, Mapping

from ufa.adapter_fixes import fix_on
from ufa.base import IS_WINDOWS

ERRATUM = "ITEMS-CLAIM-ERRATUM-2026-11-24 (decision log H417, option C)"
CAPS_KEY = "items_claim_build"

#: Builds known NOT to send ``items``, by the sha256 of the binary the launch runs. Static and pinned. Each
#: value names the build and the record the hash was read from. The blue_nebula rows document the per build fact
#: only. blue_nebula takes the fallback (B) of the ruling and its adapter does not read this table, because its
#: builds lie inside WSL and the extra launch call that hashing needs is refused by its frozen offline test
#: (ufa/tests/test_contract_1_4_pf_blue_nebula.py, sha256 4e0176a4, which compares every launch call).
NO_ITEMS_BUILDS: dict[str, dict[str, str]] = {
    "cube_2_sauerbraten": {
        "979b6f28f779ef5be78a68929afd38fdf5dc497194f56567aa21c7980e9498f8":
            "shared default build bin_unix/linux_64_client_ufa, repository hook "
            "(STATUS.json binary_sha256; CONTRACT-1-4-FREEZE-EXTENSION-NOTE-2026-11-24.md sections 4 and 5)",
    },
    "blue_nebula": {
        "c8ecaa158e842ce61ec10c498d3953d526f5e5b043848b2606b73598aba49bf3":
            "shared default build /root/ufa/R46012/bin and the control build /root/ufa-c14/blue_nebula/control/bin, "
            "repository hook (ADAPTER.md section 1; CONTRACT-1-4-FREEZE-NOTE.md section 9; "
            "c14-scratch/fixes-2026-11-23/p1a/pre_blue_nebula.txt rows 6 and 7)",
        "405ec9760bc2daef929e590353b0778cfd17cc81e48870b2ee85729a950fbfcc":
            "c14 build /root/ufa-c14/blue_nebula/c14/bin, c14 hook (CONTRACT-1-4-FREEZE-NOTE.md section 9; "
            "pre_blue_nebula.txt row 8; RERUN-DEFECTS-DIAGNOSIS-2026-11-24.md section B)",
    },
    "assaultcube": {
        "c7acf662a7ae0c8bf35164d9c1ce346e3cb02dc1184d5f21ffc7ad8b4b3a081e":
            "default build ac/bin_unix/linux_64_client_ufa, repository hook "
            "(work/N0041/build_pass3.log line 3; STATUS.json pass 3)",
    },
    "cube": {
        "127734175100028f5657231ba9d95680052dea1b685a99f38830966fcbc41ffe":
            "default build cube/bin_unix/cube_client_ufa, repository hook (STATUS.json look rebuild; ADAPTER.md)",
    },
    "inexor": {
        "295c55398259fc7e4c3a2dde2010d14914efea043b4dbe40ae89d680800a28fe":
            "default client /root/ufa_build/R01045/run/inexor-core-client, repository hook "
            "(work/R01045/dev/apply_pass2.log line 14; ADAPTER.md hook rebuild)",
    },
}

_MNT = re.compile(r"^/mnt/([A-Za-z])(/.*)?$")
_SHA = re.compile(r"^([0-9a-f]{64})\s")


def resolve(binary: Any, cwd: str) -> str:
    """The binary as an absolute WSL path, a relative one joined to the launch's working directory."""
    b = str(binary).replace("\\", "/")
    return posixpath.normpath(b if b.startswith("/") else posixpath.join(cwd, b))


def local_path(path: str) -> str | None:
    """A path this process can open directly, or None when the file lies inside the WSL file system."""
    if not IS_WINDOWS:
        return path
    m = _MNT.match(path)
    if not m:
        return None
    return m.group(1).upper() + ":" + (m.group(2) or "/")


def sha256_of(path: str, run_wsl: Callable[..., Any] | None = None) -> str | None:
    """sha256 of the binary at a WSL path, or None when it cannot be read. A path inside the WSL file system
    is hashed only through ``run_wsl`` when one is given. Never raises."""
    lp = local_path(path)
    if lp is not None:
        try:
            h = hashlib.sha256()
            with open(lp, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            return h.hexdigest()
        except OSError:
            return None
    if run_wsl is None:
        return None
    try:
        r = run_wsl(f"sha256sum -- {shlex.quote(path)}", timeout=120)
        m = _SHA.match(r.stdout or "")
        return m.group(1) if r.returncode == 0 and m else None
    except Exception:
        return None


def decide(game: str, config: Mapping[str, Any], fix: Any, binary: Any, cwd: str,
           run_wsl: Callable[..., Any] | None = None) -> dict[str, Any] | None:
    """Run once at launch. None keeps the claim rule of today. A dict means the group's ``extra.items`` claim
    is dropped, because the binary of this launch is a build known not to send items. Never raises."""
    try:
        if not fix_on(fix or frozenset(), "items") or (config or {}).get("claim_items"):
            return None
        path = resolve(binary, cwd)
        sha = sha256_of(path, run_wsl)
        build = NO_ITEMS_BUILDS.get(game, {}).get(sha or "")
        if build is None:
            return None
        return {"erratum": ERRATUM, "binary": path, "sha256": sha, "build": build,
                "claim": "extra.items is not claimed under the items group, this build sends no items"}
    except Exception:
        return None


def drop(caps: dict[str, Any], decision: Mapping[str, Any] | None) -> dict[str, Any]:
    """Remove the group's ``extra.items`` claim when ``decision`` says so, and record why in ``CAPS_KEY``. When
    there is no decision, or no claim to remove, ``caps`` is returned untouched."""
    ob = caps.get("obs")
    if decision and isinstance(ob, dict) and "extra.items" in ob:
        del ob["extra.items"]
        caps[CAPS_KEY] = dict(decision)
    return caps
