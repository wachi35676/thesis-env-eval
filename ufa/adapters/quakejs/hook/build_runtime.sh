#!/bin/bash
# Build the hooked qagame.qvm in WSL and assemble the QuakeJS runtime. Run as root in WSL Ubuntu.
# The pristine QuakeJS build and the OpenArena 0.8.8 paks are only read.
# gamecode: a clone of OpenArena/gamecode 5478aad at D:\fps-slr\adapters\work\R63970\gamecode
set -e
HOOK=$(cd "$(dirname "$0")" && pwd)
SRC=/mnt/d/fps-slr/adapters/work/R63970/gamecode
QJS=/mnt/d/fps-slr/games/R63970-quakejs/src
PAKS=/mnt/d/fps-slr/games/N0026-openarena/game/openarena-0.8.8/baseoa
TOP=/root/ufa-R63970; RT=$TOP/rt
python3 "$HOOK/apply_hook.py" "$SRC"
mkdir -p $TOP/build $RT/home/baseoa/vm
rm -rf $TOP/gc; mkdir -p $TOP/gc; cp -r $SRC/code $SRC/ui $SRC/Makefile $SRC/Makefile.OpenArena $TOP/gc/
cd $TOP/gc
# the clone on D: has CRLF line ends, which the lcc grammar tools refuse
find . -type f \( -name '*.[chy]' -o -name '*.md' -o -name '*.asm' -o -name '*.q3asm' -o -name 'Makefile*' -o -name '*.lburg' \) -exec sed -i 's/\r$//' {} +
make -j4 BUILD_GAME_SO=0 BUILD_GAME_QVM=1 BUILD_MISSIONPACK=0 BUILD_CLIENT=0 BUILD_SERVER=0 \
     BUILD_BASEGAME=1 BASEGAME=baseoa BUILD_DIR=$TOP/build release
find $TOP/build -name 'qagame.qvm' -exec cp {} $RT/home/baseoa/vm/ \;
find $TOP/build -name 'cgame.qvm' -exec cp {} $RT/home/baseoa/vm/ \;
find $TOP/build -name 'ui.qvm' -exec cp {} $RT/home/baseoa/vm/ \;
python3 "$HOOK/patch_engine.py" $QJS/build/ioq3ded.js $RT/ioq3ded_ufa.js
python3 "$HOOK/patch_engine.py" --client $QJS/build/ioquake3.js $RT/ioquake3_ufa.js
cp "$HOOK/view_client.js" $RT/
# per project packages: ws for the engine's WebSocket transport, playwright-core to drive the
# Chromium already installed under /root/.cache/ms-playwright
cd $RT; [ -d node_modules/ws ] || npm install --no-audit --no-fund --silent ws@7 playwright-core
for p in $PAKS/*.pk3; do
  [ -e $RT/home/baseoa/$(basename $p) ] || cp $p $RT/home/baseoa/
done
[ -d $RT/viewpaks ] || python3 "$HOOK/strip_glsl.py" $RT/home/baseoa $RT/viewpaks
ls -la $RT $RT/home/baseoa $RT/home/baseoa/vm
