#!/bin/bash
# Build the proxy DLL in WSL with the i686 mingw cross compiler.
# Usage: build.sh <pristine loadobj_chung.dll> <output dir>
set -e
ORIG="$1"; OUT="$2"; HERE="$(cd "$(dirname "$0")" && pwd)"
i686-w64-mingw32-objdump -p "$ORIG" | awk '/Ordinal\/Name Pointer/{f=1;next} f&&/^\t*\[/{print $NF} f&&/^$/{f=0}' > "$OUT/exports.txt"
{
  echo "LIBRARY loadobj_chung"
  echo "EXPORTS"
  while read -r n; do echo "  $n=loadobj_chung_orig.$n"; done < "$OUT/exports.txt"
} > "$OUT/proxy.def"
i686-w64-mingw32-gcc -O2 -shared -static-libgcc -o "$OUT/loadobj_chung.dll" "$HERE/hook.c" "$OUT/proxy.def" -lws2_32 -lwinmm -lgdi32 -luser32
wc -l "$OUT/exports.txt"
