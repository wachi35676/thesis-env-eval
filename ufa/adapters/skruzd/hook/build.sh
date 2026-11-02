#!/bin/bash
# Build the hook DLL in WSL with the i686 mingw cross compiler.
# Usage: build.sh <output dir>
set -e
OUT="$1"; HERE="$(cd "$(dirname "$0")" && pwd)"
cat > "$OUT/shelufa.def" <<'EOF'
LIBRARY SHELUFA
EXPORTS
  SHGetMalloc=SHELL32.SHGetMalloc
  SHGetPathFromIDListA=SHELL32.SHGetPathFromIDListA
  SHGetSpecialFolderLocation=SHELL32.SHGetSpecialFolderLocation
EOF
i686-w64-mingw32-gcc -O2 -fno-omit-frame-pointer -fno-strict-aliasing -shared -static-libgcc -o "$OUT/SHELUFA.DLL" \
    "$HERE/hook.c" "$OUT/shelufa.def" -lws2_32
ls -la "$OUT/SHELUFA.DLL"
