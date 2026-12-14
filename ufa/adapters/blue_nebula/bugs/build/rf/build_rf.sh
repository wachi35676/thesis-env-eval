#!/bin/bash
# build_rf.sh: build the REFILL copy (patchedrf) of Blue Nebula, or the recipe check copy (rfchk7) of the FROZEN patched7 source.
# Copy of bugs-work/more/build7.sh (frozen tag bugs-blue_nebula-freeze2) with its own kinds, so the pinned patched7 tree and binary are
# never touched: kind patchedrf builds D:/fps-slr/bugs-2026-12/blue_nebula/refill-2026-12-14/src into /root/ufa-bugs/blue_nebula/patchedrf,
# kind rfchk7 builds the frozen D:/fps-slr/bugs-2026-12/blue_nebula/patched7/src into /root/ufa-bugs/blue_nebula/rfchk7 (recipe check:
# must give the frozen patched7 sha256 6d995bbf... or the difference is recorded). Same recipe otherwise: fresh tree rsynced from the hook
# tree, the touched files overlaid, cmake Release, make -j6, bin/blue-nebula_linux copied to bin/blue-nebula_ufa.
#   build_rf.sh patchedrf|rfchk7
set -e
K="$1"
case "$K" in
  patchedrf) T=/mnt/d/fps-slr/bugs-2026-12/blue_nebula/refill-2026-12-14/src;;
  rfchk7) T=/mnt/d/fps-slr/bugs-2026-12/blue_nebula/patched7/src;;
  *) echo "unknown kind $K (build_rf builds only patchedrf or rfchk7)"; exit 2;;
esac
H=/root/ufa-bugs/blue_nebula/hook
B=/root/ufa-bugs/blue_nebula/$K
if [ ! -d "$B/src" ]; then
  mkdir -p "$B"
  rsync -a --exclude build --exclude bin "$H/" "$B/"
  mkdir -p "$B/bin"
fi
rsync -rlc --no-t "$T/" "$B/src/"
mkdir -p "$B/build" && cd "$B/build"
[ -f Makefile ] || cmake .. -DCMAKE_BUILD_TYPE=Release -DBUILD_SERVER=OFF -DBUILD_GENKEY=OFF > cmake.log 2>&1 || { tail -30 cmake.log; exit 1; }
nice -n 15 make -j6 > make.log 2>&1 || { grep -E "error|Error" make.log | head -30; exit 1; }
mkdir -p "$B/bin"
cp bin/blue-nebula_linux "$B/bin/blue-nebula_ufa"
sha256sum "$B/bin/blue-nebula_ufa"
