#!/bin/bash
# Build the UFA-hooked Red Eclipse client in a WORKING COPY. Never touches the pristine download.
#   pristine download : /mnt/d/fps-slr/games/N0306-red-eclipse/game/redeclipse-2.0.0-win (read only)
#   working copy      : /mnt/d/fps-slr/adapters/work/N0306/game  (src, config, data, doc)
#   hooked binary     : /mnt/d/fps-slr/adapters/work/N0306/game/bin/redeclipse_ufa
# The hook is inert unless UFA_PORT is set (see ufa_hook.cpp).
set -e
HOOK="$(cd "$(dirname "$0")" && pwd)"
W=${1:-/mnt/d/fps-slr/adapters/work/N0306/game}   # optional argument: another working copy (injection pilot trees)
PRIS=/mnt/d/fps-slr/games/N0306-red-eclipse/game/redeclipse-2.0.0-win
mkdir -p "$W"
for d in src config doc data; do [ -d "$W/$d" ] || cp -r "$PRIS/$d" "$W/$d"; done
cp "$PRIS/version.txt" "$PRIS/branch.txt" "$W/"
# the patch always starts from the pristine text of each patched file
for f in engine/main.cpp engine/server.cpp engine/renderparticles.cpp engine/stain.cpp game/game.cpp game/entities.cpp Makefile; do cp "$PRIS/src/$f" "$W/src/$f"; done
cp "$HOOK/ufa_hook.cpp" "$W/src/game/ufa_hook.cpp"
python3 "$HOOK/patch_source.py" "$W"
cd "$W/src"
make -j4 client INSTDIR=../bin/amd64 WANT_DISCORD= WANT_STEAM= > make.log 2>&1 || { grep -E "error|Error " make.log | head -30; exit 1; }
mkdir -p "$W/bin"
cp redeclipse_linux "$W/bin/redeclipse_ufa"
sha256sum game/ufa_hook.cpp engine/main.cpp engine/server.cpp engine/renderparticles.cpp engine/stain.cpp game/game.cpp game/entities.cpp "$W/bin/redeclipse_ufa"
