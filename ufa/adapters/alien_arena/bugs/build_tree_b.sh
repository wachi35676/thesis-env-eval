#!/bin/bash
# Build one working copy of the Alien Arena game module into its own dedicated server binary (bug worker 2026-12-03).
#   wsl.exe -d Ubuntu --exec bash build_tree_b.sh <windows path of the copy>
# Same as build_tree.sh of 2026-11-08 but every tree lives under /root/ufa-bugs-alien_arena/<name>, so the November builds
# (/root/ufa-R16166/bugs/rollout1108-*) and the adapter's default build are never written. The copy's basename (hook, patched)
# names the build. The copy holds game/, the game module source. Only alienarena-ded is rebuilt, with the adapter's own configure
# flags (the tree is a copy of /root/ufa-R16166/build, made once). The runtime data /root/ufa-R16166/rt is only read.
set -e
WIN="$1"
[ -n "$WIN" ] || { echo "usage: build_tree_b.sh <tree>"; exit 2; }
SRC=$(wslpath -u "$WIN")
NAME=$(basename "$SRC")
B0=/root/ufa-R16166/build
TOP=/root/ufa-bugs-alien_arena/$NAME
[ -x "$B0/source/alienarena-ded" ] || { echo "no adapter build at $B0"; exit 3; }
mkdir -p "$TOP"
if [ ! -d "$TOP/build" ]; then
    cp -a "$B0" "$TOP/build"
fi
rsync -a -c --exclude '*.o' --exclude '*.ufa-orig' --exclude '.deps' "$SRC/game/" "$TOP/build/source/game/"
cd "$TOP/build/source"
nice -n 10 make -j4 alienarena-ded > "$TOP/make.log" 2>&1 || { grep -E "error:" "$TOP/make.log" | head -20; exit 5; }
echo "built $NAME"
sha256sum "$TOP/build/source/alienarena-ded" "$B0/source/alienarena-ded"
