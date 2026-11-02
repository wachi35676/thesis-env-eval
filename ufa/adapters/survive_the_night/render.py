"""Screenshot of the adapter's state, drawn by the game's own client (see hook/render_shot.mjs).

Needs the full screenshot copy of the game (with node_modules and the built client ``dist``) at
``D:\\fps-slr\\adapters\\work\\R26731\\shot``, made by ``prepare_shot_copy``. The browser is Microsoft
Edge, driven by the game's own launcher, headless and off screen. Nothing touches the Windows desktop.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Mapping

from ufa.base import ProcessGroup, find_free_port

HERE = Path(__file__).resolve().parent
RENDER = HERE / "hook" / "render_shot.mjs"
PRISTINE = Path(r"D:\fps-slr\games\R26731-survive-the-night\src")
SHOT_ROOT = Path(r"D:\fps-slr\adapters\work\R26731\shot")
PORT_BLOCK = (41180, 41200)
NODE = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def prepare_shot_copy() -> Path:
    """Copy the pristine tree (with node_modules and dist) once, leaving out .git and the agent folders."""
    if not (SHOT_ROOT / "dist" / "index.html").exists():
        SHOT_ROOT.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PRISTINE, SHOT_ROOT, ignore=shutil.ignore_patterns(".git", ".claude", "shots"), dirs_exist_ok=True)
    return SHOT_ROOT


def render(view: Mapping[str, Any], out: Path) -> bool:
    edge = next((e for e in EDGE_CANDIDATES if os.path.exists(e)), None)
    if edge is None:
        return False
    root = prepare_shot_copy()
    tmp = Path(tempfile.mkdtemp(prefix="ufa-stn-"))
    vf = tmp / "view.json"
    vf.write_text(json.dumps(view), encoding="utf-8")
    port = find_free_port(PORT_BLOCK[0] + 10, PORT_BLOCK[1])
    group = ProcessGroup(label="stn-shot")
    try:
        p = group.start([NODE, str(RENDER), "--root", str(root), "--view", str(vf),
                         "--out", str(Path(out).resolve()), "--port", str(port)],
                        cwd=str(RENDER.parent), env={"CHROME": edge}, log_path=str(tmp / "render.log"))
        p.wait(timeout=240)
        return Path(out).exists() and p.returncode == 0
    except Exception:
        return False
    finally:
        group.close()
