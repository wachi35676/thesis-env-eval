#!/bin/bash
# Build the proxy DLL in WSL with the i686 mingw cross compiler.
# Usage: build.sh <pristine my_irr_wrapper.dll> <output dir>
set -e
ORIG="$1"; OUT="$2"; HERE="$(cd "$(dirname "$0")" && pwd)"
OVERRIDE="IrrAddCamera IrrGetMesh IrrStart IrrRunning IrrEndScene IrrKeyEventAvailable IrrReadKeyEvent IrrMouseEventAvailable IrrReadMouseEvent IrrSetMousePosition IrrDisplayMouse IrrCreateCombinedCollisionGroup IrrSetNodePosition IrrSetCameraTarget Irr2DFontDraw"
i686-w64-mingw32-objdump -p "$ORIG" | awk '/Ordinal\/Name Pointer/{f=1;next} f&&/^\t*\[/{print $NF} f&&/^$/{f=0}' > "$OUT/exports.txt"
{
  echo "LIBRARY my_irr_wrapper"
  echo "EXPORTS"
  while read -r n; do
    if echo " $OVERRIDE " | grep -q " $n "; then echo "  $n"; else echo "  $n=my_irr_wrapper_orig.$n"; fi
  done < "$OUT/exports.txt"
} > "$OUT/proxy.def"
i686-w64-mingw32-gcc -O2 -shared -static-libgcc -o "$OUT/my_irr_wrapper.dll" "$HERE/hook.c" "$OUT/proxy.def" -lws2_32 -lwinmm
wc -l "$OUT/exports.txt"
