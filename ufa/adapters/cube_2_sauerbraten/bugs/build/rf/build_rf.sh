#!/bin/bash
# build_rf.sh <tree src dir>: SB-RF refill build (copy of bugs-work/sb10/build_sb10.sh, 2026-12-15). Changes: the only tree name
# accepted is patchedrf, the private WSL folder is /root/ufa-bugs-c2s/rf-patchedrf, and an existing output binary is never
# overwritten (the brief: never overwrite a build). Copies the client to <tree>/../bin/linux_64_client_ufa and prints its sha256.
set -e
T="$1"
case "$T" in [A-Za-z]:*) T=$(wslpath -u "$T");; esac
N=$(basename "$(dirname "$T")")
case "$N" in patchedrf) ;; *) echo "unknown tree name $N"; exit 2;; esac
if [ -e "$T/../bin/linux_64_client_ufa" ]; then echo "refusing: $T/../bin/linux_64_client_ufa exists"; exit 3; fi
B=/root/ufa-bugs-c2s/rf-$N
mkdir -p "$B/src"
rsync -a --delete --exclude '*.o' --exclude sauer_client --exclude make.log "$T/" "$B/src/"
cd "$B/src"
make -j4 client > make.log 2>&1 || { grep -E "error|undefined" make.log | head -30; exit 1; }
mkdir -p "$T/../bin"
cp sauer_client "$T/../bin/linux_64_client_ufa"
sha256sum "$T/../bin/linux_64_client_ufa"
