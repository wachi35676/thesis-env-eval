#!/bin/bash
# build_rf.sh (refill OA8-RF, 2026-12-14): build the refill game module from the refill tree, the frozen recipe of
# bugs-work/harness/build_tree_oa.sh (same make command, ccwrap with the __DATE__ of the CORE clean pin build) with every file under
# D:\fps-slr\bugs-2026-12\openarena\refill-2026-12-14 (no new folder outside D:\fps-slr). Runtime <TOP>/rt: the shipped oa_ded.x86_64
# and paks are symlinks into the CORE clean runtime /root/ufa-N0026/rt (read only), as for the frozen patched runtime; only
# baseoa/qagamex86_64.so is built here. Refuses if the module already exists (a build is never overwritten).
#   wsl.exe -d Ubuntu --exec bash build_rf.sh
set -e
TOP=/mnt/d/fps-slr/bugs-2026-12/openarena/refill-2026-12-14
SRC=$TOP/tree
RT0=/root/ufa-N0026/rt
[ -e "$TOP/rt/baseoa/qagamex86_64.so" ] && { echo "refused: $TOP/rt/baseoa/qagamex86_64.so exists"; exit 3; }
mkdir -p "$TOP/rt/baseoa" "$TOP/home/baseoa" "$TOP/gc" "$TOP/build" "$TOP/bin"
printf '%s\n' '#!/bin/bash' "exec gcc -Wno-builtin-macro-redefined '-D__DATE__=\"Nov  6 2026\"' \"\$@\"" > "$TOP/bin/ccwrap.sh"
chmod +x "$TOP/bin/ccwrap.sh"
cp -a "$SRC/code" "$SRC/ui" "$SRC/Makefile" "$SRC/Makefile.OpenArena" "$TOP/gc/"
cd "$TOP/gc"
make -j4 CC="$TOP/bin/ccwrap.sh" BUILD_GAME_SO=1 BUILD_GAME_QVM=0 BUILD_MISSIONPACK=0 BUILD_CLIENT=0 BUILD_SERVER=0 \
     BUILD_BASEGAME=1 BASEGAME=baseoa BUILD_DIR="$TOP/build" release > "$TOP/make.log" 2>&1 || { tail -30 "$TOP/make.log"; exit 4; }
SO=$(find "$TOP/build" -name 'qagamex86_64.so' | head -1)
[ -n "$SO" ] || { echo "no qagamex86_64.so built"; exit 5; }
install -m 755 "$SO" "$TOP/rt/baseoa/qagamex86_64.so"
ln -sfn "$RT0/oa_ded.x86_64" "$TOP/rt/oa_ded.x86_64"
for f in "$RT0"/baseoa/*.pk3; do ln -sfn "$f" "$TOP/rt/baseoa/$(basename "$f")"; done
echo "built refill"; sha256sum "$TOP/rt/baseoa/qagamex86_64.so"
