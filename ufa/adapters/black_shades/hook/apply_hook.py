#!/usr/bin/env python3
"""Apply the UFA T1 hook to a COPY of the Black Shades source tree.

Usage (inside WSL):  python3 apply_hook.py <pristine_src_dir> <work_src_dir>

The pristine tree is only read. The work tree is replaced by a fresh copy (without
.git) and then edited with exact, asserted string replacements. Every behaviour
change is guarded at run time by the environment variable UFA_BS_PORT: when it is
unset the patched game runs the shipped loop and callbacks unchanged.
Revert = delete the work tree (see revert.sh).
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def edit(path: Path, old: str, new: str) -> None:
    s = path.read_text(encoding="utf-8")
    if s.count(old) != 1:
        raise SystemExit(f"{path}: anchor found {s.count(old)} times: {old[:60]!r}")
    path.write_text(s.replace(old, new), encoding="utf-8")


def main() -> None:
    src, work = Path(sys.argv[1]), Path(sys.argv[2])
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(src, work, ignore=shutil.ignore_patterns(".git", "zig-cache", "zig-out", "zig-linux-*", "*.tar.xz", "screenshot.png"))
    s = work / "src"
    shutil.copy(HERE / "ufa_hook.cpp", s / "ufa_hook.cpp")

    edit(work / "build.zig", '"src/Sprites.cpp",\n', '"src/Sprites.cpp",\n        "src/ufa_hook.cpp",\n')

    edit(s / "Game.h", "\tvoid closeGame(Game* game);\n",
         "\tvoid closeGame(Game* game);\n"
         "\t// UFA hook (no-ops unless UFA_BS_PORT is set)\n"
         "\tbool ufaActive(void);\n"
         "\tbool ufaEventLoop(Game* game);\n"
         "\tint ufaKeyOverride(int key);\n"
         "\tvoid ufaNoteShot(int shooter);\n"
         "\tvoid ufaNoteHit(int shooter, int victim);\n")

    edit(s / "misc.zig",
         "export fn keyPress(key: c_int) bool {\n",
         "export fn keyPress(key: c_int) bool {\n"
         "    const ufa_override = c.ufaKeyOverride(key);\n"
         "    if (ufa_override >= 0) return ufa_override != 0;\n")

    edit(s / "main.zig",
         "/// Return a floating point value evenly distributed in the range [0, 1).\n",
         "/// UFA hook: reseed the game's only RNG for a reproducible episode.\n"
         "export fn ufaReseed(seed: u64) void {\n"
         "    prng = DefaultPrng.init(seed);\n"
         "}\n\n"
         "/// Return a floating point value evenly distributed in the range [0, 1).\n")
    edit(s / "main.zig",
         "    game = c.makeGame(@bitCast(config),\n",
         "    if (c.ufaActive()) ufaReseed(0);\n"
         "    game = c.makeGame(@bitCast(config),\n")
    edit(s / "main.zig",
         "    try window.setCursorPosCallback(look);\n"
         "    try window.setInputMode(.sticky_mouse_buttons, true);\n"
         "    try window.setMouseButtonCallback(click);\n"
         "    try window.setInputMode(.sticky_keys, true);\n"
         "    try window.setKeyCallback(handleKey);\n",
         "    const ufa_hooked = c.ufaActive();\n"
         "    if (!ufa_hooked) {\n"
         "        try window.setCursorPosCallback(look);\n"
         "        try window.setInputMode(.sticky_mouse_buttons, true);\n"
         "        try window.setMouseButtonCallback(click);\n"
         "        try window.setInputMode(.sticky_keys, true);\n"
         "        try window.setKeyCallback(handleKey);\n"
         "    }\n")
    edit(s / "main.zig",
         "        c.eventLoop(game);\n",
         "        if (ufa_hooked) {\n"
         "            if (!c.ufaEventLoop(game)) break;\n"
         "        } else c.eventLoop(game);\n")

    edit(s / "GameTick.cpp", "\t\tperson[j].recoil = 1;\n",
         "\t\tperson[j].recoil = 1;\n\t\tufaNoteShot(j);\n")
    edit(s / "GameTick.cpp", "\t\t\t\tif(whichhit!=-1&&whichhit!=firstpass){\n",
         "\t\t\t\tif(whichhit!=-1&&whichhit!=firstpass){\n\t\t\t\t\tufaNoteHit(j, whichhit);\n")
    # melee: attackCloseRange clears killtarget before the damage, so note the victim here
    edit(s / "GameTick.cpp",
         "\tauto& target = game->person[player.killtarget];\n"
         "\tplayer.killtarget = 0;\n"
         "\tif (target.skeleton.free)\n"
         "\t\treturn;\n",
         "\tauto& target = game->person[player.killtarget];\n"
         "\tplayer.killtarget = 0;\n"
         "\tif (target.skeleton.free)\n"
         "\t\treturn;\n"
         "\tufaNoteHit(0, (int) (&target - game->person));\n")
    print("hook applied to", work)


if __name__ == "__main__":
    main()
