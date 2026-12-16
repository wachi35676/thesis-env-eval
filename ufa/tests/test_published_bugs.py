"""The bug list of each of the 33 thesis games is the one the runs used (games.csv holds the sha256 the runner pins), and its plug in modules load."""
import csv
import hashlib
import importlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ROWS = list(csv.DictReader(open(ROOT / "games.csv", encoding="utf-8")))


@pytest.mark.parametrize("row", ROWS, ids=[r["game"] for r in ROWS])
def test_bug_list(row):
    data = (ROOT / row["bug list in this repository"]).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == row["sha256"]
    spec = json.loads(data)
    assert len(spec["causes"]) >= int(row["bugs planted"])
    for name in spec.get("plugins") or ():
        importlib.import_module(name)


def test_33_games():
    assert len(ROWS) == 33
