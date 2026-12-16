#!/bin/bash
# usage: build_tree_et.sh <tree windows or wsl path>   (basename hook | patched | sabotage)
# Builds qagame of the tree in the clean path namespace (mkbuild.sh), installs it into /root/bg-et-<hook|patc|sabo>/rt (a copy of the clean runtime).
set -e
T="$1"; case "$T" in [A-Za-z]:*) T=$(wslpath -u "$T");; esac
B=$(basename "$T"); case "$B" in hook) N=hook;; patched) N=patc;; sabotage) N=sabo;; *) echo "bad tree $B"; exit 2;; esac
D=/root/bg-et-$N
[ -d $D/rt ] || { mkdir -p $D; cp -a /root/ufa-R48712/rt $D/rt; }
FULL=/root/bugs-et_legacy/$B-full
if [ "$B" != hook ]; then   # the controller writes only the touched files of a patched or sabotage copy: overlay them on the hook tree
  mkdir -p $FULL; rsync -a --delete /mnt/d/fps-slr/bugs-2026-12/et_legacy/hook/ $FULL/; rsync -a "$T"/ $FULL/; T=$FULL
fi
OUT=$(bash /mnt/d/wt/bugs-et_legacy/bugs-work/mkbuild.sh $B-build "$T" 2>&1) || { echo "$OUT" | tail -30; exit 5; }
echo "$OUT" | tail -12
install -m 755 /root/bugs-et_legacy/$B-build/build/legacy/qagame.mp.x86_64.so $D/rt/legacy/qagame.mp.x86_64.so.new
mv -f $D/rt/legacy/qagame.mp.x86_64.so.new $D/rt/legacy/qagame.mp.x86_64.so
echo "installed $N"; sha256sum $D/rt/legacy/qagame.mp.x86_64.so
