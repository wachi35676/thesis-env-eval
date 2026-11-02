#!/bin/bash
# Build the (patched) work copy. Sources are mirrored to WSL-native disk for compile
# speed, binaries are copied back next to the work copy's assets.
set -e
WORK=/mnt/d/fps-slr/adapters/work/R26857/src
B=/root/ufa_R26857/bsrc
HOOK="$(cd "$(dirname "$0")" && pwd)"
mkdir -p $B
rsync -a --exclude=/assets --exclude=/bin --exclude=/lib --exclude=/build --exclude='*.so' --exclude=barcodegame --exclude=barcodeserver $WORK/ $B/
cp "$HOOK/Makefile" $B/Makefile
cd $B
make -j${JOBS:-10} all > build.log 2>&1 || { grep -E "error|Error|^make" build.log | head -60; exit 1; }
cp -f barcodegame barcodeserver libhydra*.so $WORK/
ls -la $WORK/barcodegame $WORK/barcodeserver
