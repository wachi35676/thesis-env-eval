#!/usr/bin/env bash
# Remove the working copy (the pristine download is never modified, so nothing else to revert).
set -euo pipefail
W=${UFA_WORK:-/mnt/d/fps-slr/adapters/work/R64391}
case "$W" in /mnt/d/fps-slr/adapters/work/R64391*) rm -rf "$W" /tmp/ufa_R64391; echo "removed $W and the Linux mirror";; *) echo "refusing: $W"; exit 1;; esac
