#!/bin/bash
# usage: mkbuild.sh <name> <windows-or-wsl copy root holding game/ and gameshared/>
# Builds libgame_x86_64.so from <copy> in a private mount namespace so that every path the compiler and linker see equals the CORE
# clean build's (/root/ufa-N0036/build). Objects of unchanged files are reused from a copy of the clean build dir. Changed files are
# found by content against the clean hook source and recompiled with the exact flags of hook/build_runtime.sh. Then the module is
# packed into a copy of the clean modules_21.pk3 and a runtime tree /root/bugs-warsow/<name>/rt is made (links, same path length rule not needed).
set -eo pipefail
NAME=$1; SRC=$(wslpath -u "$2")
W=/root/bugs-warsow/$NAME
mkdir -p $W
rm -rf $W/build; cp -a /root/ufa-N0036/build $W/build
rm -rf $W/src; mkdir -p $W/src
rsync -a --exclude obj --exclude '*.so' $SRC/ $W/src/
CH=$( (cd $W/src; for f in $(find game gameshared -type f \( -name '*.cpp' -o -name '*.c' -o -name '*.h' -o -name '*.hpp' \) | sort); do if ! cmp -s $f /root/ufa-N0036/build/source/$f; then echo $f; fi; done) )
CH="$CH $FORCE"; echo "changed: $CH"
echo "$CH" > $W/changed.txt
unshare -m bash /mnt/d/wt/bugs-warsow/bugs-work/mkbuild_inner.sh $W "$CH"
sha256sum $W/build/source/game/libgame_x86_64.so | tee $W/libgame.sha256
