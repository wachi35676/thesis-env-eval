#!/bin/bash
# Remove the hooked working copy. The pristine download is never touched.
set -euo pipefail
WORK=${WORK:-/mnt/d/fps-slr/adapters/work/R64227}
rm -rf "$WORK/src" "$WORK/inst" /root/ufa-R64227-zigcache
echo "reverted $WORK"
