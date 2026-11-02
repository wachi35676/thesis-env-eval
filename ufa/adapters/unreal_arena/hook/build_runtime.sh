#!/bin/bash
# Build the Unreal Arena engine and the hooked native sgame in WSL, from tag v0.1-5 of
# the official repository, and assemble the runtime on ext4. Run as root in WSL Ubuntu.
# The source is a working copy at $TOP/src; the pristine download is only read. The
# data is the official release's dpk set. The release's own Linux binaries segfault on
# this system, see ADAPTER.md. Revert: python3 apply_hook.py $TOP/src --revert.
set -e
HOOK="$(cd "$(dirname "$0")" && pwd)"
TOP=/root/ufa-R00301; RT=$TOP/rt; SRC=$TOP/src
G=/mnt/d/fps-slr/games/R00301-unrealarena
python3 "$HOOK/apply_hook.py" $SRC
FLAGS=(-G Ninja $SRC -DCMAKE_BUILD_TYPE=RelWithDebInfo -DUSE_BREAKPAD=0 -DUSE_WERROR=0
       "-DCMAKE_CXX_FLAGS=-include cstdint -include limits" -DBUILD_GAME_NATIVE_DLL=0 -DBUILD_GAME_NACL=0)
mkdir -p $TOP/build $TOP/buildsv $TOP/buildcl $TOP/home $TOP/vhome $RT/bin $RT/pkg
cd $TOP/buildsv
cmake "${FLAGS[@]}" -DBUILD_CLIENT=0 -DBUILD_SERVER=1 -DBUILD_TTY_CLIENT=0 -DBUILD_CGAME=0 -DBUILD_SGAME=0 -DBUILD_GAME_NATIVE_EXE=0 >/dev/null
ninja -j6 server
cd $TOP/build
cmake "${FLAGS[@]}" -DBUILD_CLIENT=0 -DBUILD_SERVER=0 -DBUILD_TTY_CLIENT=0 -DBUILD_CGAME=0 -DBUILD_SGAME=1 -DBUILD_GAME_NATIVE_EXE=1 >/dev/null
ninja -j6 sgame-native-exe
# viewer for the screenshot only: engine client and native cgame, same tag
cd $TOP/buildcl
cc -O2 -fno-builtin -c "$HOOK/finite_shim.c" -o $TOP/finite_shim.o
cmake "${FLAGS[@]}" "-DCMAKE_EXE_LINKER_FLAGS=$TOP/finite_shim.o -lm" -DBUILD_CLIENT=1 -DBUILD_SERVER=0 -DBUILD_TTY_CLIENT=0 -DBUILD_CGAME=1 -DBUILD_SGAME=0 -DBUILD_GAME_NATIVE_EXE=1 >/dev/null
ninja -j6 client cgame-native-exe
cp $TOP/buildcl/daemon $RT/bin/daemon-client
cp $TOP/buildcl/cgame-native-exe $TOP/buildcl/libGLEW.so.1.12 $TOP/buildcl/libSDL2-2.0.so.0 $TOP/buildcl/libopenal.so.1 $RT/bin/
[ -e $RT/pkg/unrealarena_0.1-5.dpk ] || cp $G/game/linux/pkg/*.dpk $RT/pkg/
cp $TOP/buildsv/daemonded $TOP/build/sgame-native-exe $RT/bin/
ls -la $RT/bin
