#!/bin/bash
# PLAN BUG ROUND librequake 2026-12-16 build of one QuakeC copy. A COPY of bugs-work/refill2/build_tree_rf2.sh with ONE change: the WSL
# build folder is /root/ufa-R00045/bugs/pb1216-<name> (was rf1215r2-<name>), so no frozen build folder is touched.
# usage: build_tree_pb.sh <windows path of copy> (basename patched)
set -e
WIN="$1"; SRC=$(wslpath -u "$WIN"); NAME=$(basename "$SRC")
QCC=/mnt/d/fps-slr/tools/compilers/fteqcc-fteqw/fteqcc
TOP=/root/ufa-R00045/bugs/pb1216-$NAME
PAKS=/mnt/d/fps-slr/adapters/work/R00045/data/id1
[ -e "$TOP" ] && { echo "refusing: $TOP exists (never overwrite a build)"; exit 3; }
mkdir -p "$TOP/w/lq1" "$TOP/data/id1" "$TOP/data/ufabugs"
rm -rf "$TOP/w/qcsrc"; cp -a "$SRC/qcsrc" "$TOP/w/qcsrc"; rm -f "$TOP/w/lq1/progs.dat"
( cd "$TOP/w" && "$QCC" qcsrc/progs.src -D__LIBREQUAKE__ -O3 > "$TOP/qcc.log" 2>&1 ) || { tail -30 "$TOP/qcc.log"; exit 4; }
[ -f "$TOP/w/lq1/progs.dat" ] || { tail -20 "$TOP/qcc.log"; exit 5; }
install -m 644 "$TOP/w/lq1/progs.dat" "$TOP/data/ufabugs/progs.dat"
ln -sfn "$PAKS/pak0.pak" "$TOP/data/id1/pak0.pak"; ln -sfn "$PAKS/pak1.pak" "$TOP/data/id1/pak1.pak"
cp -f "$TOP/data/ufabugs/progs.dat" "$SRC/lq1/progs.dat" 2>/dev/null || { mkdir -p "$SRC/lq1"; cp -f "$TOP/data/ufabugs/progs.dat" "$SRC/lq1/progs.dat"; }
echo "built $NAME"; sha256sum "$TOP/data/ufabugs/progs.dat"
