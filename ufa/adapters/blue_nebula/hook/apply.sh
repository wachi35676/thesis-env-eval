#!/bin/bash
# Build the UFA-hooked Blue Nebula client in a WORKING COPY. Never touches the pristine download.
#   pristine download : /mnt/d/fps-slr/games/R46012-bluenebula   (Windows release v1.6.1, data only used)
#   working source    : /root/ufa/R46012/base   (git clone of github.com/blue-nebula/base, tag v1.6.1)
#   working data      : /root/ufa/R46012/game   (copy of the release's share/blue-nebula)
#   hooked binary     : /root/ufa/R46012/bin/blue-nebula_ufa
# The hook is inert unless UFA_PORT is set (see ufa_hook.cpp).
set -e
HOOK="$(cd "$(dirname "$0")" && pwd)"
W=/root/ufa/R46012
PRIS=/mnt/d/fps-slr/games/R46012-bluenebula/game/blue-nebula-v1.6.1-win64/share/blue-nebula
[ -d "$W/base" ] || { mkdir -p "$W"; git clone -q --depth 1 --branch v1.6.1 https://github.com/blue-nebula/base "$W/base"; (cd "$W/base" && git submodule update --init --depth 1 src/enet); }
[ -f "$W/game/data/.ufa_copied" ] || { mkdir -p "$W/game"; cp -a "$PRIS/." "$W/game/"; touch "$W/game/data/.ufa_copied"; }
cp "$HOOK/ufa_hook.cpp" "$W/base/src/game/ufa_hook.cpp"
python3 "$HOOK/patch_source.py" "$W/base"
mkdir -p "$W/base/build" && cd "$W/base/build"
cmake .. -DCMAKE_BUILD_TYPE=Release -DBUILD_SERVER=OFF -DBUILD_GENKEY=OFF > cmake.log 2>&1 || { tail -30 cmake.log; exit 1; }
make -j8 > make.log 2>&1 || { grep -E "error" make.log | head -30; exit 1; }
mkdir -p "$W/bin"
cp bin/blue-nebula_linux "$W/bin/blue-nebula_ufa"
cd "$W/base" && sha256sum src/game/ufa_hook.cpp src/engine/main.cpp src/engine/server.cpp src/game/game.cpp src/game/entities.cpp "$W/bin/blue-nebula_ufa"
