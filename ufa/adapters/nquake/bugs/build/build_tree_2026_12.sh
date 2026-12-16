#!/bin/bash
# Build one KTX copy (hook, patched, sabotage) into a data directory, reproducing the CORE clean build conditions.
#   wsl.exe -d Ubuntu --exec bash build_tree_2026_12.sh <windows or wsl path of the copy (holds ktx/)>
# The clean CORE module (sha256 25095721...) was built from /mnt/d/fps-slr/adapters/work/R63090/ktx into /root/ufa-R63090/b-ktx with
# cmake Ninja Release -DUFA_HOOK, and embeds the compile date "Nov  3 2026, 03:22:00" (__DATE__). To get the same bytes from a copy the build runs
# in a PRIVATE mount namespace (unshare -m): the copy is bind mounted over that source path, a fresh empty build dir is bind mounted over
# /root/ufa-R63090/b-ktx, and SOURCE_DATE_EPOCH=1793676120 fixes __DATE__ and __TIME__. The real tree is never written (private namespace).
# Output: /root/bugs-nquake/builds/<name>/{build,data} where data is a copy of the clean data directory with qw/qwprogs.so replaced.
set -e
SRC="$1"
case "$SRC" in [A-Za-z]:*) SRC=$(wslpath -u "$SRC");; esac
NAME=$(basename "$SRC")
TOP=/root/bugs-nquake/builds/$NAME
D0=/root/ufa-R63090/data
[ -x "$D0/mvdsv" ] || { echo "no clean data at $D0"; exit 3; }
mkdir -p "$TOP"
rm -rf "$TOP/build" "$TOP/src"; mkdir -p "$TOP/build" "$TOP/src"
cp -a "$SRC/ktx/." "$TOP/src/"
unshare -m --propagation private bash -c "
set -e
mount --bind $TOP/src /mnt/d/fps-slr/adapters/work/R63090/ktx
mount --bind $TOP/build /root/ufa-R63090/b-ktx
export SOURCE_DATE_EPOCH=1793676120
cmake -S /mnt/d/fps-slr/adapters/work/R63090/ktx -B /root/ufa-R63090/b-ktx -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS=-DUFA_HOOK > $TOP/cmake.log 2>&1 || { tail -20 $TOP/cmake.log; exit 4; }
ninja -C /root/ufa-R63090/b-ktx > $TOP/ninja.log 2>&1 || { grep -E 'error|Error' $TOP/ninja.log | head -20; exit 5; }
"
[ -f "$TOP/build/qwprogs.so" ] || { echo "no qwprogs.so built"; exit 6; }
if [ ! -d "$TOP/data" ]; then
    cp -a "$D0" "$TOP/data"
    rm -f "$TOP/data/qw/server.cfg"
fi
install -m 755 "$TOP/build/qwprogs.so" "$TOP/data/qw/qwprogs.so"
echo "built $NAME"
sha256sum "$TOP/data/qw/qwprogs.so" "$TOP/data/mvdsv"
