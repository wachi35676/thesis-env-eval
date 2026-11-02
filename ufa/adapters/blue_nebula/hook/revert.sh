#!/bin/bash
# Remove the UFA hook from the working source copy (the pristine download is never touched).
set -e
W=/root/ufa/R46012
cd "$W/base"
git checkout -- src/shared/tools.cpp src/engine/main.cpp src/engine/server.cpp src/game/game.cpp src/game/entities.cpp src/engine/renderparticles.cpp src/engine/decal.cpp src/cmake/build_client.cmake
rm -f src/game/ufa_hook.cpp "$W/bin/blue-nebula_ufa"
echo reverted
