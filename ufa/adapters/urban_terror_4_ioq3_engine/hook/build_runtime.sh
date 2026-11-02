#!/bin/bash
# Build the hooked dedicated server in WSL and assemble the runtime on ext4 (paks load
# slowly from /mnt/d). Run as root in WSL Ubuntu. Revert the source with
# apply_hook.py <src> --revert. Remove the mirror with: rm -rf /root/ufa-R52793
set -e
HOOK=$(cd "$(dirname "$0")" && pwd)
W=/mnt/d/fps-slr/adapters/work/R52793/src
PRISTINE=/mnt/d/fps-slr/games/R52793-urbanterror
G=$PRISTINE/game/UrbanTerror43
TOP=/root/ufa-R52793; RT=$TOP/rt
[ -d "$W" ] || cp -r $PRISTINE/src "$W"
python3 "$HOOK/apply_hook.py" "$W"
mkdir -p $TOP/e $RT/q3ut4 $TOP/home/q3ut4 $TOP/vhome/q3ut4
cp -ru $W/code $W/Makefile $TOP/e/
cd $TOP/e
make -j8 BUILD_CLIENT=0 BUILD_SERVER=1 USE_SDL=0 USE_CURL=0 USE_OPENAL=0 USE_LOCAL_HEADERS=1 \
     BUILD_GAME_SO=0 BUILD_GAME_QVM=0 release 2>&1 | grep -E "error|Error|^LD|^CC.*thesis" || true
cp build/release-linux-x86_64/Quake3-UrT-Ded.x86_64 $RT/
cp -u $G/q3ut4/*.pk3 $RT/q3ut4/
cp -u $G/Quake3-UrT.x86_64 $RT/; chmod +x $RT/Quake3-UrT.x86_64 $RT/Quake3-UrT-Ded.x86_64
ls -la $RT | head -8
