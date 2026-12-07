#!/bin/bash
# build7.sh: build the 2026-12-07 round copies (patched7, sab7) of Blue Nebula; copy of ../build.sh with its own kinds so the 2026-12-03 builds are untouched.
# Persistent per kind tree /root/ufa-bugs/blue_nebula/<kind> so rebuilds are incremental. Never touches the hook tree or any pinned file.
set -e
T="$1"
case "$T" in *patched7*) K=patched7;; *sab7*) K=sab7;; *) echo "unknown tree $T (build7 builds only patched7 or sab7)"; exit 2;; esac
case "$T" in [A-Za-z]:*) T=$(wslpath -u "$T" 2>/dev/null || true);; esac
[ -d "$T" ] || T=/mnt/d/fps-slr/bugs-2026-12/blue_nebula/$K/src
H=/root/ufa-bugs/blue_nebula/hook
B=/root/ufa-bugs/blue_nebula/$K
if [ ! -d "$B/src" ]; then
  mkdir -p "$B"
  rsync -a --exclude build --exclude bin "$H/" "$B/"
  mkdir -p "$B/bin"
fi
# overlay only the touched files (the patched copy holds only those); checksum compare, new mtime on change so make rebuilds them
rsync -rlc --no-t "$T/" "$B/src/"
mkdir -p "$B/build" && cd "$B/build"
[ -f Makefile ] || cmake .. -DCMAKE_BUILD_TYPE=Release -DBUILD_SERVER=OFF -DBUILD_GENKEY=OFF > cmake.log 2>&1 || { tail -30 cmake.log; exit 1; }
nice -n 15 make -j6 > make.log 2>&1 || { grep -E "error|Error" make.log | head -30; exit 1; }
mkdir -p "$B/bin"
cp bin/blue-nebula_linux "$B/bin/blue-nebula_ufa"
sha256sum "$B/bin/blue-nebula_ufa"
