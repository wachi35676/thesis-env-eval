#!/bin/bash
# build10.sh NAME: build one NX10 engine in /root/bugs-nexuiz/NAME from a copy of the frozen hooked engine build directory
# /root/ufa-N0409-build (only read). NAME hook = hook only rebuild (no NX10 block); probe = NX10 blocks, -DUFA_NX10 -DUFA_NX10_PROBE;
# patched = NX10 blocks, -DUFA_NX10. Every object is recompiled (all .o removed). Low priority, two jobs.
set -e -o pipefail
NAME=$1
OLD=/root/ufa-N0409-build
NEW=/root/bugs-nexuiz/$NAME
HERE=/mnt/d/wt/bugs-nexuiz/bugs-work/more10/engine
mkdir -p /root/bugs-nexuiz
[ ! -e "$NEW" ] || { echo "$NEW exists"; exit 2; }
cp -a "$OLD" "$NEW"
cd "$NEW"
rm -f *.o *.d darkplaces-glx h20-make.log
EXTRA="-DUFA_HOOK -w -fcommon -std=gnu89"
case "$NAME" in
  hook) ;;
  probe) python3 $HERE/apply10.py apply "$NEW"; EXTRA="$EXTRA -DUFA_NX10 -DUFA_NX10_PROBE" ;;
  patched) python3 $HERE/apply10.py apply "$NEW"; EXTRA="$EXTRA -DUFA_NX10" ;;
  *) echo "unknown $NAME"; exit 3 ;;
esac
nice -n 19 make -j2 cl-release DP_MAKE_TARGET=linux DP_FS_BASEDIR= CFLAGS_EXTRA="$EXTRA" > "$NEW/nx10-make.log" 2>&1 || { grep -E 'error|Error|undefined' "$NEW/nx10-make.log" | head -20; exit 5; }
[ -x "$NEW/darkplaces-glx" ] || { echo 'no binary'; exit 6; }
echo "built $NAME flags: $EXTRA"
sha256sum "$NEW/darkplaces-glx" "$NEW/ufa_hook.c" "$NEW/sv_main.c"
