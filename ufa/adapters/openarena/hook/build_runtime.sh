#!/bin/bash
# Build the hooked qagame in WSL and assemble the runtime. Run as root in WSL Ubuntu
# after: python3 apply_hook.py /mnt/d/fps-slr/adapters/work/N0026/src
# The prebuilt OpenArena 0.8.8 oa_ded.x86_64 and openarena.x86_64 and the paks are only
# read from the pristine download and copied, so loads do not go through /mnt/d.
# Revert the source: apply_hook.py <src> --revert
set -e
SRC=/mnt/d/fps-slr/adapters/work/N0026/src
TOP=/root/ufa-N0026; RT=$TOP/rt
G=/mnt/d/fps-slr/games/N0026-openarena/game/openarena-0.8.8
mkdir -p $TOP/build $RT/baseoa $TOP/home/baseoa $TOP/vhome/baseoa
rm -rf $TOP/gc; mkdir -p $TOP/gc; cp -r $SRC/code $SRC/ui $SRC/Makefile $SRC/Makefile.OpenArena $TOP/gc/
cd $TOP/gc
make -j8 BUILD_GAME_SO=1 BUILD_GAME_QVM=0 BUILD_MISSIONPACK=0 BUILD_CLIENT=0 BUILD_SERVER=0 \
     BUILD_BASEGAME=1 BASEGAME=baseoa BUILD_DIR=$TOP/build release
find $TOP/build -name 'qagamex86_64.so' -exec cp {} $RT/baseoa/ \;
# The screenshot client needs the cgame of the same source: the 0.8.8 cgame.qvm
# fails with "Bad animation number" against this server module.
find $TOP/build -name 'cgamex86_64.so' -exec cp {} $TOP/vhome/baseoa/ \;
if [ ! -e $RT/oa_ded.x86_64 ]; then
  cp $G/oa_ded.x86_64 $G/openarena.x86_64 $RT/
  chmod +x $RT/oa_ded.x86_64 $RT/openarena.x86_64
  cp $G/baseoa/*.pk3 $RT/baseoa/
fi
ls -la $RT $RT/baseoa | head -20
