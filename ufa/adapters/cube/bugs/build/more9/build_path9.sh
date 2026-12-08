#!/bin/bash
# build_path9.sh <tree src dir>: CU9 build (cube bug worker, 2026-12-09). Builds the tree in a private WSL folder
# /root/ufa-bugs-cube/cu9-<name> (name = the folder above src: hook or patched), copies the binary to <tree>/../bin/cube_client_ufa
# and prints its sha256. Never touches the 2026-12-03 folders (work/<name>, /root/ufa-bugs-cube/<name>).
set -e
T="$1"
case "$T" in [A-Za-z]:*) T=$(wslpath -u "$T");; esac
N=$(basename "$(dirname "$T")")
case "$N" in hook|patched) ;; *) echo "unknown tree name $N"; exit 2;; esac
B=/root/ufa-bugs-cube/cu9-$N
mkdir -p "$B/src"
[ -e "$B/enet" ] || ln -s /mnt/d/fps-slr/adapters/work/R61859/build/enet "$B/enet"
rsync -a --delete --exclude '*.o' --exclude cube_client --exclude cube_server --exclude make.log "$T/" "$B/src/"
cd "$B/src"
make client > make.log 2>&1 || { grep -E "error|undefined" make.log | head -30; exit 1; }
mkdir -p "$T/../bin"
cp cube_client "$T/../bin/cube_client_ufa"
sha256sum "$T/../bin/cube_client_ufa"
