"""Discover and load adapters under ``ufa/adapters/*/adapter.py``. Standard library only.

    python -m ufa.registry            # list every adapter folder and its files
    python -m ufa.registry --json
"""
from __future__ import annotations

import argparse
import ast
import importlib
import importlib.util
import inspect
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from .base import Adapter

ADAPTERS_DIR = Path(__file__).resolve().parent / "adapters"
REQUIRED_FILES = ("adapter.py", "ADAPTER.md", "INJECTION.md", "smoke.json", "screenshot.png")


def discover(root: Path = ADAPTERS_DIR) -> list[dict[str, Any]]:
    """One row per ``<slug>/adapter.py``: slug, path, class names found, missing files.

    Uses the AST, so listing never imports (or launches) anything.
    """
    rows = []
    for ap in sorted(root.glob("*/adapter.py")):
        d = ap.parent
        classes: list[str] = []
        try:
            tree = ast.parse(ap.read_text(encoding="utf-8"))
            classes = [n.name for n in tree.body if isinstance(n, ast.ClassDef)
                       and any(getattr(b, "id", getattr(b, "attr", "")) == "Adapter" for b in n.bases)]
        except SyntaxError as e:
            classes = [f"<syntax error: {e}>"]
        rows.append({"slug": d.name, "path": str(ap), "classes": classes,
                     "missing": [f for f in REQUIRED_FILES if not (d / f).exists()],
                     "smoke_verdict": _verdict(d / "smoke.json")})
    return rows


def _verdict(p: Path) -> str | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))["verdict"]["status"]
    except Exception:
        return None


def load_module(spec: str) -> ModuleType:
    """Import an adapter module from a dotted name, a file path, or a slug."""
    p = Path(spec)
    if not p.suffix and not p.exists() and (ADAPTERS_DIR / spec / "adapter.py").exists():
        p = ADAPTERS_DIR / spec / "adapter.py"          # bare slug
    if p.suffix == ".py" or p.exists():
        p = p.resolve()
        if p.is_dir():
            p = p / "adapter.py"
        # Inside ufa/adapters/<identifier>/ with an __init__.py: import as a package
        # module so the adapter's absolute imports and pickling behave normally.
        try:
            rel = p.relative_to(ADAPTERS_DIR)
            slug = rel.parts[0]
            if slug.isidentifier() and (ADAPTERS_DIR / slug / "__init__.py").exists():
                return importlib.import_module("ufa.adapters." + ".".join(rel.with_suffix("").parts))
        except ValueError:
            pass
        name = "ufa_adapter_" + "".join(c if c.isalnum() else "_" for c in str(p.parent.name))
        s = importlib.util.spec_from_file_location(name, p)
        if s is None or s.loader is None:
            raise ImportError(f"cannot import {p}")
        mod = importlib.util.module_from_spec(s)
        sys.modules[name] = mod
        s.loader.exec_module(mod)
        return mod
    return importlib.import_module(spec)


def load_adapter_class(spec: str) -> type[Adapter]:
    """``module[:Class]`` or ``path/to/adapter.py[:Class]`` -> the Adapter subclass.

    Without ``:Class`` the module's ``ADAPTER_CLASS`` is used, else the single
    Adapter subclass defined in that module.
    """
    cls_name = None
    if ":" in spec and not (len(spec) > 1 and spec[1] == ":" and spec.count(":") == 1):
        spec, cls_name = spec.rsplit(":", 1)
    mod = load_module(spec)
    if cls_name:
        cls = getattr(mod, cls_name)
    elif hasattr(mod, "ADAPTER_CLASS"):
        cls = mod.ADAPTER_CLASS
    else:
        found = [c for _, c in inspect.getmembers(mod, inspect.isclass)
                 if issubclass(c, Adapter) and c is not Adapter and c.__module__ == mod.__name__]
        if len(found) != 1:
            raise ImportError(f"{spec}: expected one Adapter subclass, found {[c.__name__ for c in found]}; "
                              "set ADAPTER_CLASS")
        cls = found[0]
    if not (inspect.isclass(cls) and issubclass(cls, Adapter)):
        raise TypeError(f"{cls!r} is not an ufa.base.Adapter subclass")
    return cls


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="List UFA adapters.")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rows = discover()
    if a.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            print(f"{r['slug']:<28} {','.join(r['classes']) or '-':<28} smoke={r['smoke_verdict'] or '-':<8} "
                  f"missing={','.join(r['missing']) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
