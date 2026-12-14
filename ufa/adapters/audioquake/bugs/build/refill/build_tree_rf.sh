#!/bin/bash
# REFILL (2026-12-14) copy of bugs-work/more8/build_tree8.sh, changed only in the prefix (rf1214 instead of b1208, so the frozen build is never written). AQ8 (2026-12-08) build of one AudioQuake QuakeC copy, the 2026-12-03 recipe (build_tree_20261203.sh) under the b1208 prefix.
#   wsl.exe -d Ubuntu --exec bash build_tree8.sh <windows path of the copy>   (basename hook, patched or probe)
# zqcc compiles qc/agrip/progs.src; the data directory /root/ufa-R00305/bugs/rf1214-<name>/data is a symlink copy (cp -as) of the
# adapter's data directory with oq/qwprogs.dat the file built here. The adapter's default data directory is never written.
set -e
WIN="$1"
[ -n "$WIN" ] || { echo "usage: build_tree8.sh <tree>"; exit 2; }
SRC=$(wslpath -u "$WIN")
NAME=$(basename "$SRC")
QCC=/mnt/d/fps-slr/tools/compilers/zqcc/zqcc
D0=/mnt/d/fps-slr/adapters/work/R00305/data
TOP=/root/ufa-R00305/bugs/rf1214-$NAME
mkdir -p "$TOP"
rm -rf "$TOP/qc"
cp -a "$SRC/qc" "$TOP/qc"
( cd "$TOP/qc/agrip" && rm -f qwprogs.dat && "$QCC" -progs progs.src > "$TOP/zqcc.log" 2>&1 ) || { tail -30 "$TOP/zqcc.log"; exit 4; }
[ -f "$TOP/qc/agrip/qwprogs.dat" ] || { echo "no qwprogs.dat built"; tail -20 "$TOP/zqcc.log"; exit 5; }
if [ ! -d "$TOP/data" ]; then
    cp -as "$D0" "$TOP/data"
fi
rm -f "$TOP/data/oq/qwprogs.dat"
install -m 644 "$TOP/qc/agrip/qwprogs.dat" "$TOP/data/oq/qwprogs.dat.new"
mv -f "$TOP/data/oq/qwprogs.dat.new" "$TOP/data/oq/qwprogs.dat"
echo "built $NAME"
sha256sum "$TOP/data/oq/qwprogs.dat" "$D0/oq/qwprogs.dat"
grep -i -E "error|warning" "$TOP/zqcc.log" | head -20 || true
