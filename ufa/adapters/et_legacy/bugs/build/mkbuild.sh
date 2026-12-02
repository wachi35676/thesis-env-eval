#!/bin/bash
# usage: mkbuild.sh <name> <srcdir-in-wsl>
# Builds qagame from <srcdir> inside a private mount namespace so every path the compiler sees equals the CORE clean build's
# (/mnt/d/fps-slr/adapters/work/R48712/src and /root/ufa-R48712/build). Objects are reused from a copy of the clean build dir
# unless the source differs from the clean hook source; changed files are compiled with __DATE__ pinned to the clean object's date.
set -e
NAME=$1; SRC=$2
W=/root/bugs-et_legacy/$NAME
CLEANSRC=/mnt/d/fps-slr/adapters/work/R48712/src
mkdir -p $W
rm -rf $W/build; cp -a /root/ufa-R48712/build $W/build
CH=$(rsync -rcni --exclude .git --exclude .vs $SRC/ $CLEANSRC/ | grep -E '^<f' | awk '{print $2}' || true)
CH="$CH $FORCE src/game/g_main.c src/game/g_cvars.c src/qcommon/version.c"; echo "changed:" $CH
rm -rf $W/src; mkdir -p $W/src; rsync -a --exclude .git --exclude .vs $SRC/ $W/src/
unshare -m bash /mnt/d/fps-slr/bugs-2026-12/et_legacy/mkbuild_inner.sh $W $CLEANSRC "$CH"
sha256sum $W/build/legacy/qagame.mp.x86_64.so
