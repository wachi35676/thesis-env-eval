#!/bin/bash
# IC10 builds (irr_chung bug job), in WSL with the hook's own i686 mingw cross compiler (hook/build.sh).
#   build_ic10.sh portproof <out dir>                 the port proof exe (ic10_eval.c + portproof_main.c)
#   build_ic10.sh hook <pristine my_irr_wrapper.dll> <out dir>
#        the patched proxy: hook_ic10.c with hook/build.sh's flags and export list, linked with ic10_eval.c compiled as its own
#        unit with SSE double arithmetic (-msse2 -mfpmath=sse), so no x87 extended precision reaches a threshold test.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
CC=i686-w64-mingw32-gcc
EVALFLAGS="-O2 -msse2 -mfpmath=sse -ffp-contract=off"
case "$1" in
  portproof)
    OUT="$2"; mkdir -p "$OUT"
    $CC $EVALFLAGS -c -o "$OUT/ic10_eval.o" "$HERE/ic10_eval.c"
    $CC $EVALFLAGS -o "$OUT/portproof_main.exe" "$HERE/portproof_main.c" "$OUT/ic10_eval.o"
    sha256sum "$OUT/portproof_main.exe" "$OUT/ic10_eval.o" ;;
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
    $CC -O2 -shared -static-libgcc -I"$HERE" -o "$OUT/my_irr_wrapper.dll" "$HERE/hook_ic10.c" "$OUT/ic10_eval.o" "$OUT/proxy.def" -lws2_32 -lwinmm
    sha256sum "$OUT/my_irr_wrapper.dll" "$OUT/ic10_eval.o" ;;
  *) echo "usage: build_ic10.sh portproof <out> | hook <orig dll> <out>"; exit 2 ;;
esac
