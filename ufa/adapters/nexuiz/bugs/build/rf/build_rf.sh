#!/bin/bash
# build_rf.sh NAME (nexuiz refill NX10-RF, 2026-12-15; form of the frozen bugs-work/more10/engine/build10.sh, which is not edited):
# build one engine in /root/bugs-nexuiz/NAME from a copy of the frozen hooked engine build directory /root/ufa-N0409-build (only read).
#   refill-frozencheck  the FROZEN recipe (apply10.py apply, -DUFA_NX10): every object must equal the frozen /root/bugs-nexuiz/patched
#                       objects byte for byte (the binary differs only by builddate.c), sv_main.c and ufa_hook.c equal the frozen ones
#   refill-patched      the frozen NX10 blocks (apply10.py apply) plus the NX10-RF blocks (apply_rf.py apply), -DUFA_NX10 -DUFA_NX10RF
# Every object is recompiled (all .o removed). Low priority, two jobs. Refuses if NAME exists.
set -e -o pipefail
NAME=$1
OLD=/root/ufa-N0409-build
NEW=/root/bugs-nexuiz/$NAME
FROZEN_ENGINE_DIR=/mnt/d/wt/bugs-nexuiz-refill/bugs-work/more10/engine
HERE=/mnt/d/wt/bugs-nexuiz-refill/bugs-work/rf
[ ! -e "$NEW" ] || { echo "$NEW exists"; exit 2; }
cp -a "$OLD" "$NEW"
cd "$NEW"
rm -f *.o *.d darkplaces-glx h20-make.log
EXTRA="-DUFA_HOOK -w -fcommon -std=gnu89 -DUFA_NX10"
case "$NAME" in
  refill-frozencheck) python3 $FROZEN_ENGINE_DIR/apply10.py apply "$NEW" ;;
  refill-patched) python3 $FROZEN_ENGINE_DIR/apply10.py apply "$NEW"; python3 $HERE/apply_rf.py apply "$NEW"; EXTRA="$EXTRA -DUFA_NX10RF" ;;
  *) echo "unknown $NAME"; exit 3 ;;
esac
nice -n 19 make -j2 cl-release DP_MAKE_TARGET=linux DP_FS_BASEDIR= CFLAGS_EXTRA="$EXTRA" > "$NEW/nx10rf-make.log" 2>&1 || { grep -E 'error|Error|undefined' "$NEW/nx10rf-make.log" | head -20; exit 5; }
[ -x "$NEW/darkplaces-glx" ] || { echo 'no binary'; exit 6; }
echo "built $NAME flags: $EXTRA"
sha256sum "$NEW/darkplaces-glx" "$NEW/ufa_hook.c" "$NEW/sv_main.c"
