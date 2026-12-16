#!/bin/bash
# build one Red Eclipse working copy (a src dir) the way the c14 clean tree was built, and copy the binary to <tree>/../bin/redeclipse_ufa. Incremental.
set -e
T="$1"
case "$T" in [A-Za-z]:*) T=$(wslpath -u "$T");; esac
cd "$T"
nice -n 10 make -j4 client INSTDIR=../bin/amd64 WANT_DISCORD= WANT_STEAM= > make.log 2>&1 || { grep -E "error|Error " make.log | head -30; exit 1; }
mkdir -p ../bin
cp redeclipse_linux ../bin/redeclipse_ufa
sha256sum ../bin/redeclipse_ufa
