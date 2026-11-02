#!/bin/bash
# Build the hooked NATIVE sgame in WSL and assemble the runtime on ext4. Run as root
# in WSL Ubuntu. The engine (daemonded, daemon, nacl_loader) and the dpk data are the
# official 0.56.2 release, unzipped from the pristine download, which is only read.
# The source is a v0.56.2 clone at $TOP/src (submodules daemon, glm, recastnavigation,
# lua), a working copy on ext4. Revert: python3 apply_hook.py $TOP/src --revert.
set -e
HOOK="$(cd "$(dirname "$0")" && pwd)"
TOP=/root/ufa-N0035; RT=$TOP/rt; SRC=$TOP/src
ZIP=/mnt/d/fps-slr/games/N0035-unvanquished/dl/unvanquished_0.56.2.zip
python3 "$HOOK/apply_hook.py" $SRC
mkdir -p $TOP/build $TOP/home $TOP/vhome
cd $TOP/build
cmake -G Ninja $SRC -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DBUILD_CLIENT=0 -DBUILD_SERVER=0 -DBUILD_TTY_CLIENT=0 -DBUILD_CGAME=0 -DBUILD_SGAME=1 \
  -DBUILD_GAME_NATIVE_EXE=1 -DBUILD_GAME_NATIVE_DLL=0 -DBUILD_GAME_NACL=0 \
  -DUSE_BREAKPAD=0 -DUSE_WERROR=0
ninja -j6 sgame-native-exe
if [ ! -e $RT/bin/daemonded ]; then
  mkdir -p $TOP/unz $RT/bin $RT/pkg
  cd $TOP/unz
  unzip -q -o $ZIP
  D=$(ls -d unvanquished_*)
  mv $D/pkg/* $RT/pkg/
  unzip -q -o $D/linux-amd64.zip -d $RT/bin
fi
cp $TOP/build/sgame-native-exe $RT/bin/
ls -la $RT/bin
