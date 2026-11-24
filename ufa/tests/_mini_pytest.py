"""A tiny stand in for the parts of pytest the R-1e tests use (``raises``, ``mark.parametrize``, ``tmp_path``), so the
file runs under ``python -m unittest`` in the venv, which has no pytest. Not a test file."""
from __future__ import annotations

import contextlib
import inspect
import itertools
import tempfile
import unittest
from pathlib import Path
from typing import Any


@contextlib.contextmanager
def raises(exc):
    try:
        yield
    except exc:
        return
    raise AssertionError(f"{exc} not raised")


class _Mark:
    @staticmethod
    def parametrize(names, values):
        keys = [n.strip() for n in names.split(",")]

        def deco(fn):
            fn._params = (keys, list(values))
            return fn
        return deco


mark = _Mark()


def suite_from_module(g: dict[str, Any]) -> unittest.TestSuite:
    suite = unittest.TestSuite()
    for name, fn in list(g.items()):
        if not (name.startswith("test_") and inspect.isfunction(fn) and fn.__module__ == g["__name__"]):
            continue
        cases: list[tuple[str, dict[str, Any]]]
        if hasattr(fn, "_params"):
            keys, vals = fn._params
            cases = [(f"{name}[{i}]", dict(zip(keys, v if len(keys) > 1 else (v,)))) for i, v in enumerate(vals)]
        else:
            cases = [(name, {})]
        for cname, kw in cases:
            suite.addTest(_Case(cname, fn, kw))
    return suite


class _Case(unittest.TestCase):
    def __init__(self, name: str, fn: Any, kw: dict[str, Any]) -> None:
        super().__init__("run_it")
        self._n, self._fn, self._kw = name, fn, kw

    def id(self) -> str:
        return f"{self._fn.__module__}.{self._n}"

    def shortDescription(self) -> str:
        return self._n

    def run_it(self) -> None:
        sig = inspect.signature(self._fn)
        kw = dict(self._kw)
        with tempfile.TemporaryDirectory(prefix="r1e-test-") as d:
            if "tmp_path" in sig.parameters:
                kw["tmp_path"] = Path(d)
            self._fn(**kw)
