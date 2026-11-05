"""Patch controller: writes the guarded cause blocks into an adapter's WORKING COPY,
strips them again, and proves that nothing outside the markers changed.

Rules (INJECTION-PLAN.md 1.6, Stage 3 PROTOCOL 1.5):
* Every edit is an INSERTION of whole lines between two marker comment lines

      <comment> UFA-BUG <id> BEGIN
      ... guarded code, a no-op unless <id> is in the UFA_BUGS list ...
      <comment> UFA-BUG <id> END

  placed after (or before) the single line that holds a unique anchor text. Nothing
  outside the markers is ever edited, so removing every marked block gives back the
  hook-only file byte for byte (the source strip proof).
* Shared helper code (for example the function that reads UFA_BUGS once at start) is a
  ``support`` block with its own id, marked the same way.
* Sabotage blocks use ``UFA-SAB <id>`` markers and are written ONLY into the
  ``sabotage`` copy, a selftest tree that no evaluation run ever uses.
* The patched copy is always rebuilt from the hook-only copy, file by file, so
  ``apply`` is idempotent and ``revert`` is an exact copy back.
* Only the working copies named in the spec are written, and never a path under a
  pristine game tree, ``repos/``, ``bridges/openfire/`` or ``docs/stage3/``.

Arming is a RUNTIME act, separate from applying: the guarded code reads the single
guard list ``UFA_BUGS`` (cause ids) once at start, delivered by the adapter from its
launch config key (``ArmedSet.bugs_key``, default ``ufa_bugs``) by the engine's own
route (environment variable, cvar, global, server setting). ``ArmedSet.config(build,
armed)`` builds that config.

CLI: ``python -m ufa.bugs apply|revert|strip-hash|markers --spec armed_set.json``.

Standard library only.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterable, Mapping

from .spec import ArmedSet

MARK_RE = re.compile(r"UFA-(BUG|SAB) (\S+) (BEGIN|END)\b")

COMMENT_BY_EXT = {
    ".c": "//", ".h": "//", ".cpp": "//", ".cc": "//", ".cxx": "//", ".hpp": "//", ".hh": "//",
    ".js": "//", ".mjs": "//", ".cjs": "//", ".ts": "//", ".tsx": "//", ".cs": "//", ".java": "//",
    ".qc": "//", ".qh": "//", ".go": "//", ".rs": "//", ".zig": "//", ".odin": "//",
    ".gd": "#", ".py": "#", ".sh": "#", ".cfg": "//", ".lua": "--", ".sql": "--",
}

REPO = Path(__file__).resolve().parents[2]
FORBIDDEN_ROOTS = [Path("D:/fps-slr/games"), REPO / "repos", REPO / "bridges" / "openfire",
                   REPO / "docs" / "stage3"]


class PatchError(RuntimeError):
    pass


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: str | Path) -> str:
    return sha256_bytes(Path(p).read_bytes())


def _comment(edit: Mapping[str, Any], rel: str) -> str:
    c = edit.get("comment")
    if c:
        return str(c)
    ext = Path(rel).suffix.lower()
    if ext not in COMMENT_BY_EXT:
        raise PatchError(f"{rel}: no comment syntax known for {ext!r}; give 'comment' in the edit")
    return COMMENT_BY_EXT[ext]


def _check_target(p: Path) -> None:
    rp = p.resolve()
    for root in FORBIDDEN_ROOTS:
        try:
            rp.relative_to(root.resolve())
        except ValueError:
            continue
        raise PatchError(f"refusing to write under a read-only root: {rp} (in {root})")


# ================================================================== text edits

def _split_lines(text: str) -> list[str]:
    """Lines split on LF only, WITH their terminators, so joining gives the text back
    exactly (a CRLF file keeps its CR; form feeds and other Unicode breaks are NOT
    line ends here, unlike ``str.splitlines``)."""
    parts = text.split("\n")
    out = [x + "\n" for x in parts[:-1]]
    if parts[-1]:
        out.append(parts[-1])
    return out


def _newline_of(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def insert_block(text: str, *, kind: str, bid: str, anchor: str, block: str, where: str = "after",
                 comment: str = "//", indent: str | None = None, label: str = "") -> str:
    """Insert one marked block next to the line holding ``anchor`` (must occur once)."""
    n = text.count(anchor)
    if n != 1:
        raise PatchError(f"{label}: anchor matched {n} times, expected exactly 1:\n{anchor}")
    if MARK_RE.search(anchor):
        raise PatchError(f"{label}: the anchor must not contain a marker")
    nl = _newline_of(text)
    lines = _split_lines(text)
    pos = text.index(anchor)
    i_start = text.count("\n", 0, pos)
    i_end = text.count("\n", 0, pos + max(1, len(anchor)) - 1)
    ref = lines[i_start]
    ind = indent if indent is not None else re.match(r"[ \t]*", ref).group(0)  # type: ignore[union-attr]
    body = [ln.rstrip("\r\n") for ln in block.split("\n")]
    while body and not body[-1].strip():
        body.pop()
    new = [f"{ind}{comment} UFA-{kind} {bid} BEGIN{nl}"]
    new += [f"{ln}{nl}" for ln in body]
    new.append(f"{ind}{comment} UFA-{kind} {bid} END{nl}")
    if where == "after":
        last = lines[i_end]
        if not last.endswith(("\n", "\r")):
            raise PatchError(f"{label}: the anchor line is the last line and has no newline; "
                             f"inserting after it would edit text outside the markers")
        lines[i_end + 1:i_end + 1] = new
    elif where == "before":
        lines[i_start:i_start] = new
    else:
        raise PatchError(f"{label}: where must be 'after' or 'before'")
    out = "".join(lines)
    for ln in body:
        if MARK_RE.search(ln):
            raise PatchError(f"{label}: block text must not contain marker lines")
    return out


def strip_markers(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Remove every marked block (marker lines included). Returns the stripped text and
    the (kind, id) list found. Raises on unbalanced or nested markers."""
    lines = _split_lines(text)
    out: list[str] = []
    found: list[tuple[str, str]] = []
    open_: tuple[str, str] | None = None
    for n, ln in enumerate(lines, 1):
        m = MARK_RE.search(ln)
        if m:
            kind, bid, be = m.group(1), m.group(2), m.group(3)
            if be == "BEGIN":
                if open_ is not None:
                    raise PatchError(f"line {n}: nested marker {kind} {bid} inside {open_}")
                open_ = (kind, bid)
            else:
                if open_ != (kind, bid):
                    raise PatchError(f"line {n}: END {kind} {bid} does not close {open_}")
                found.append(open_)
                open_ = None
            continue
        if open_ is None:
            out.append(ln)
    if open_ is not None:
        raise PatchError(f"unclosed marker {open_}")
    return "".join(out), found


def _read_text(p: Path) -> tuple[str, str]:
    raw = p.read_bytes()
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "latin-1"


def _write_text(p: Path, text: str, enc: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode(enc))


# ================================================================== the controller

def _as_list(x: Any) -> list[dict[str, Any]]:
    if not x:
        return []
    return [dict(x)] if isinstance(x, Mapping) else [dict(e) for e in x]


def _edits(aset: ArmedSet, *, sabotage: bool) -> list[tuple[str, str, dict[str, Any]]]:
    """(kind, id, edit) in application order: support blocks, causes, then (sabotage
    tree only) sabotage blocks."""
    out: list[tuple[str, str, dict[str, Any]]] = []
    for s in _as_list(aset.data.get("support")):
        out.append(("BUG", str(s["id"]), dict(s)))
    for c in aset.causes:
        for e in c.patch:
            out.append(("BUG", c.id, e))
    if sabotage:
        for s in _as_list(aset.data.get("support_sabotage")):
            out.append(("SAB", str(s["id"]), dict(s)))
        for c in aset.causes:
            if c.sabotage and c.sabotage.get("route") == "patch":
                for e in _as_list(c.sabotage.get("patch")):
                    out.append(("SAB", str(c.sabotage["id"]), dict(e)))
    return out


def copies(aset: ArmedSet) -> dict[str, Path]:
    cp = aset.data.get("copies") or {}
    out = {k: aset.resolve(v) for k, v in cp.items() if v}
    return {k: v for k, v in out.items() if v is not None}


def touched_files(aset: ArmedSet, *, sabotage: bool = True) -> list[str]:
    return sorted({e["file"] for _k, _i, e in _edits(aset, sabotage=sabotage)})


def build_text(aset: ArmedSet, rel: str, base_text: str, *, sabotage: bool) -> str:
    text = base_text
    for kind, bid, e in _edits(aset, sabotage=sabotage):
        if e["file"] != rel:
            continue
        text = insert_block(text, kind=kind, bid=bid, anchor=e["anchor"], block=e["block"],
                            where=e.get("where", "after"), comment=_comment(e, rel),
                            indent=e.get("indent"), label=f"{bid} {rel}")
    return text


def apply(aset: ArmedSet, *, target: str = "patched") -> dict[str, Any]:
    """Rebuild every touched file of the ``target`` copy ("patched" or "sabotage") from
    the hook-only copy plus the marked blocks. Returns a manifest."""
    cps = copies(aset)
    if "hook_only" not in cps or target not in cps:
        raise PatchError(f"spec 'copies' needs hook_only and {target}")
    src, dst = cps["hook_only"], cps[target]
    if src.resolve() == dst.resolve():
        raise PatchError("the target copy is the hook-only copy itself")
    _check_target(dst)
    sab = target == "sabotage"
    manifest: dict[str, Any] = {"target": target, "tree": str(dst), "source": str(src),
                                "sabotage_applied": sab, "evaluation_safe": not sab,
                                "files": {}, "blocks": []}
    for rel in touched_files(aset, sabotage=sab):
        sp, dp = src / rel, dst / rel
        if not sp.is_file():
            raise PatchError(f"hook-only copy has no {rel}")
        _check_target(dp)
        base, enc = _read_text(sp)
        text = build_text(aset, rel, base, sabotage=sab)
        _write_text(dp, text, enc)
        manifest["files"][rel] = {"hook_only_sha256": sha256_file(sp), "patched_sha256": sha256_file(dp),
                                  "encoding": enc}
    manifest["blocks"] = [{"kind": k, "id": i, "file": e["file"]} for k, i, e in _edits(aset, sabotage=sab)]
    return manifest


def revert(aset: ArmedSet, *, target: str = "patched") -> dict[str, Any]:
    """Copy every touched file back from the hook-only copy."""
    cps = copies(aset)
    src, dst = cps["hook_only"], cps[target]
    _check_target(dst)
    out = {}
    for rel in touched_files(aset, sabotage=True):
        sp, dp = src / rel, dst / rel
        if sp.is_file() and dp.exists():
            shutil.copy2(sp, dp)
            out[rel] = sha256_file(dp)
    return {"target": target, "reverted": out}


def _ignored(rel: str, patterns: Iterable[str]) -> bool:
    rel = rel.replace("\\", "/")
    return any(fnmatch.fnmatch(rel, pat) for pat in patterns)


def _walk(root: Path, patterns: list[str]) -> list[str]:
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d != ".git"]
        for fn in fns:
            rel = os.path.relpath(os.path.join(dp, fn), root).replace("\\", "/")
            if not _ignored(rel, patterns):
                out.append(rel)
    return sorted(out)


def strip_hash(aset: ArmedSet, *, target: str = "patched", whole_tree: bool = False) -> dict[str, Any]:
    """Proof 1 (INJECTION-PLAN 1.6): strip every marked block from the target copy and
    compare sha256 file by file with the hook-only copy. Also lists every file in the
    target that carries a marker but is not a touched file. ``whole_tree`` compares
    every file of both trees (minus spec ``ignore`` patterns)."""
    cps = copies(aset)
    src, dst = cps["hook_only"], cps[target]
    ignore = list(aset.data.get("ignore") or [])
    files = _walk(dst, ignore) if whole_tree else touched_files(aset, sabotage=(target == "sabotage"))
    rows = []
    ok = True
    expected_ids = {(k, i) for k, i, _e in _edits(aset, sabotage=(target == "sabotage"))}
    found_ids: set[tuple[str, str]] = set()
    for rel in files:
        sp, dp = src / rel, dst / rel
        row: dict[str, Any] = {"file": rel}
        if not dp.is_file() or not sp.is_file():
            row.update(match=False, problem="missing in " + ("target" if not dp.is_file() else "hook-only"))
            ok = False
            rows.append(row)
            continue
        text, enc = _read_text(dp)
        try:
            stripped, found = strip_markers(text)
        except PatchError as e:
            row.update(match=False, problem=str(e))
            ok = False
            rows.append(row)
            continue
        found_ids.update(found)
        h_s = sha256_bytes(stripped.encode(enc))
        h_o = sha256_file(sp)
        row.update(stripped_sha256=h_s, hook_only_sha256=h_o, patched_sha256=sha256_file(dp),
                   match=h_s == h_o, blocks=len(found))
        ok &= h_s == h_o
        rows.append(row)
    stray = []
    for rel in _walk(dst, ignore) if not whole_tree else []:
        if rel in files:
            continue
        try:
            txt = (dst / rel).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if MARK_RE.search(txt):
            stray.append(rel)
    missing = sorted(f"{k} {i}" for k, i in expected_ids - found_ids)
    ok = ok and not stray and not missing
    return {"proof": "source_strip_hash", "target": target, "tree": str(dst), "hook_only": str(src),
            "whole_tree": whole_tree, "files": rows, "stray_marker_files": stray,
            "blocks_missing": missing, "pass": bool(ok)}


def markers(aset: ArmedSet, *, target: str = "patched") -> dict[str, Any]:
    """Every marker block in the target's touched files, with line numbers."""
    dst = copies(aset)[target]
    out = []
    for rel in touched_files(aset, sabotage=(target == "sabotage")):
        p = dst / rel
        if not p.is_file():
            continue
        text, _enc = _read_text(p)
        for n, ln in enumerate(_split_lines(text), 1):
            m = MARK_RE.search(ln)
            if m:
                out.append({"file": rel, "line": n, "kind": m.group(1), "id": m.group(2), "edge": m.group(3)})
    return {"target": target, "markers": out}


def run_build(aset: ArmedSet, *, target: str = "patched", timeout: float = 3600.0) -> dict[str, Any]:
    """Run the spec's ``build`` command (argv list) for a copy, when the game needs one.
    ``{tree}`` in any argument is replaced by the copy path."""
    b = (aset.data.get("build") or {})
    cmd = b.get("cmd")
    if not cmd:
        return {"built": False, "reason": "no build command in the spec"}
    tree = copies(aset)[target]
    argv = [str(a).replace("{tree}", str(tree)) for a in cmd]
    cwd = str(b.get("cwd", "{tree}")).replace("{tree}", str(tree))
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return {"built": p.returncode == 0, "returncode": p.returncode, "argv": argv,
            "stdout_tail": p.stdout[-4000:], "stderr_tail": p.stderr[-4000:]}


def dump(obj: Any, path: str | Path | None) -> str:
    s = json.dumps(obj, indent=2, default=str)
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(s, encoding="utf-8")
    return s
