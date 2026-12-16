#!/bin/bash
# Build one working copy of the OpenArena game module into its own runtime (bug worker 2026-12-03).
#   wsl.exe -d Ubuntu --exec bash build_tree_oa.sh <windows path of the copy> [name]
# Same make command as hook/build_runtime.sh and bugs/build_tree.sh. Runtime /root/ufa-bugs-openarena/<name>/rt: the shipped
# oa_ded.x86_64 and paks are symlinks into the CORE clean runtime /root/ufa-N0026/rt (read only), baseoa/qagamex86_64.so is built here.
set -e
mkdir -p /root/ufa-bugs-openarena
WIN="$1"; NAME="${2:-$(basename "$1")}"
SRC=$(wslpath -u "$WIN")
TOP=/root/ufa-bugs-openarena/$NAME
RT0=/root/ufa-N0026/rt
# __DATE__ of the CORE clean pin build (2026-11-06), the only content difference of a rebuild apart from the build id
printf '%s
' '#!/bin/bash' "exec gcc -Wno-builtin-macro-redefined '-D__DATE__=\"Nov  6 2026\"' \"\$@\"" > /root/ufa-bugs-openarena/ccwrap.sh
chmod +x /root/ufa-bugs-openarena/ccwrap.sh
mkdir -p "$TOP/rt/baseoa" "$TOP/home/baseoa" "$TOP/gc" "$TOP/build"
cp -a "$SRC/code" "$SRC/ui" "$SRC/Makefile" "$SRC/Makefile.OpenArena" "$TOP/gc/"
cd "$TOP/gc"
make -j4 CC=/root/ufa-bugs-openarena/ccwrap.sh BUILD_GAME_SO=1 BUILD_GAME_QVM=0 BUILD_MISSIONPACK=0 BUILD_CLIENT=0 BUILD_SERVER=0 \
     BUILD_BASEGAME=1 BASEGAME=baseoa BUILD_DIR="$TOP/build" release > "$TOP/make.log" 2>&1 || { tail -30 "$TOP/make.log"; exit 4; }
SO=$(find "$TOP/build" -name 'qagamex86_64.so' | head -1)
[ -n "$SO" ] || { echo "no qagamex86_64.so built"; exit 5; }
install -m 755 "$SO" "$TOP/rt/baseoa/qagamex86_64.so.new"; mv -f "$TOP/rt/baseoa/qagamex86_64.so.new" "$TOP/rt/baseoa/qagamex86_64.so"
ln -sfn "$RT0/oa_ded.x86_64" "$TOP/rt/oa_ded.x86_64"
for f in "$RT0"/baseoa/*.pk3; do ln -sfn "$f" "$TOP/rt/baseoa/$(basename "$f")"; done
echo "built $NAME"; sha256sum "$TOP/rt/baseoa/qagamex86_64.so"
