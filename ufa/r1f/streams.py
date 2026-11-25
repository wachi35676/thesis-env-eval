"""R-1b's stream writer (review P1-6 items 2 and 3). R-1's ``measure.StreamWriter`` is frozen and
unchanged; R-1b writes the same format with three differences:

* every row is flushed (gzip sync flush), so a killed worker's ``.part`` file holds every row
  written before the kill, readable with ``actionlog.read_stream_tolerant``;
* a ``.part`` file already on disk is never overwritten: it is moved to ``<name>.crashed-N`` first;
* ``close()`` renames into the final name ONLY when the episode is complete (the expected number of
  steps, or the game's own end of episode). A short stream, in training as in evaluation, is kept
  as ``<name>.crashed-N`` and never takes the final name.
"""
from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
from typing import Any, Mapping


def _free(path: Path, suffix: str) -> Path:
    n = 1
    while True:
        dst = path.with_name(f"{path.name}.{suffix}-{n}")
        if not dst.exists():
            return dst
        n += 1


class SafeStreamWriter:
    def __init__(self, path: str | Path, meta: Mapping[str, Any], expected_steps: int) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            raise FileExistsError(f"a complete stream is never overwritten: {self.path}")
        self.tmp = self.path.with_name(self.path.name + ".part")
        if self.tmp.exists():                              # a killed attempt's cut stream: keep it
            os.replace(self.tmp, _free(self.path, "crashed"))
        self.expected = int(expected_steps)
        self.fh = gzip.open(self.tmp, "wt", encoding="utf-8", compresslevel=5)
        self.fh.write(json.dumps({"meta": dict(meta)}, default=str) + "\n")
        self.fh.flush()
        self.rows = 0
        self.last_i = -1
        self.done = False
        self.kept_as: Path | None = None

    def row(self, i: int, obs: Mapping[str, Any], action: Mapping[str, Any] | None,
            extra: Mapping[str, Any] | None = None) -> None:
        r: dict[str, Any] = {"i": int(i), "obs": obs, "action": action}
        if extra:
            r["r1"] = extra
        self.fh.write(json.dumps(r, default=str) + "\n")
        self.fh.flush()
        self.rows += 1
        self.last_i = int(i)
        if ((obs or {}).get("episode") or {}).get("done"):
            self.done = True

    @property
    def complete(self) -> bool:
        return self.done or self.last_i >= self.expected

    def close(self) -> Path | None:
        if self.fh is None:
            return self.kept_as
        self.fh.close()
        self.fh = None
        if self.complete:
            os.replace(self.tmp, self.path)
            self.kept_as = self.path
        else:
            self.kept_as = _free(self.path, "crashed")
            os.replace(self.tmp, self.kept_as)
        return self.kept_as

    def abort(self, suffix: str) -> Path | None:
        if self.fh is None:
            return self.kept_as
        self.fh.close()
        self.fh = None
        self.kept_as = _free(self.path, suffix)
        os.replace(self.tmp, self.kept_as)
        return self.kept_as
