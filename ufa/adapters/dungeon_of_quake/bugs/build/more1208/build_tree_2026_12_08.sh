#!/bin/bash
# Build one tree of the DQ8 bug set (2026-12-08, Dungeon of Quake). Run inside WSL Ubuntu: build_tree_2026_12_08.sh <tree>
# <tree> holds ufahk.c (hook_only or patched8 copy made by `python -m ufa.bugs apply`); ufahk.def is taken from the hook_only tree.
# Output: /root/ufa-R00105/b1208/<build>/game (build hook_only for the hook_only tree, patched for
# any other tree), a copy of the CORE clean game folder /root/r00105/game (never written to), with its own UFAHK.dll: the PINNED
# file byte for byte for hook_only (two compiles of one source differ in timestamp fields), a DLL compiled from the tree's
# source otherwise. The game folder must be on the WSL root filesystem: served from /mnt/d the game never opens its hook port
# (manual probe 2026-12-08 07:55, wine_probe.sh: hook_only from /mnt/d no listen in 100 s, the same bytes from /root listen in 14 s).
# The Wine prefix is the private one of the bug phase, /root/ufa-R00105/bugs1203/wp (copied once from /root/r00105/wp).
set -e
T="$1"
case "$T" in
  /mnt/*) ;;
  [A-Za-z]:*) d=$(echo "${T:0:1}" | tr 'A-Z' 'a-z'); r=$(echo "${T:2}" | tr '\' '/'); T="/mnt/$d$r" ;;
esac
NAME=$(basename "$T")
if [ "$NAME" = "hook_only" ]; then B=hook_only; else B=patched; fi
P=/root/ufa-R00105/b1208
G=$P/$B/game
W=/root/ufa-R00105/bugs1203/wp
if [ ! -e $W/.done ]; then
  echo "missing private prefix $W" >&2; exit 2
fi
mkdir -p $P/$B
if [ ! -e $G/dq_ufa.exe ]; then
  rm -rf $G
  cp -a /root/r00105/game $G
fi
if [ "$B" = "hook_only" ]; then
  cp /root/r00105/game/UFAHK.dll $G/UFAHK.dll
else
  O=/root/ufa-R00105/b1208-build
  mkdir -p $O
  x86_64-w64-mingw32-gcc -O2 -shared -static-libgcc -o $O/UFAHK.dll "$T/ufahk.c" "$(dirname "$T")/hook_only/ufahk.def" -lws2_32 -luser32 -lgdi32 -lm
  cp $O/UFAHK.dll $G/UFAHK.dll
fi
sha256sum $G/UFAHK.dll $G/dq_ufa.exe $G/dungeon_of_quake.orig
