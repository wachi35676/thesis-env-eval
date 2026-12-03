#!/bin/bash
# unv_build.sh <windows path of a copy> [jobs]: bring the private tree /root/bugs-unv/<basename>/src/src to hook copy + the files of the copy
# (the controller writes only the touched files into a patched copy), content compare so only really changed files get a new mtime,
# then build with build_tree.sh. The tree is first cloned from the built hook tree when missing.
set -e
CP=$(wslpath -u "$1"); N=$(basename "$CP"); T=/root/bugs-unv/$N
HOOK=/mnt/d/fps-slr/bugs-2026-12/unvanquished/work/hook
if [ ! -d $T/src ]; then
  mkdir -p $T/rt/bin $T/home
  cp -a /root/bugs-unv/hook/src $T/src
  cp -a /root/bugs-unv/hook/build $T/build
fi
rsync -a --checksum --delete "$HOOK/" $T/src/src/
[ "$N" = hook ] || rsync -a --checksum "$CP/" $T/src/src/
bash /mnt/d/wt/bugs-unvanquished/bugs-work/build_tree.sh $N ${2:-4}
