#!/bin/bash
# Build the working copy on WSL ext4. Never touches the pristine download.
# Usage: apply.sh <hook source dir as a Linux path>
set -e
SRC=${1:-/mnt/c/Users/wasif/Documents/GitHub/thesis-env-eval/ufa/adapters/dungeon_of_quake/hook}
W=/root/r00105
PRISTINE=/mnt/d/fps-slr/games/R00105-dungeonofquake/game/build
SHA=2909f4e4a4cfec834bfcef2c37831b510fb0173b0d80e0b4b058c02df47de98a
mkdir -p $W
[ -d $W/game ] || cp -r "$PRISTINE" $W/game
[ -f $W/game/dungeon_of_quake.orig ] || cp "$PRISTINE/dungeon_of_quake.exe" $W/game/dungeon_of_quake.orig
echo "$SHA  $W/game/dungeon_of_quake.orig" | sha256sum -c --quiet
python3 - "$W/game" <<'PY'
import sys
g = sys.argv[1]
b = open(g + '/dungeon_of_quake.orig', 'rb').read()
assert b.count(b'WINMM.dll\0') == 1
open(g + '/dq_ufa.exe', 'wb').write(b.replace(b'WINMM.dll\0', b'UFAHK.dll\0'))
PY
if [ ! -f $W/game/UFAHK.dll ] || [ "$SRC/ufahk.c" -nt $W/game/UFAHK.dll ]; then
  x86_64-w64-mingw32-gcc -O2 -shared -static-libgcc -o $W/game/UFAHK.dll "$SRC/ufahk.c" "$SRC/ufahk.def" -lws2_32 -luser32 -lgdi32 -lm
fi
if [ ! -f $W/wp/.done ]; then
  rm -rf $W/wp
  export WINEPREFIX=$W/wp WINEARCH=win64 WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml="
  timeout 170 wineboot -i; timeout 100 wineserver -w; touch $W/wp/.done
fi
echo applied
