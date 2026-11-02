#!/bin/bash
# Recreate the patched working copy from the pristine download, then build it.
# The pristine tree under /mnt/d/fps-slr/games is only read.
#   bash apply.sh           apply the hook and build
#   bash apply.sh --revert  restore the working copy's sources to pristine
set -e
PRISTINE=/mnt/d/fps-slr/games/R26857-ex-astris/src
WORK=/mnt/d/fps-slr/adapters/work/R26857/src
HOOK="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$WORK"
rsync -a --delete --exclude=barcodegame --exclude=barcodeserver --exclude='libhydra*.so' "$PRISTINE/" "$WORK/"
if [ "$1" = "--revert" ]; then
    echo "reverted: $WORK now matches the pristine sources"
    exit 0
fi
cd "$WORK"
# Upstream sources are CRLF and the patch is LF, so normalise exactly the files it touches.
for f in $(grep '^+++ b/' "$HOOK/ufa.patch" | cut -f1 | sed 's|^+++ b/||'); do
    if [ -f "$f" ]; then
        sed -i 's/\r$//' "$f"
    fi
done
patch -p1 -N < "$HOOK/ufa.patch"
bash "$HOOK/build.sh"
