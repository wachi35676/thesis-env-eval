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
    out = {"files_scanned": 0, "files_too_big": 0, "files_unreadable": 0, "hits": {p.decode(): [] for p in pats}}

    keep = max(len(p) for p in pats) - 1 if pats else 0

    def scan(full, rel):
        # section 32: read in pieces with an overlap, so a file of any size can be scanned when max_bytes is None
        found = set()
        try:
            if max_bytes is not None and _os.path.getsize(full) > max_bytes:
                out["files_too_big"] += 1
                return
            with open(full, "rb") as fh:
                tail = b""
                for b in iter(lambda: fh.read(1 << 22), b""):
                    data = tail + b
                    for p in pats:
                        if p in data:
                            found.add(p)
                    tail = data[-keep:] if keep else b""
        except OSError:
            out["files_unreadable"] += 1             # section 32: an unreadable file is counted, never skipped
            return
        out["files_scanned"] += 1
        for p in found:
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


def scan_any(path: str, patterns: Iterable[bytes | str], max_bytes: int | None = 256 * 2 ** 20) -> dict[str, Any] | None:
    c = canon(path)
    pats = [p.decode() if isinstance(p, bytes) else str(p) for p in patterns]
    if is_guest(c):
        return _guest("marker_scan", inspect.getsource(marker_scan), [c, pats, max_bytes])
    return marker_scan(c, pats, max_bytes)


_MANY_SRC = ("\ndef many(paths, sd, ss, sn, pats):\n import os, hashlib\n out = {}\n"
             " for p in paths:\n  r = {}\n"
             "  if os.path.isfile(p):\n   x = hashlib.sha256()\n   try:\n    f = open(p, 'rb')\n"
             "    for b in iter(lambda: f.read(1 << 20), b''):\n     x.update(b)\n    r = {'kind': 'file', 'sha256': x.hexdigest()}\n"
             "   except OSError:\n    r = {'kind': 'file', 'sha256': None}\n"
             "  elif os.path.isdir(p):\n   d = tree_digest(p, sd, ss, sn, [])\n   r = dict(d, kind='tree')\n"
             "  else:\n   r = {'kind': None, 'sha256': None}\n"
             "  if pats is not None and r.get('sha256'):\n   r['scan'] = marker_scan(p, pats, None)\n"
             "  out[p] = r\n return out\n")


def many_any(paths: list[str], patterns: Iterable[bytes | str] | None = None) -> dict[str, Any]:
    """Section 32 item 6. The tree hash (or file hash) of many paths, and when ``patterns`` is given a marker
    scan of every byte of each, in one guest call for the guest paths. Returns {canonical path: row}."""
    pats = None if patterns is None else [p.decode() if isinstance(p, bytes) else str(p) for p in patterns]
    host = [canon(p) for p in paths if not is_guest(p)]
    guest = [canon(p) for p in paths if is_guest(p)]
    out: dict[str, Any] = {}
    sd, ss, sn = list(TREE_SKIP_DIRS), list(TREE_SKIP_SUFFIXES), list(TREE_SKIP_NAMES)
    if host:
        ns: dict[str, Any] = {}
        exec(inspect.getsource(tree_digest) + inspect.getsource(marker_scan) + _MANY_SRC, ns)   # noqa: S102
        out.update(ns["many"](host, sd, ss, sn, pats))
    if guest:
        got = _guest("many", inspect.getsource(tree_digest) + inspect.getsource(marker_scan) + _MANY_SRC,
                     [guest, sd, ss, sn, pats], timeout=3600)
        for p in guest:
            out[p] = (got or {}).get(p) or {"kind": None, "sha256": None, "why": "the guest call did not answer"}
    return out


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


STATE_RULES = "sections 28 and 31"


def state_op(op, folders, snap_root, skip_dirs, skip_suffixes, skip_names, cap_bytes, cap_files, rules=None):
    """Sections 26.1 and 28. Self contained, sent to the guest like ``tree_digest``.

    ``folders`` is a list of [path, mode]. Mode "all" (a home or a prefix) copies every file. Mode
    "hook" (a hook only root, section 31) copies every file too, and reports a put back file that the
    tree hash pins in ``restored_pinned``. Mode "unpinned" (the rule of sections 26 to 30, kept for the
    snapshots written under it) copies only the files the tree rule skips. Directories ``.git``,
    ``logs`` and ``log`` are never walked.

    Section 28 rules.
    (1) A file whose name ends in ``.log`` is a log. Logs are copied, put back where possible and reported,
        and they never enter the comparison or the restorable verdict.
    (2) A listed folder inside another listed folder is walked only as itself. The outer walk stops at it.
    (3) A symbolic link, a junction or any other reparse point is never followed. It is recorded with its
        target text, compared as a link, and never created, changed or removed. A link that appears,
        disappears or changes makes the state not restorable. Every path the restore deletes or writes is
        checked to lie inside its declared root with no link on the way, and a path that does not stops
        the operation.

    op "snapshot" writes the copies and ``snapshot.json`` under ``snap_root`` and returns its hash.
    op "restore" puts back every copied file that differs and removes every file and folder that is not
    in the snapshot, then walks again and compares. op "diff" only compares. op "check" tests whether the
    relative path ``snap_root`` lies safely inside the first folder (for the tests)."""
    import hashlib as _h
    import json as _j
    import os as _os
    import shutil as _sh
    import stat as _st
    never = {".git", "logs", "log"}
    sd = set(x.lower() for x in skip_dirs) - never
    ss = tuple(x.lower() for x in skip_suffixes)
    sn = set(x.lower() for x in skip_names)

    def is_link(path, st=None):
        try:
            st = st or _os.lstat(path)
        except OSError:
            return False
        if _st.S_ISLNK(st.st_mode):
            return True
        if getattr(st, "st_file_attributes", 0) & 0x400:          # FILE_ATTRIBUTE_REPARSE_POINT
            return True
        j = getattr(_os.path, "isjunction", None)
        return bool(j and j(path))

    def link_text(path):
        """Section 31. A reparse point that is not a symbolic link or a junction (for example the WSL
        symbolic link tag 0xA000001D on an NTFS drive) makes ``readlink`` raise ValueError. It is still a
        link, recorded by its tag, and never followed."""
        try:
            return _os.readlink(path)
        except (OSError, ValueError):
            try:
                tag = getattr(_os.lstat(path), "st_reparse_tag", 0)
            except OSError:
                tag = 0
            return "<reparse point tag 0x%x>" % tag if tag else "<reparse point>"

    def is_log(rel):
        return rel.lower().endswith(".log")

    def real(p):
        return _os.path.normcase(_os.path.realpath(p))

    def inside(root, rel):
        """The path lies under ``root``, no part of the way is a link, and it resolves under ``root``."""
        if rel in ("", ".") or _os.path.isabs(rel) or ".." in rel.replace("\\", "/").split("/"):
            return False
        cur = root
        for part in rel.replace("\\", "/").split("/")[:-1]:
            cur = _os.path.join(cur, part)
            if _os.path.lexists(cur) and is_link(cur):
                return False
        full = _os.path.join(root, rel)
        parent = real(_os.path.dirname(full))
        r = real(root)
        return parent == r or parent.startswith(r.rstrip("\\/") + _os.sep)

    class Unsafe(Exception):
        pass

    def guard(root, rel):
        if not inside(root, rel):
            raise Unsafe("refused to touch %r: it is not plainly inside %r" % (rel, root))

    if op == "check":
        return {"ok": inside(folders[0][0], snap_root)}

    roots = [r for r, _m in folders]

    def nested_under(root):
        """Relative paths of the other listed folders that lie inside ``root``."""
        out = set()
        rr = _os.path.normcase(_os.path.abspath(root)).rstrip("\\/")
        for o in roots:
            oo = _os.path.normcase(_os.path.abspath(o)).rstrip("\\/")
            if oo != rr and oo.startswith(rr + _os.sep):
                out.add(oo[len(rr) + 1:].replace(_os.sep, "/"))
        return out

    def walk(root):
        """Files, links and folders of one root, never entering a link, a never folder or a nested root."""
        files, links, dirs = {}, {}, []
        if _os.path.lexists(root) and is_link(root):
            return {}, {".": link_text(root)}, []
        if _os.path.isfile(root):
            st = _os.lstat(root)
            return {".": [st.st_size, st.st_mtime_ns]}, {}, []
        if not _os.path.isdir(root):
            return None, None, None
        skip = nested_under(root)
        stack = [""]
        while stack:
            rel = stack.pop()
            base = _os.path.join(root, rel) if rel else root
            try:
                ents = list(_os.scandir(base))
            except OSError:
                continue
            for e in ents:
                r = e.name if not rel else rel + "/" + e.name
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if is_link(e.path, st):
                    links[r] = link_text(e.path)
                elif _st.S_ISDIR(st.st_mode):
                    if e.name.lower() in never or r in skip:
                        continue
                    dirs.append(r)
                    stack.append(r)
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

    def same(root, f, rel, now):
        """Sections 28 and 30. A file the snapshot holds a copy of (the set the game can write and the
        restore puts back) is the same only when its size and content hash equal the copy's, whatever its
        modified time, so a rewrite that keeps size and time is seen. Any other file, a part of a hook only
        root the tree hash pins and the restore never writes, is compared by size and modified time only."""
        want = f["files"].get(rel)
        if rel not in f["copied"]:
            return now == want
        if now is None or want is None or now[0] != want[0]:
            return False
        try:
            return sha(_os.path.join(root, rel)) == f["copied"][rel]
        except OSError:
            return False

    meta_p = _os.path.join(snap_root, "snapshot.json")
    try:
        if op == "snapshot":
            if _os.path.exists(meta_p):
                return {"ok": False, "why": "a snapshot exists already, it is never replaced"}
            meta = {"folders": [], "cap_bytes": cap_bytes, "cap_files": cap_files, "rules": rules or "sections 28 and 31"}
            total_b = total_n = 0
            for i, (root, mode) in enumerate(folders):
                files, links, dirs = walk(root)
                if files is None:
                    meta["folders"].append({"path": root, "mode": mode, "missing": True})
                    continue
                copied = {}
                for rel, (size, _mt) in files.items():
                    if rel == "." or (mode == "unpinned" and not unpinned(rel) and not is_log(rel)):
                        continue
                    total_b += size
                    total_n += 1
                    if total_b > cap_bytes or total_n > cap_files:
                        return {"ok": False, "why": "the files the game can write are too many or too large to "
                                                    "snapshot (%d files, %d bytes so far)" % (total_n, total_b)}
                    dst = _os.path.join(snap_root, str(i), rel)
                    _os.makedirs(_os.path.dirname(dst), exist_ok=True)
                    _sh.copy2(_os.path.join(root, rel), dst)
                    copied[rel] = sha(dst)
                meta["folders"].append({"path": root, "mode": mode, "files": files, "links": links, "dirs": dirs,
                                        "copied": copied})
            _os.makedirs(snap_root, exist_ok=True)
            with open(meta_p, "w", encoding="utf-8") as fh:
                _j.dump(meta, fh, sort_keys=True)
            n_links = sum(len(f.get("links") or {}) for f in meta["folders"])
            return {"ok": True, "sha256": sha(meta_p), "copied_files": total_n, "copied_bytes": total_b,
                    "folders": len(folders), "links": n_links}
        if not _os.path.exists(meta_p):
            return {"ok": False, "why": "no snapshot"}
        with open(meta_p, encoding="utf-8") as fh:
            meta = _j.load(fh)
        if rules is not None and meta.get("rules") != rules:
            return {"ok": False, "why": "the snapshot was written under the rules %r, this code restores under %r "
                                        "(section 32)" % (meta.get("rules"), rules)}
        out = {"ok": True, "sha256": sha(meta_p), "restored": [], "removed": [], "unrestorable": [],
               "mismatch": [], "logs_reset": [], "logs_not_reset": [], "links_changed": [], "restored_pinned": []}
        for i, f in enumerate(meta["folders"]):
            root = f["path"]
            if f.get("missing"):
                if _os.path.lexists(root):
                    out["unrestorable"].append(root + " (missing at the snapshot, present now)")
                continue
            files, links, dirs = walk(root)
            if files is None:
                out["unrestorable"].append(root + " is gone")
                continue
            for rel in sorted(set(links) | set(f["links"])):
                if links.get(rel) != f["links"].get(rel):
                    out["links_changed"].append(root + "/" + rel)
            if op == "restore" and not out["links_changed"]:
                for rel in sorted(set(files) - set(f["files"])):
                    guard(root, rel)
                    try:
                        _os.remove(_os.path.join(root, rel))
                        out["removed"].append(root + "/" + rel)
                    except OSError as e:
                        (out["logs_not_reset"] if is_log(rel) else out["unrestorable"]).append(
                            "%s/%s (%s)" % (root, rel, type(e).__name__))
                for rel, want in f["files"].items():
                    if same(root, f, rel, files.get(rel)):
                        continue
                    if rel in f["copied"]:
                        src = _os.path.join(snap_root, str(i), rel)
                        if sha(src) != f["copied"][rel]:
                            out["unrestorable"].append(root + "/" + rel + " (the snapshot copy changed)")
                            continue
                        guard(root, rel)
                        try:
                            dst = _os.path.join(root, rel)
                            _os.makedirs(_os.path.dirname(dst) or ".", exist_ok=True)
                            _sh.copy2(src, dst)
                            (out["logs_reset"] if is_log(rel) else out["restored"]).append(root + "/" + rel)
                            if f.get("mode") == "hook" and not is_log(rel) and not unpinned(rel):
                                out["restored_pinned"].append(root + "/" + rel)
                        except OSError as e:
                            (out["logs_not_reset"] if is_log(rel) else out["unrestorable"]).append(
                                "%s/%s (%s)" % (root, rel, type(e).__name__))
                    elif is_log(rel):
                        out["logs_not_reset"].append(root + "/" + rel + " (no copy)")
                    else:
                        out["unrestorable"].append(root + "/" + rel)
                for rel in sorted(set(dirs) - set(f["dirs"]), key=len, reverse=True):
                    guard(root, rel + "/x")
                    try:
                        _os.rmdir(_os.path.join(root, rel))
                        out["removed"].append(root + "/" + rel + "/")
                    except OSError:
                        pass
                files, links, dirs = walk(root)
            for rel in sorted(set(files) | set(f["files"])):
                if is_log(rel):
                    continue
                if not same(root, f, rel, files.get(rel)):
                    out["mismatch"].append(root + "/" + rel)
            for rel in sorted(set(dirs) ^ set(f["dirs"])):
                out["mismatch"].append(root + "/" + rel + "/")
        out["ok"] = not out["mismatch"] and not out["unrestorable"] and not out["links_changed"]
        for k in ("restored", "removed", "unrestorable", "mismatch", "logs_reset", "logs_not_reset", "links_changed",
                  "restored_pinned"):
            out[k + "_count"] = len(out[k])
            out[k] = out[k][:200]
        return out
    except Unsafe as e:
        return {"ok": False, "why": "unsafe path, nothing further was touched: " + str(e), "unsafe": True}
    except OSError as e:
        return {"ok": False, "why": "%s: %s" % (type(e).__name__, e)}


def state_any(op, folders, snap_root, cap_bytes=4 * 1024 ** 3, cap_files=200000, timeout=7200.0):
    """``state_op`` on this machine or, for guest folders and a guest snapshot root, in the guest."""
    args = [op, [[canon(p), m] for p, m in folders], snap_root, list(TREE_SKIP_DIRS), list(TREE_SKIP_SUFFIXES),
            list(TREE_SKIP_NAMES), cap_bytes, cap_files, STATE_RULES]
    if is_guest(snap_root):
        return _guest("state_op", inspect.getsource(state_op), args, timeout=timeout)
    return state_op(*args)


# ---------------------------------------------------------------- section 32
def find_copies(root, wants):
    """Section 32 item 4. Files under ``root`` whose raw bytes equal one of the wanted forms. ``wants`` maps a
    key to [[size, sha256], ...]. Only files of a wanted size are read. Links are never followed and the
    folders ``.git`` are not walked. Self contained, sent to the guest like ``tree_digest``. Returns
    {key: [[relative path, sha256], ...]} or None when the root is missing."""
    import hashlib as _h
    import os as _os
    if not _os.path.isdir(root):
        return None
    by_size = {}
    for k, forms in wants.items():
        for size, sha in forms:
            by_size.setdefault(int(size), []).append((k, sha))
    out = {k: [] for k in wants}
    for dp, dn, fn in _os.walk(root, followlinks=False):
        dn[:] = [d for d in dn if d.lower() != ".git" and not _os.path.islink(_os.path.join(dp, d))]
        for f in fn:
            full = _os.path.join(dp, f)
            try:
                if _os.path.islink(full):
                    continue
                size = _os.path.getsize(full)
            except OSError:
                continue
            if size not in by_size:
                continue
            try:
                h = _h.sha256()
                with open(full, "rb") as fh:
                    for b in iter(lambda: fh.read(1 << 20), b""):
                        h.update(b)
                d = h.hexdigest()
            except OSError:
                continue
            for k, sha in by_size[size]:
                if d == sha:
                    out[k].append([_os.path.relpath(full, root).replace(_os.sep, "/"), d])
    return out


def find_copies_any(root: str, wants: dict) -> dict | None:
    c = canon(root)
    if is_guest(c):
        return _guest("find_copies", inspect.getsource(find_copies), [c, wants], timeout=1800)
    return find_copies(c, wants)


def list_links(root):
    """Section 32 item 6. Every symbolic link, junction or other reparse point under ``root``, never
    followed, with the target text ``readlink`` gives. A point ``readlink`` cannot read (the WSL link tag on
    NTFS) is listed with target None, for the guest to read. Self contained, sent to the guest too."""
    import os as _os
    import stat as _st
    if not _os.path.isdir(root):
        return None
    out = {}
    stack = [""]
    while stack:
        rel = stack.pop()
        base = _os.path.join(root, rel) if rel else root
        try:
            ents = list(_os.scandir(base))
        except OSError:
            continue
        for e in ents:
            r = e.name if not rel else rel + "/" + e.name
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            link = _st.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)
            j = getattr(_os.path, "isjunction", None)
            link = link or bool(j and j(e.path))
            if link:
                try:
                    out[r] = _os.readlink(e.path)
                except (OSError, ValueError):
                    out[r] = None
            elif _st.S_ISDIR(st.st_mode) and e.name.lower() != ".git":
                stack.append(r)
    return out


def wsl_path(path: str) -> str:
    """The guest form of a path: a Windows drive path as /mnt/<d>/..., a guest path unchanged."""
    c = canon(path)
    m = re.match(r"^([A-Z]):/(.*)$", c)
    return f"/mnt/{m.group(1).lower()}/{m.group(2)}" if m else c


def links_any(root: str) -> dict | None:
    """``list_links`` for any path form. On the host, a point ``readlink`` cannot read is read again in the
    guest, through its /mnt form, without following it."""
    c = canon(root)
    if is_guest(c):
        return _guest("list_links", inspect.getsource(list_links), [c], timeout=600)
    out = list_links(c)
    if out is None:
        return None
    unread = sorted(k for k, v in out.items() if v is None)
    if unread:
        src = ("def rl(base, rels):\n import os\n out = {}\n for r in rels:\n  try:\n"
               "   out[r] = os.readlink(os.path.join(base, r))\n  except OSError:\n   out[r] = None\n return out\n")
        got = _guest("rl", src, [wsl_path(c), unread], timeout=600) or {}
        for k in unread:
            out[k] = got.get(k)
    return out
