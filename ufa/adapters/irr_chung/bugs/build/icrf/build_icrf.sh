#!/bin/bash
# ICRF builds (irr_chung refill 2026-12-15; copy of bugs-work/ic10/build_ic10.sh pointed at bugs-work/icrf, plus an explicit
# --image-base equal to frozen b2's 0x67100000: without it the linker picks a base from the output name, which moved every
# relocated address when the frozen sources were rebuilt into a new folder).
#   build_icrf.sh portproof <out dir>
#   build_icrf.sh hook <pristine my_irr_wrapper.dll> <out dir>
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
CC=i686-w64-mingw32-gcc
EVALFLAGS="-O2 -msse2 -mfpmath=sse -ffp-contract=off"
case "$1" in
  portproof)
    OUT="$2"; mkdir -p "$OUT"
    $CC $EVALFLAGS -c -o "$OUT/ic10_eval.o" "$HERE/ic10_eval.c"
    $CC $EVALFLAGS -o "$OUT/portproof_main_rf.exe" "$HERE/portproof_main_rf.c" "$OUT/ic10_eval.o"
    sha256sum "$OUT/portproof_main_rf.exe" "$OUT/ic10_eval.o" ;;
  hook)
    ORIG="$2"; OUT="$3"; mkdir -p "$OUT"
    OVERRIDE="IrrAddCamera IrrGetMesh IrrStart IrrRunning IrrEndScene IrrKeyEventAvailable IrrReadKeyEvent IrrMouseEventAvailable IrrReadMouseEvent IrrSetMousePosition IrrDisplayMouse IrrCreateCombinedCollisionGroup IrrSetNodePosition IrrSetCameraTarget Irr2DFontDraw"
    i686-w64-mingw32-objdump -p "$ORIG" | awk '/Ordinal\/Name Pointer/{f=1;next} f&&/^\t*\[/{print $NF} f&&/^$/{f=0}' > "$OUT/exports.txt"
    {
      echo "LIBRARY my_irr_wrapper"
      echo "EXPORTS"
      while read -r n; do
        if echo " $OVERRIDE " | grep -q " $n "; then echo "  $n"; else echo "  $n=my_irr_wrapper_orig.$n"; fi
      done < "$OUT/exports.txt"
    } > "$OUT/proxy.def"
    $CC $EVALFLAGS -c -o "$OUT/ic10_eval.o" "$HERE/ic10_eval.c"
    $CC -O2 -shared -static-libgcc -I"$HERE" -Wl,--image-base=0x67100000 -o "$OUT/my_irr_wrapper.dll" "$HERE/hook_ic10.c" "$OUT/ic10_eval.o" "$OUT/proxy.def" -lws2_32 -lwinmm
    sha256sum "$OUT/my_irr_wrapper.dll" "$OUT/ic10_eval.o" ;;
  *) echo "usage: build_icrf.sh portproof <out> | hook <orig dll> <out>"; exit 2 ;;
esac
