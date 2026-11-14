"""File and tree hashes, path forms, and the provenance of the code a process imported.

The tree hash is the F-CENSUS-C rule of the census (2026-11-11), reimplemented here word for word
so that the driver never imports ``ufa.bugs``. A test checks that both give the same hash. A path
may be a Windows path (``D:/...``), a WSL path of a Windows drive (``/mnt/d/...``, read from
Windows), or a path inside the WSL guest (``/root/...``, ``/var/tmp/...``), which is hashed by the
guest's own python3 with the same function source.
"""
from __future__ import annotations

import base64
import gc
import hashlib
import inspect
import json
import re
import subprocess
import sys
import types
from pathlib import Path
from typing import Any, Iterable

REPO = Path(__file__).resolve().parents[3]
DISTRO = "Ubuntu"

TREE_SKIP_DIRS = (".git", "__pycache__", ".pytest_cache", ".godot", ".import", ".cache", ".vite", ".vite-temp",
                  ".parcel-cache", ".turbo", ".wrangler", ".vinext", ".next", "logs", "log", "app_userdata", "xdg")
TREE_SKIP_SUFFIXES = (".pyc", ".pyo", ".log", ".tmp", ".sqlite-shm", ".sqlite-wal", ".sqlite-journal")
TREE_SKIP_NAMES = ("thumbs.db", "desktop.ini", ".ds_store")
TREE_RULE = ("tree hash F-CENSUS-C 2026-11-11: sha256 over sorted 'F/L/E<TAB>relative path<TAB>file sha256 or "
             "link text' lines, symbolic links not followed, skipping directories "
             f"{list(TREE_SKIP_DIRS)}, file suffixes {list(TREE_SKIP_SUFFIXES)} and names {list(TREE_SKIP_NAMES)}")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: str | Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def tree_digest(root, skip_dirs, skip_suffixes, skip_names, skip_rel=()):
    """F-CENSUS-C tree hash. Self contained (standard library only) because the same source is
    sent to the WSL guest's python3. ``skip_rel`` lists runtime written files (rule H34 (2))."""
    import hashlib as _h
    import os as _os
    entries = []
    counts = {"files": 0, "links": 0, "unreadable": 0, "skipped_dirs": 0, "skipped_files": 0}
    sr = set(str(p) for p in skip_rel)
    if sr:
        counts["runtime_skipped"] = 0
    sd = set(s.lower() for s in skip_dirs)
    ss = tuple(s.lower() for s in skip_suffixes)
    sn = set(s.lower() for s in skip_names)
    root = _os.path.abspath(root)
    if not _os.path.isdir(root):
        return None
    for dirpath, dirnames, filenames in _os.walk(root, followlinks=False):
        rel_dir = _os.path.relpath(dirpath, root).replace(_os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        keep = []
        for d in sorted(dirnames):
            full = _os.path.join(dirpath, d)
            if _os.path.islink(full):
                try:
                    txt = _os.readlink(full)
                except OSError:
                    txt = "unreadable link"
                entries.append((rel_dir + d, "L", str(txt).replace(chr(92), "/")))
                counts["links"] += 1
            elif d.lower() in sd:
                counts["skipped_dirs"] += 1
            else:
                keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            rel = rel_dir + f
            full = _os.path.join(dirpath, f)
            if rel in sr:
                counts["runtime_skipped"] += 1
                continue
            if f.lower() in sn or f.lower().endswith(ss):
                counts["skipped_files"] += 1
                continue
            if _os.path.islink(full):
                try:
                    txt = _os.readlink(full)
                except OSError:
                    txt = "unreadable link"
                entries.append((rel, "L", str(txt).replace(chr(92), "/")))
                counts["links"] += 1
                continue
            try:
                h = _h.sha256()
                with open(full, "rb") as fh:
                    for b in iter(lambda: fh.read(1 << 20), b""):
                        h.update(b)
                entries.append((rel, "F", h.hexdigest()))
                counts["files"] += 1
            except OSError:
                entries.append((rel, "E", "unreadable"))
                counts["unreadable"] += 1
    entries.sort(key=lambda e: e[0])
    top = _h.sha256()
    for rel, kind, val in entries:
        top.update((kind + "\t" + rel + "\t" + val + "\n").encode("utf-8"))
    return dict(counts, sha256=top.hexdigest())


def marker_scan(root, patterns, max_bytes=256 * 2 ** 20):
    """Which files under a file or a tree contain any of ``patterns``. Self contained, sent to the
    guest like ``tree_digest``. Returns {"files_scanned", "files_too_big", "hits": {pattern: [rel]}}."""
    import os as _os
    pats = [p if isinstance(p, bytes) else str(p).encode() for p in patterns]
    out = {"files_scanned": 0, "files_too_big": 0, "hits": {p.decode(): [] for p in pats}}

    def scan(full, rel):
        try:
            if _os.path.getsize(full) > max_bytes:
                out["files_too_big"] += 1
                return
            with open(full, "rb") as fh:
                data = fh.read()
        except OSError:
            return
        out["files_scanned"] += 1
        for p in pats:
            if p in data:
                lst = out["hits"][p.decode()]
                if len(lst) < 20:
                    lst.append(rel)
    if _os.path.isfile(root):
        scan(root, _os.path.basename(root))
        return out
    if not _os.path.isdir(root):
        return None
    for dirpath, dirnames, filenames in _os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d.lower() not in (".git", "__pycache__")]
        for f in filenames:
            full = _os.path.join(dirpath, f)
            if _os.path.islink(full):
                continue
            scan(full, _os.path.relpath(full, root).replace(_os.sep, "/"))
    return out


# ---------------------------------------------------------------- path forms
def canon(path: str | Path) -> str:
    """One spelling per path. Windows drive paths as 'D:/x/y', /mnt/<d>/ paths as the Windows
    spelling, guest paths unchanged."""
    s = str(path).replace("\\", "/")
    m = re.match(r"^/mnt/([a-zA-Z])/(.*)$", s)
    if m:
        return f"{m.group(1).upper()}:/{m.group(2)}".rstrip("/")
    m = re.match(r"^([a-zA-Z]):/(.*)$", s)
    if m:
        return f"{m.group(1).upper()}:/{m.group(2)}".rstrip("/")
    return s.rstrip("/") or "/"


def is_guest(path: str) -> bool:
    return canon(path).startswith("/")


def _guest(func_name: str, src: str, args: list[Any], timeout: float = 3600.0) -> Any:
    """Run ``func_name(*args)`` from ``src`` in the WSL guest's python3 and return its JSON result."""
    code = src + "\nimport json, sys\nprint(json.dumps(" + func_name + "(*json.loads(sys.stdin.readline()))))\n"
    b64 = base64.b64encode(code.encode()).decode()
    try:
        r = subprocess.run(["wsl.exe", "-d", DISTRO, "-u", "root", "--exec", "python3", "-c",
                            "import base64,sys;exec(base64.b64decode(sys.argv[1]).decode())", b64],
                           input=json.dumps(args) + "\n", capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None


_KIND_SRC = ("def k(p):\n import os\n"
             " return 'file' if os.path.isfile(p) else ('tree' if os.path.isdir(p) else None)\n")
_HASH_SRC = ("\ndef h(p, sd, ss, sn, sr):\n import os, hashlib\n"
             " if os.path.isfile(p):\n  x = hashlib.sha256()\n  f = open(p, 'rb')\n"
             "  for b in iter(lambda: f.read(1 << 20), b''):\n   x.update(b)\n"
             "  return {'kind': 'file', 'sha256': x.hexdigest()}\n"
             " d = tree_digest(p, sd, ss, sn, sr)\n return None if d is None else dict(d, kind='tree')\n")


def path_kind(path: str) -> str | None:
    """'file', 'tree' or None (missing) for any path form."""
    c = canon(path)
    if is_guest(c):
        return _guest("k", _KIND_SRC, [c], timeout=120)
    p = Path(c)
    return "file" if p.is_file() else ("tree" if p.is_dir() else None)


def hash_any(path: str, skip_rel: Iterable[str] = ()) -> dict[str, Any] | None:
    """{'kind', 'sha256', counts...} for a file or a tree, or None when it is missing."""
    c = canon(path)
    if is_guest(c):
        return _guest("h", inspect.getsource(tree_digest) + _HASH_SRC,
                      [c, list(TREE_SKIP_DIRS), list(TREE_SKIP_SUFFIXES), list(TREE_SKIP_NAMES), list(skip_rel)])
    p = Path(c)
    if p.is_file():
        return {"kind": "file", "sha256": sha256_file(p)}
    d = tree_digest(str(p), TREE_SKIP_DIRS, TREE_SKIP_SUFFIXES, TREE_SKIP_NAMES, list(skip_rel))
    return None if d is None else dict(d, kind="tree")


def scan_any(path: str, patterns: Iterable[bytes | str]) -> dict[str, Any] | None:
    c = canon(path)
    pats = [p.decode() if isinstance(p, bytes) else str(p) for p in patterns]
    if is_guest(c):
        return _guest("marker_scan", inspect.getsource(marker_scan), [c, pats])
    return marker_scan(c, pats)


# ---------------------------------------------------------------- provenance
def imported_code(roots: Iterable[Path] = (REPO,)) -> dict[str, str]:
    """sha256 of the source file of every module object this process holds whose file lies under
    one of ``roots``. Modules loaded with ``spec_from_file_location`` and never put in
    ``sys.modules`` are found too, through the garbage collector's list of module objects."""
    rs = [str(Path(r).resolve()).lower() for r in roots]
    files: dict[str, str] = {}
    mods = list(sys.modules.values()) + [o for o in gc.get_objects() if isinstance(o, types.ModuleType)]
    for m in mods:
        f = getattr(m, "__file__", None)
        if not f:
            continue
        try:
            fp = str(Path(f).resolve())
        except OSError:
            continue
        if not any(fp.lower().startswith(r) for r in rs) or fp in files:
            continue
        try:
            files[fp] = sha256_file(fp)
        except OSError:
            files[fp] = "unreadable"
    out = {}
    for fp, h in files.items():
        try:
            key = Path(fp).relative_to(REPO).as_posix()
        except ValueError:
            key = fp.replace("\\", "/")
        out[key] = h
    return dict(sorted(out.items()))


def provenance_digest(code: dict[str, str]) -> str:
    return sha256_bytes(json.dumps(code, sort_keys=True).encode())


def manifest_digest(root, skip_dirs=()):
    """A manifest of a folder, path, size and modified time of every file, with its hash. Self
    contained, sent to the guest like ``tree_digest``. The entries are kept so that a change can be
    named by path (closure N1)."""
    import hashlib as _h
    import os as _os
    root = _os.path.abspath(root)
    if _os.path.isfile(root):
        st = _os.stat(root)
        ent = {".": [st.st_size, st.st_mtime_ns]}
        return {"sha256": _h.sha256(("./\t%d\t%d\n" % (st.st_size, st.st_mtime_ns)).encode()).hexdigest(),
                "files": 1, "entries": ent}
    if not _os.path.isdir(root):
        return None
    sd = set(s.lower() for s in skip_dirs)
    ent = {}
    for dp, dn, fn in _os.walk(root, followlinks=False):
        dn[:] = [d for d in dn if d.lower() not in sd]
        rel = _os.path.relpath(dp, root).replace(_os.sep, "/")
        for f in fn:
            full = _os.path.join(dp, f)
            try:
                st = _os.lstat(full)
            except OSError:
                continue
            ent[(f if rel == "." else rel + "/" + f)] = [st.st_size, st.st_mtime_ns]
    rows = sorted("%s\t%d\t%d" % (k, v[0], v[1]) for k, v in ent.items())
    return {"sha256": _h.sha256(("\n".join(rows) + "\n").encode("utf-8")).hexdigest(), "files": len(ent),
            "entries": ent}


def manifest_diff(before, after):
    """Paths changed, added and removed between two manifests (by size and modified time)."""
    b = (before or {}).get("entries") or {}
    a = (after or {}).get("entries") or {}
    return {"changed": sorted(k for k in a if k in b and list(a[k]) != list(b[k])),
            "added": sorted(k for k in a if k not in b), "removed": sorted(k for k in b if k not in a)}


def manifest_any(path: str, skip_dirs: Iterable[str] = ()) -> dict[str, Any] | None:
    c = canon(path)
    if is_guest(c):
        return _guest("manifest_digest", inspect.getsource(manifest_digest), [c, list(skip_dirs)])
    return manifest_digest(c, list(skip_dirs))


def state_op(op, folders, snap_root, skip_dirs, skip_suffixes, skip_names, cap_bytes, cap_files):
    """Section 26, P0-1. Self contained, sent to the guest like ``tree_digest``.

    ``folders`` is a list of [path, mode]. Mode "all" (a home or a prefix) copies every file. Mode
    "unpinned" (a hook only root, pinned by its tree hash) copies only the files the tree rule skips,
    because a change anywhere else already voids the game. Directories ``.git``, ``logs`` and ``log`` are
    never walked, as the manifests do not walk them.

    op "snapshot" writes the copies and ``snapshot.json`` under ``snap_root`` and returns its hash.
    op "restore" puts back every copied file that differs, removes every file and folder that is not in
    the snapshot, then walks again and compares. A file that differs and has no copy is unrestorable.
    op "diff" only compares. Returns a JSON ready dict with ``ok``."""
    import hashlib as _h
    import json as _j
    import os as _os
    import shutil as _sh
    never = {".git", "logs", "log"}
    sd = set(x.lower() for x in skip_dirs) - never
    ss = tuple(x.lower() for x in skip_suffixes if x.lower() != ".log")
    sn = set(x.lower() for x in skip_names)

    def walk(root):
        files, links, dirs = {}, {}, []
        if _os.path.isfile(root) or _os.path.islink(root):
            st = _os.lstat(root)
            return {".": [st.st_size, st.st_mtime_ns]}, {}, []
        if not _os.path.isdir(root):
            return None, None, None
        for dp, dn, fn in _os.walk(root, followlinks=False):
            dn[:] = [d for d in dn if d.lower() not in never]
            rel = _os.path.relpath(dp, root).replace(_os.sep, "/")
            for d in dn:
                full = _os.path.join(dp, d)
                r = d if rel == "." else rel + "/" + d
                if _os.path.islink(full):
                    links[r] = _os.readlink(full)
                else:
                    dirs.append(r)
            for f in fn:
                full = _os.path.join(dp, f)
                r = f if rel == "." else rel + "/" + f
                try:
                    st = _os.lstat(full)
                except OSError:
                    continue
                if _os.path.islink(full):
                    links[r] = _os.readlink(full)
                else:
                    files[r] = [st.st_size, st.st_mtime_ns]
        return files, links, sorted(dirs)

    def unpinned(rel):
        parts = rel.lower().split("/")
        return (any(p in sd for p in parts[:-1]) or parts[-1].endswith(ss) or parts[-1] in sn)

    def sha(path):
        h = _h.sha256()
        with open(path, "rb") as fh:
            for b in iter(lambda: fh.read(1 << 20), b""):
                h.update(b)
        return h.hexdigest()

    meta_p = _os.path.join(snap_root, "snapshot.json")
    if op == "snapshot":
        if _os.path.exists(meta_p):
            return {"ok": False, "why": "a snapshot exists already, it is never replaced"}
        meta = {"folders": [], "cap_bytes": cap_bytes, "cap_files": cap_files}
        total_b = total_n = 0
        for i, (root, mode) in enumerate(folders):
            files, links, dirs = walk(root)
            if files is None:
                meta["folders"].append({"path": root, "mode": mode, "missing": True})
                continue
            copied = {}
            for rel, (size, _mt) in files.items():
                if rel == "." or (mode == "unpinned" and not unpinned(rel)):
                    continue
                total_b += size
                total_n += 1
                if total_b > cap_bytes or total_n > cap_files:
                    return {"ok": False, "why": "the files the game can write are too many or too large to "
                                                "snapshot (%d files, %d bytes so far)" % (total_n, total_b)}
                src = _os.path.join(root, rel)
                dst = _os.path.join(snap_root, str(i), rel)
                _os.makedirs(_os.path.dirname(dst), exist_ok=True)
                _sh.copy2(src, dst)
                copied[rel] = sha(dst)
            meta["folders"].append({"path": root, "mode": mode, "files": files, "links": links, "dirs": dirs,
                                    "copied": copied})
        _os.makedirs(snap_root, exist_ok=True)
        with open(meta_p, "w", encoding="utf-8") as fh:
            _j.dump(meta, fh, sort_keys=True)
        return {"ok": True, "sha256": sha(meta_p), "copied_files": total_n, "copied_bytes": total_b,
                "folders": len(folders)}
    if not _os.path.exists(meta_p):
        return {"ok": False, "why": "no snapshot"}
    with open(meta_p, encoding="utf-8") as fh:
        meta = _j.load(fh)
    out = {"ok": True, "sha256": sha(meta_p), "restored": [], "removed": [], "unrestorable": [], "mismatch": []}
    for i, f in enumerate(meta["folders"]):
        root = f["path"]
        if f.get("missing"):
            continue
        files, links, dirs = walk(root)
        if files is None:
            out["unrestorable"].append(root + " is gone")
            continue
        if op == "restore":
            for rel in sorted(set(files) - set(f["files"])):
                _os.remove(_os.path.join(root, rel))
                out["removed"].append(root + "/" + rel)
            for rel in sorted(set(links) - set(f["links"])):
                _os.remove(_os.path.join(root, rel))
                out["removed"].append(root + "/" + rel)
            for rel, want in f["files"].items():
                if files.get(rel) == want:
                    continue
                if rel in f["copied"]:
                    src = _os.path.join(snap_root, str(i), rel)
                    if sha(src) != f["copied"][rel]:
                        out["unrestorable"].append(root + "/" + rel + " (the snapshot copy changed)")
                        continue
                    dst = _os.path.join(root, rel)
                    _os.makedirs(_os.path.dirname(dst) or ".", exist_ok=True)
                    _sh.copy2(src, dst)
                    out["restored"].append(root + "/" + rel)
                else:
                    out["unrestorable"].append(root + "/" + rel)
            for rel in sorted(set(dirs) - set(f["dirs"]), key=len, reverse=True):
                try:
                    _os.rmdir(_os.path.join(root, rel))
                    out["removed"].append(root + "/" + rel + "/")
                except OSError:
                    pass
            files, links, dirs = walk(root)
        for rel in sorted(set(files) | set(f["files"])):
            if files.get(rel) != f["files"].get(rel):
                out["mismatch"].append(root + "/" + rel)
        for rel in sorted(set(links) | set(f["links"])):
            if links.get(rel) != f["links"].get(rel):
                out["mismatch"].append(root + "/" + rel + " (link)")
        for rel in sorted(set(dirs) ^ set(f["dirs"])):
            out["mismatch"].append(root + "/" + rel + "/")
    out["ok"] = not out["mismatch"] and not out["unrestorable"]
    for k in ("restored", "removed", "unrestorable", "mismatch"):
        out[k + "_count"] = len(out[k])
        out[k] = out[k][:200]
    return out


def state_any(op, folders, snap_root, cap_bytes=4 * 1024 ** 3, cap_files=200000, timeout=7200.0):
    """``state_op`` on this machine or, for guest folders and a guest snapshot root, in the guest."""
    args = [op, [[canon(p), m] for p, m in folders], snap_root, list(TREE_SKIP_DIRS), list(TREE_SKIP_SUFFIXES),
            list(TREE_SKIP_NAMES), cap_bytes, cap_files]
    if is_guest(snap_root):
        return _guest("state_op", inspect.getsource(state_op), args, timeout=timeout)
    return state_op(*args)
