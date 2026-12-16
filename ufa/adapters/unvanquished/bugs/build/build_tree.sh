#!/bin/bash
# build_tree.sh <name> [jobs]: incremental build of the sgame native exe of tree /root/bugs-unv/<name> inside a PRIVATE mount namespace in
# which the tree appears at the CORE paths /root/ufa-N0035/{src,build}. Same paths and flags as the CORE build, so the binary can equal the
# CORE clean pin by hash. Nothing outside /root/bugs-unv is written. Run as root in WSL.
set -e
N="$1"; J="${2:-4}"; T=/root/bugs-unv/$N
[ -d $T/src ] && [ -d $T/build ] || { echo "no tree $T"; exit 2; }
RT0=/root/ufa-N0035/rt
unshare -m --propagation private bash -c "
set -e
mount --bind $T/src /root/ufa-N0035/src
mount --bind $T/build /root/ufa-N0035/build
export SOURCE_DATE_EPOCH=1793707200
cd /root/ufa-N0035/build
ninja -j$J sgame-native-exe > $T/make.log 2>&1 || { grep -n 'error' $T/make.log | head -30; exit 5; }
install -m 755 /root/ufa-N0035/build/sgame-native-exe $T/rt/bin/sgame-native-exe.new
" 
mv -f $T/rt/bin/sgame-native-exe.new $T/rt/bin/sgame-native-exe
for f in $RT0/bin/*; do b=$(basename $f); [ "$b" = sgame-native-exe ] || ln -sfn $f $T/rt/bin/$b; done
ln -sfn $RT0/pkg $T/rt/pkg
echo "built $N"; sha256sum $T/rt/bin/sgame-native-exe
