#!/bin/bash
# Build one world_of_padman game module copy for the bug phase (2026-12-03), exact compile line of hook/build_runtime.sh,
# with the debug prefix map so the module can equal the CORE clean module by hash.
#   wsl.exe -d Ubuntu --exec bash build_tree.sh <windows path of the copy> <name>
set -e
SRC=$(wslpath -u "$1"); NAME="$2"
TOP=/root/bugs-wop/$NAME
RT0=/root/ufa-R61940/rt
mkdir -p "$TOP/rt/wop" "$TOP/home/wop" "$TOP/gc" "$TOP/obj"
rm -rf "$TOP/gc/code"
cp -a "$SRC/code" "$TOP/gc/"
GD=$TOP/gc/code/game
SRCS=$(sed -n '/^set(SRCS/,/^)/p' $GD/CMakeLists.txt | grep '\.c' | tr -d '\t')
cd $GD
gcc -shared -fPIC -O2 -fno-strict-aliasing -g -DNDEBUG -DQAGAME -DPRODUCT_VERSION='"1.7.0"' \
    -fdebug-prefix-map=$GD=/root/ufa-R61940/gc/code/game -Wno-builtin-macro-redefined '-D__DATE__="Nov  4 2026"' \
    -w -o "$TOP/obj/qagame_x86_64.so" $SRCS g_syscalls.c thesis_ctl.c -lm -Wl,--no-undefined > "$TOP/make.log" 2>&1 || { tail -30 "$TOP/make.log"; exit 4; }
install -m 755 "$TOP/obj/qagame_x86_64.so" "$TOP/rt/wop/qagame_x86_64.so.new"
mv -f "$TOP/rt/wop/qagame_x86_64.so.new" "$TOP/rt/wop/qagame_x86_64.so"
for f in wopded.x86_64 wop.x86_64 renderer_opengl1_x86_64.so; do ln -sfn "$RT0/$f" "$TOP/rt/$f"; done
for f in "$RT0"/wop/*.pk3 "$RT0"/wop/*.cfg "$RT0"/wop/cgame_x86_64.so "$RT0"/wop/ui_x86_64.so; do ln -sfn "$f" "$TOP/rt/wop/$(basename "$f")"; done
echo "built $NAME"; sha256sum "$TOP/rt/wop/qagame_x86_64.so"
