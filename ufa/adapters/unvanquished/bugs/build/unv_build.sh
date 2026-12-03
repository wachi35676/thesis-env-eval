#!/bin/bash
# unv_build.sh <windows path of a copy of src/src> : sync the copy into the private tree /root/bugs-unv/<basename>/src/src (content compare, so only
# really changed files get a new mtime) and build it with build_tree.sh. The tree is first cloned from the built hook tree when missing.
set -e
CP=$(wslpath -u "$1"); N=$(basename "$CP"); T=/root/bugs-unv/$N
if [ ! -d $T/src ]; then
  mkdir -p $T/rt/bin $T/home
  cp -a /root/bugs-unv/hook/src $T/src
  cp -a /root/bugs-unv/hook/build $T/build
fi
rsync -a --checksum --delete "$CP/" $T/src/src/
bash /mnt/d/wt/bugs-unvanquished/bugs-work/build_tree.sh $N ${2:-4}
