"""Shared-code share for the go or no-go row of INJECTION-PLAN.md 4.3: "at least 70
percent of the oracle and gate code that the pilot causes run is shared code, counted
in lines".

Two counts are given, and the row is judged on the first:

``executed``  the distinct source lines actually EXECUTED while every cause's gate (and
              RP links) and oracle run over a set of recorded episode streams, traced
              with ``sys.settrace``. Shared = lines in ``ufa/bugs/*.py``; per-game =
              lines in any other Python file the evaluation runs
              (the per-game plugin modules with custom gates and oracles). Standard
              library and third-party lines are not counted.
``static``    the source lines of the distinct gate and oracle FUNCTIONS the armed set
              names (``inspect.getsourcelines``), split the same way. Helpers they call
              are not followed, so this view is coarser.

Parameter and spec files are data, not code. Their line counts are reported beside the
code counts, never mixed into the share.

Standard library only.
"""
from __future__ import annotations

import functools
import inspect
import os
import sys
import sysconfig
from pathlib import Path
from typing import Any, Iterable

from .gates import GATES, evaluate_gate
from .oracles import ORACLES, evaluate_oracle
from .spec import ArmedSet
from .stream import Stream

SHARED_DIR = Path(__file__).resolve().parent


def _stdlib_roots() -> list[Path]:
    roots = {Path(os.__file__).resolve().parent}
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        try:
            roots.add(Path(sysconfig.get_paths()[key]).resolve())
        except (KeyError, OSError):
            pass
    return sorted(roots)


STDLIB_ROOTS = _stdlib_roots()


def _is_shared(fn: str) -> bool:
    """Shared code: a module directly in ufa/bugs/ (not a subdirectory)."""
    p = Path(fn).resolve()
    return p.parent == SHARED_DIR and p.suffix == ".py"


@functools.lru_cache(maxsize=None)
def _is_counted(fn: str) -> bool:
    """Counted code: any Python source file outside the standard library and installed
    packages, except this counter itself. Cached per file name, since the trace calls it
    on every function call and the answer depends only on the name."""
    if fn.startswith("<") or not fn.endswith(".py"):
        return False
    p = Path(fn).resolve()
    if p == Path(__file__).resolve():
        return False
    for r in STDLIB_ROOTS:
        if r == p or r in p.parents:
            return False
    return "site-packages" not in p.parts


def executed_lines(aset: ArmedSet, streams: Iterable[Stream]) -> dict[str, set[int]]:
    hits: dict[str, set[int]] = {}

    def local(frame, event, arg):                   # noqa: ANN001
        if event == "line":
            hits.setdefault(frame.f_code.co_filename, set()).add(frame.f_lineno)
        return local

    def glob(frame, event, arg):                    # noqa: ANN001
        if event == "call" and _is_counted(frame.f_code.co_filename):
            hits.setdefault(frame.f_code.co_filename, set()).add(frame.f_code.co_firstlineno)
            return local
        return None

    old = sys.gettrace()
    sys.settrace(glob)
    try:
        for s in streams:
            for c in aset.causes:
                try:
                    evaluate_gate(c.gate, s, aset.params)
                    pre, rl = c.gate_links()
                    for g in (pre, rl):
                        if g is not None:
                            evaluate_gate(g, s, aset.params)
                    evaluate_oracle(c.oracle, s, aset.params)
                except Exception:
                    pass
    finally:
        sys.settrace(old)
    return hits


def _code_lines(fn: str, lines: set[int]) -> int:
    """Executed lines that hold code (not blank, not a pure comment)."""
    try:
        src = Path(fn).read_text(encoding="utf-8").splitlines()
    except OSError:
        return len(lines)
    n = 0
    for ln in lines:
        if 1 <= ln <= len(src):
            t = src[ln - 1].strip()
            if t and not t.startswith("#"):
                n += 1
    return n


def _fn_of(name: str, reg: dict) -> Any:
    return reg.get(name)


def static_lines(aset: ArmedSet) -> dict[str, Any]:
    fns: dict[Any, str] = {}

    def add(spec: dict, reg: dict) -> None:
        f = _fn_of(spec.get("type"), reg)
        if f is not None:
            fns[f] = spec.get("type")
        for l in spec.get("links") or spec.get("gates") or []:
            add(l, reg)
    for c in aset.causes:
        add(c.gate, GATES)
        add(c.oracle, ORACLES)
    shared = per_game = 0
    rows = []
    for f, name in fns.items():
        try:
            src, _ = inspect.getsourcelines(f)
            fn = inspect.getsourcefile(f) or ""
        except (OSError, TypeError):
            continue
        n = sum(1 for l in src if l.strip() and not l.strip().startswith("#"))
        sh = _is_shared(fn)
        shared += n if sh else 0
        per_game += 0 if sh else n
        rows.append({"name": name, "function": f.__qualname__, "file": fn, "lines": n, "shared": sh})
    tot = shared + per_game
    return {"shared": shared, "per_game": per_game, "share": (shared / tot) if tot else None, "functions": rows}


def data_lines(aset: ArmedSet) -> dict[str, Any]:
    out = {}
    for label, p in (("spec", aset.path), ("params", aset.params.path)):
        if p and Path(p).is_file():
            out[label] = {"file": str(p), "lines": sum(1 for l in Path(p).read_text(encoding="utf-8").splitlines()
                                                       if l.strip())}
    return out


def share_report(aset: ArmedSet, streams: Iterable[Stream], bar: float = 0.70) -> dict[str, Any]:
    streams = list(streams)
    hits = executed_lines(aset, streams)
    files = []
    shared = per_game = 0
    for fn, lines in sorted(hits.items()):
        n = _code_lines(fn, lines)
        sh = _is_shared(fn)
        shared += n if sh else 0
        per_game += 0 if sh else n
        files.append({"file": fn, "executed_code_lines": n, "shared": sh})
    tot = shared + per_game
    share = (shared / tot) if tot else None
    return {"measure": "executed lines of gate and oracle code over the given streams",
            "streams": len(streams), "shared_lines": shared, "per_game_lines": per_game, "share": share,
            "bar": bar, "pass": share is not None and share >= bar, "files": files,
            "static": static_lines(aset), "data_files": data_lines(aset)}
