#!/bin/bash
# build_sb10.sh <tree src dir>: SB10 build (cube_2_sauerbraten bug worker, 2026-12-10). Builds the tree in a private WSL folder
# /root/ufa-bugs-c2s/sb10-<name> (name = the folder above src: hook or patched), copies the client to <tree>/../bin/linux_64_client_ufa
# and prints its sha256. Never touches the November rollout folders (/root/ufa-N0306-S/...).
set -e
T="$1"
case "$T" in [A-Za-z]:*) T=$(wslpath -u "$T");; esac
N=$(basename "$(dirname "$T")")
case "$N" in hook|patched) ;; *) echo "unknown tree name $N"; exit 2;; esac
B=/root/ufa-bugs-c2s/sb10-$N
mkdir -p "$B/src"
rsync -a --delete --exclude '*.o' --exclude sauer_client --exclude make.log "$T/" "$B/src/"
cd "$B/src"
make -j4 client > make.log 2>&1 || { grep -E "error|undefined" make.log | head -30; exit 1; }
mkdir -p "$T/../bin"
cp sauer_client "$T/../bin/linux_64_client_ufa"
sha256sum "$T/../bin/linux_64_client_ufa"
