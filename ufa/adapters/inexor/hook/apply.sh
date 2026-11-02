#!/bin/bash
# Build the UFA-hooked Inexor client and server. Never touches the pristine download
# (D:\fps-slr\games\R01045-inexor). Runs as root in WSL Ubuntu.
#   build tree: /root/ufa_build/R01045 (Linux ext4, much faster than /mnt/d)
#   run tree:   /root/ufa_build/R01045/run (binaries, media copy, config files)
#   binaries are also copied to the working copy D:\fps-slr\adapters\work\R01045\bin
# Needs apt: libboost-dev libboost-filesystem-dev libenet-dev libsdl2-dev libsdl2-image-dev
#            libgl-dev zlib1g-dev ninja-build xvfb. spdlog 0.17.0 (the version in the game's own
#            dependencies.py) is cloned from its upstream, nothing else is fetched.
set -e
HOOK="$(cd "$(dirname "$0")" && pwd)"
GAME=/mnt/d/fps-slr/games/R01045-inexor
B=/root/ufa_build/R01045
WORK=/mnt/d/fps-slr/adapters/work/R01045
mkdir -p "$B/obj" "$B/src" "$B/run" "$WORK/bin"
[ -d "$B/spdlog" ] || git clone --depth 1 -b v0.17.0 https://github.com/gabime/spdlog.git "$B/spdlog"
rsync -a --delete --exclude .git "$GAME/src/inexor" "$B/src/"
python3 "$HOOK/patch_src.py" "$B/src"
mkdir -p "$B/src/inexor/hookc" "$B/src/inexor/hooks"
cp "$HOOK/ufa_hook.cpp" "$HOOK/ufa_enet_time.cpp" "$B/src/inexor/hookc/"
cp "$HOOK/ufa_server_hook.cpp" "$HOOK/ufa_enet_time.cpp" "$B/src/inexor/hooks/"
python3 "$HOOK/gen_ninja.py" "$B/src" "$B/obj"
cd "$B/obj"
ninja -j8
mkdir -p "$B/run/media"
[ -e "$B/run/media/essential/config" ] || rsync -a --delete "$GAME"/game/inexor-core-0.9.15@alpha-Windows64/media/essential "$B/run/media/"
[ -d "$B/run/media/additional" ] || git clone --depth 1 https://github.com/inexorgame-obsolete/media-additional.git "$B/run/media/additional"
cp inexor-core-client inexor-core-server "$B/run/"
cp inexor-core-client inexor-core-server "$WORK/bin/"
printf 'fullscreen 0\nscreenres 640 480\nvsync 0\n' > "$B/run/init.cfg"
sha256sum "$HOOK"/ufa_hook.cpp "$HOOK"/ufa_server_hook.cpp "$HOOK"/ufa_enet_time.cpp "$B/run/inexor-core-client" "$B/run/inexor-core-server"
