#!/bin/bash
# REFILL COPY (warsow refill 2026-12-14) of bugs-work/more8/mkbuild8.sh: only the output root (/root/bugs-warsow8rf) and the inner script path changed.
# usage: mkbuild_rf.sh <name> <windows path of trees8/<name>>   (WS8, 2026-12-08; adapted from bugs-work/mkbuild.sh of 2026-12-03)
# Builds libgame_x86_64.so in a private mount namespace (unshare -m) with a copy of the CORE clean build dir bind mounted at its
# original path /root/ufa-N0036/build, so every path the compiler sees equals the clean build's. Only changed files recompile
# (flags of hook/build_runtime.sh, via bugs-work/mkbuild_inner.sh). Output /root/bugs-warsow8rf/<name>/build.
set -eo pipefail
NAME=$1; SRC=$(wslpath -u "$2")
W=/root/bugs-warsow8rf/$NAME
[ -e $W ] && { echo "$W exists"; exit 4; }
mkdir -p $W
cp -a /root/ufa-N0036/build $W/build
mkdir -p $W/src
rsync -a --exclude obj --exclude '*.so' $SRC/ $W/src/
CH=$( (cd $W/src; for f in $(find game gameshared -type f \( -name '*.cpp' -o -name '*.c' -o -name '*.h' -o -name '*.hpp' \) | sort); do if ! cmp -s $f /root/ufa-N0036/build/source/$f; then echo $f; fi; done) )
echo "changed: $CH"; echo "$CH" > $W/changed.txt
unshare -m bash /mnt/d/wt/bugs-warsow-refill/bugs-work/rf/mkbuild_inner_rf.sh $W "$CH" > $W/build.log 2>&1 || { tail -30 $W/build.log; exit 7; }
sha256sum $W/build/source/game/libgame_x86_64.so | tee $W/libgame.sha256
