#!/bin/bash
# Build one KTX copy (nq9-hook or nq9-patched) for round NQ9 (nquake bug worker, 2026-12-09), reproducing the CORE clean build
# conditions exactly as bugs-work/build_tree_2026_12.sh does (private mount namespace over the original source and build paths,
# SOURCE_DATE_EPOCH=1793676120), but into NEW folders: /root/bugs-nquake/nq9/<name>/build. The frozen builds under
# /root/bugs-nquake/builds are never written.
# Data folders: /root/bugs-nquake/nq9/<name>-<lane>/data for lanes A and B (the adapter rewrites qw/server.cfg at every launch, so
# each lane has its own). Every entry is a symlink into the clean data /root/ufa-R63090/data except qw/qwprogs.so (this build),
# qw/server.cfg (written by the adapter) and qw/demos (an empty folder of its own); qw itself is a real folder.
#   wsl.exe -d Ubuntu --exec bash build_tree9.sh <windows or wsl path of the copy (holds ktx/)>
set -e
SRC="$1"
case "$SRC" in [A-Za-z]:*) SRC=$(wslpath -u "$SRC");; esac
NAME=$(basename "$SRC")
case "$NAME" in nq9-*) ;; *) echo "refusing: the copy name must start with nq9-"; exit 2;; esac
TOP=/root/bugs-nquake/nq9/$NAME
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
for LANE in A B; do
    D="/root/bugs-nquake/nq9/$NAME-$LANE/data"
    rm -rf "/root/bugs-nquake/nq9/$NAME-$LANE"
    mkdir -p "$D/qw/demos"
    for e in "$D0"/*; do
        b=$(basename "$e")
        [ "$b" = qw ] && continue
        ln -s "$e" "$D/$b"
    done
    for e in "$D0"/qw/*; do
        b=$(basename "$e")
        case "$b" in qwprogs.so|server.cfg|demos) continue;; esac
        ln -s "$e" "$D/qw/$b"
    done
    install -m 755 "$TOP/build/qwprogs.so" "$D/qw/qwprogs.so"
done
echo "built $NAME"
sha256sum "$TOP/build/qwprogs.so" /root/bugs-nquake/nq9/$NAME-A/data/qw/qwprogs.so /root/bugs-nquake/nq9/$NAME-B/data/qw/qwprogs.so "$D0/mvdsv"
grep -c -i "warning" "$TOP/ninja.log" || true
