#!/bin/bash
# build_rf.sh (refill W9-RF, 2026-12-15): build one World of Padman game module with the frozen recipe of bugs-work/build_tree.sh (the
# exact compile line of hook/build_runtime.sh, the debug prefix map to the CORE clean path, the CORE clean pin __DATE__), with every
# file under D:\fps-slr\bugs-2026-12\world_of_padman\refill-2026-12-14\<name> (no /root folder). Runtime <TOP>/rt: wopded.x86_64,
# the client binaries, paks, cfgs, cgame and ui are symlinks into the CORE clean runtime /root/ufa-R61940/rt (read only), as for the
# frozen patched runtime; only wop/qagame_x86_64.so is built here. Refuses if <TOP> already exists (a build is never overwritten).
#   wsl.exe -d Ubuntu --exec bash build_rf.sh <windows path of the source tree> <name>
#   names: recipe-check (the FROZEN patched tree, must give 2a9021eb), refill (the refill tree)
set -e
SRC=$(wslpath -u "$1"); NAME="$2"
TOP=/mnt/d/fps-slr/bugs-2026-12/world_of_padman/refill-2026-12-14/$NAME
RT0=/root/ufa-R61940/rt
[ -e "$TOP" ] && { echo "refused: $TOP exists"; exit 3; }
mkdir -p "$TOP/rt/wop" "$TOP/home/wop" "$TOP/gc" "$TOP/obj"
cp -a "$SRC/code" "$TOP/gc/"
GD=$TOP/gc/code/game
SRCS=$(sed -n '/^set(SRCS/,/^)/p' $GD/CMakeLists.txt | grep '\.c' | tr -d '\t')
cd $GD
gcc -shared -fPIC -O2 -fno-strict-aliasing -g -DNDEBUG -DQAGAME -DPRODUCT_VERSION='"1.7.0"' \
    -fdebug-prefix-map=$GD=/root/ufa-R61940/gc/code/game -Wno-builtin-macro-redefined '-D__DATE__="Nov  4 2026"' \
    -w -o "$TOP/obj/qagame_x86_64.so" $SRCS g_syscalls.c thesis_ctl.c -lm -Wl,--no-undefined > "$TOP/make.log" 2>&1 || { tail -30 "$TOP/make.log"; exit 4; }
install -m 755 "$TOP/obj/qagame_x86_64.so" "$TOP/rt/wop/qagame_x86_64.so"
for f in wopded.x86_64 wop.x86_64 renderer_opengl1_x86_64.so; do ln -sfn "$RT0/$f" "$TOP/rt/$f"; done
for f in "$RT0"/wop/*.pk3 "$RT0"/wop/*.cfg "$RT0"/wop/cgame_x86_64.so "$RT0"/wop/ui_x86_64.so; do ln -sfn "$f" "$TOP/rt/wop/$(basename "$f")"; done
echo "built $NAME"; sha256sum "$TOP/rt/wop/qagame_x86_64.so"
