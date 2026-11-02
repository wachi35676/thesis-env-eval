#!/bin/bash
# Build the hooked ET: Legacy server and spectator client in WSL and assemble the runtime.
# Run inside WSL Ubuntu as root after: python3 apply_hook.py <work>/src
# The pristine download under /mnt/d/fps-slr/games is only read. Revert: apply_hook.py <src> --revert
set -e
SRC=/mnt/d/fps-slr/adapters/work/R48712/src
TOP=/root/ufa-R48712; RT=$TOP/rt
G=/mnt/d/fps-slr/games/R48712-etlegacy
apt-get install -y libminizip-dev libsdl2-dev libgl1-mesa-dev libglew-dev libjpeg-turbo8-dev \
    libpng-dev libfreetype-dev libgl1-mesa-dri x11-utils imagemagick xdotool xvfb
COMMON="-DCROSS_COMPILE32=OFF -DCMAKE_BUILD_TYPE=Release -DBUNDLED_LIBS=OFF -DFEATURE_SSL=OFF
 -DFEATURE_AUTH=OFF -DFEATURE_CURL=OFF -DFEATURE_LUA=OFF -DFEATURE_AUTOUPDATE=OFF
 -DINSTALL_GEOIP=OFF -DINSTALL_WOLFADMIN=OFF -DCMAKE_C_FLAGS=-I/usr/include/minizip"
mkdir -p $TOP/build $TOP/buildc $RT/etmain $RT/legacy
# INSTALL_OMNIBOT=ON fetches omnibot-linux-latest.tar.gz from mirror.etlegacy.com (in downloads.csv)
cd $TOP/build  && cmake $SRC $COMMON -DBUILD_CLIENT=OFF -DBUILD_SERVER=ON -DFEATURE_OMNIBOT=ON -DINSTALL_OMNIBOT=ON
cmake --build . -j10 --target etlded qagame
cd $TOP/buildc && cmake $SRC $COMMON -DBUILD_CLIENT=ON -DBUILD_SERVER=OFF -DBUILD_MOD_PK3=OFF -DFEATURE_OMNIBOT=OFF \
    -DINSTALL_OMNIBOT=OFF -DFEATURE_OPENAL=OFF -DFEATURE_OGG_VORBIS=OFF -DFEATURE_THEORA=OFF \
    -DFEATURE_IRC_CLIENT=OFF -DFEATURE_DBMS=OFF -DFEATURE_TRACKER=OFF
cmake --build . -j10 --target etl renderer1 cgame ui
cp $TOP/build/etlded.x86_64 $TOP/buildc/etl.x86_64 $TOP/buildc/librenderer_*.so $RT/
cp $TOP/build/legacy/qagame.mp.x86_64.so $TOP/buildc/legacy/cgame.mp.x86_64.so $TOP/buildc/legacy/ui.mp.x86_64.so $RT/legacy/
cp -r $TOP/build/legacy/omni-bot $RT/legacy/
gcc -shared -fPIC -O2 -o $RT/det_shim.so "$(dirname "$(readlink -f "$0")")/det_shim.c"
cp $G/dl/pak?.pk3 $RT/etmain/
cp $G/game/etlegacy-v2.86.2-x64/legacy/legacy_v2.86.2.pk3 $RT/legacy/
