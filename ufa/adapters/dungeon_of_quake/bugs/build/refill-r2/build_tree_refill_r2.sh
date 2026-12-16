#!/bin/bash
# ROUND 2 refill copy of bugs-work/refill/build_tree_refill.sh (only the folder names changed), itself a copy of bugs-work/more1208/build_tree_2026_12_08.sh (2026-12-15). Changes, disclosed: the output root is the NEW folder
# /root/ufa-R00105/rf1215r2 (never the frozen b1208 builds), only the patched build is made (hook_only stays the frozen pinned
# hook_only build), the compile output goes to /root/ufa-R00105/rf1215r2-build, and the DLL is also copied to the Windows record folder
# D:\fps-slr\bugs-2026-12\dungeon_of_quake\refill-2026-12-15-r2 (refused if a DLL is already there: never overwrite a build).
# Run inside WSL Ubuntu: build_tree_refill_r2.sh <tree>, <tree> holding the refill ufahk.c; ufahk.def from the frozen hook_only tree.
set -e
T="$1"
case "$T" in
  /mnt/*) ;;
  [A-Za-z]:*) d=$(echo "${T:0:1}" | tr 'A-Z' 'a-z'); r=$(echo "${T:2}" | tr '\' '/'); T="/mnt/$d$r" ;;
esac
P=/root/ufa-R00105/rf1215r2
G=$P/patched/game
W=/root/ufa-R00105/bugs1203/wp
DEF=/mnt/d/fps-slr/bugs-2026-12/dungeon_of_quake/trees/hook_only/ufahk.def
WIN=/mnt/d/fps-slr/bugs-2026-12/dungeon_of_quake/refill-2026-12-15-r2
if [ ! -e $W/.done ]; then echo "missing private prefix $W" >&2; exit 2; fi
if [ -e $G/UFAHK.dll ] || [ -e $WIN/UFAHK.dll ]; then echo "refill build exists already, refusing to overwrite" >&2; exit 3; fi
mkdir -p $P/patched $WIN
if [ ! -e $G/dq_ufa.exe ]; then
  rm -rf $G
  cp -a /root/r00105/game $G
fi
O=/root/ufa-R00105/rf1215r2-build
mkdir -p $O
x86_64-w64-mingw32-gcc -O2 -shared -static-libgcc -o $O/UFAHK.dll "$T/ufahk.c" "$DEF" -lws2_32 -luser32 -lgdi32 -lm
cp $O/UFAHK.dll $G/UFAHK.dll
cp $O/UFAHK.dll $WIN/UFAHK.dll
sha256sum $G/UFAHK.dll $WIN/UFAHK.dll $G/dq_ufa.exe $G/dungeon_of_quake.orig "$T/ufahk.c"
