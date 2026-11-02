"""Apply and revert the UFA working copy for Godot Small FPS (uid R48774).

apply  : copy the pristine source tree (read only, including its ``.godot`` import
         cache) to ``D:\\fps-slr\\adapters\\work\\R48774\\game``, skipping ``.git``,
         then add ``ufa_hook.gd`` at the project root. No game file is modified:
         the hook is an extra script passed to Godot with ``-s res://ufa_hook.gd``
         and is referenced by nothing in the game.
revert : delete the working copy.

    python -m ufa.adapters.godot_small_fps.hook.apply [apply|revert|status]
"""
from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R48774-godot-small-fps\src")
WORK = Path(r"D:\fps-slr\adapters\work\R48774")
GAME = WORK / "game"
HOOK_SRC = Path(__file__).resolve().parent / "ufa_hook.gd"
HOOK_DST = GAME / "ufa_hook.gd"


def apply(force: bool = False) -> Path:
    if force and GAME.exists():
        shutil.rmtree(GAME)
    if not (GAME / "project.godot").exists():
        WORK.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PRISTINE, GAME, ignore=shutil.ignore_patterns(".git"), dirs_exist_ok=True)
    _patch_robot()
    if not HOOK_DST.exists() or HOOK_DST.read_bytes() != HOOK_SRC.read_bytes():
        shutil.copyfile(HOOK_SRC, HOOK_DST)
    return HOOK_DST


ROBOT = GAME / "Scripts" / "Robot.gd"
_VC_MARK = "# UFA vclock patch"
NL = chr(10)
TAB = chr(9)


def _patch_robot() -> None:
    """Guarded virtual clock for the robots' dart timer (UFA_VCLOCK=1 only).

    Robot.gd times darts with Time.get_ticks_msec (wall clock). With UFA_VCLOCK unset
    the patched file behaves exactly as shipped (same calls, same initial value).
    With UFA_VCLOCK=1 the timer reads the engine's physics frame counter instead."""
    src = ROBOT.read_text(encoding="utf-8")
    if _VC_MARK in src:
        return
    patch = ("var _last_dart = 0" + NL + _VC_MARK + NL +
             'var _vclock = OS.get_environment("UFA_VCLOCK") == "1"' + NL +
             "func _now_ms():" + NL +
             TAB + "if _vclock:" + NL +
             TAB + TAB + "return int(Engine.get_physics_frames() * 1000.0 / Engine.physics_ticks_per_second)" + NL +
             TAB + "return Time.get_ticks_msec()" + NL)
    src = src.replace("var _last_dart = 0" + NL, patch, 1)
    assert "_now_ms" in src
    src = src.replace("Time.get_ticks_msec() - _last_dart", "_now_ms() - _last_dart")
    src = src.replace("_last_dart = Time.get_ticks_msec()", "_last_dart = _now_ms()")
    ROBOT.write_text(src, encoding="utf-8", newline=NL)


def revert() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)


def status() -> dict:
    h = hashlib.sha256(HOOK_DST.read_bytes()).hexdigest() if HOOK_DST.exists() else None
    return {"work": str(GAME), "game_present": (GAME / "project.godot").exists(),
            "hook_sha256": h,
            "hook_in_sync": bool(h) and HOOK_DST.read_bytes() == HOOK_SRC.read_bytes()}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        print(apply("--force" in sys.argv))
    elif cmd == "revert":
        revert()
    print(status())
