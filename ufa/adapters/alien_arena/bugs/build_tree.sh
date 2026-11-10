#!/bin/bash
# Build one injected-bug working copy of the Alien Arena game module into its own dedicated
# server binary, so the hook-only, patched and sabotage builds never share a binary.
#
#   wsl.exe -d Ubuntu --exec bash build_tree.sh <windows path of the copy>
#
# The copy's basename (hook, patched or sabotage) names the build. The copy holds game/, the
# game module source of the adapter's hooked build tree (/root/ufa-R16166/build/source/game,
# commit 0b40849 with the CRLF ends stripped and the UFA_HOOK sites of hook/apply.py). The
# build tree /root/ufa-R16166/bugs/rollout1108-<name>/build is a copy of the adapter's
# configured build tree (made once), with source/game replaced by the copy, and only
# alienarena-ded is rebuilt with the adapter's own configure flags. The adapter's default
# build and runtime are never written. The runtime data (/root/ufa-R16166/rt) is only read.
set -e
WIN="$1"
[ -n "$WIN" ] || { echo "usage: build_tree.sh <tree>"; exit 2; }
SRC=$(wslpath -u "$WIN")
NAME=$(basename "$SRC")
B0=/root/ufa-R16166/build
TOP=/root/ufa-R16166/bugs/rollout1108-$NAME
[ -x "$B0/source/alienarena-ded" ] || { echo "no adapter build at $B0"; exit 3; }
mkdir -p "$TOP"
if [ ! -d "$TOP/build" ]; then
    cp -a "$B0" "$TOP/build"
fi
# copy the game sources; rsync -c rewrites only files whose content differs, so make
# rebuilds only the touched objects
rsync -a -c --exclude '*.o' --exclude '*.ufa-orig' --exclude '.deps' "$SRC/game/" "$TOP/build/source/game/"
cd "$TOP/build/source"
make -j6 alienarena-ded > "$TOP/make.log" 2>&1 || { grep -E "error:" "$TOP/make.log" | head -20; exit 5; }
echo "built $NAME"
sha256sum "$TOP/build/source/alienarena-ded" "$B0/source/alienarena-ded"
