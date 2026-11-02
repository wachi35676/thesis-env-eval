#!/bin/bash
# Build the hooked qagame in WSL and assemble the runtime. Run as root in WSL Ubuntu.
#   python3 apply_hook.py /mnt/d/fps-slr/adapters/work/R61940/src     (first)
#   build_runtime.sh            build the module and assemble /root/ufa-R61940/rt
#   build_runtime.sh --clean    remove the whole /root/ufa-R61940 mirror
# Source checkout: release commit 8da7d0e (2024-12-01), the date of the 1.7.0 binaries.
# The prebuilt engine binaries, the renderer and the paks are only read from the
# pristine download and copied, so loads do not go through /mnt/d.
# Revert the source: apply_hook.py <src> --revert
set -e
TOP=/root/ufa-R61940; RT=$TOP/rt
if [ "$1" = "--clean" ]; then rm -rf "$TOP"; exit 0; fi
SRC=/mnt/d/fps-slr/adapters/work/R61940/src
G=/mnt/d/fps-slr/games/R61940-worldofpadman/game
mkdir -p $TOP/gc $RT/wop $TOP/home/wop $TOP/vhome/wop
rm -rf $TOP/gc/code; cp -r $SRC/code $SRC/cmake $SRC/CMakeLists.txt $TOP/gc/
GD=$TOP/gc/code/game
# Same sources as code/game/CMakeLists.txt, native module only. A direct compile avoids
# configuring the whole engine (SDL, curl, renderers), none of which this module needs.
SRCS=$(sed -n '/^set(SRCS/,/^)/p' $GD/CMakeLists.txt | grep '\.c' | tr -d '\t')
cd $GD
mkdir -p $TOP/obj
gcc -shared -fPIC -O2 -fno-strict-aliasing -g -DNDEBUG -DQAGAME -DPRODUCT_VERSION='"1.7.0"' \
    -w -o $TOP/obj/qagame_x86_64.so $SRCS g_syscalls.c thesis_ctl.c -lm -Wl,--no-undefined
if [ ! -e $RT/wopded.x86_64 ]; then
  cp $G/wopded.x86_64 $G/wop.x86_64 $G/renderer_opengl1_x86_64.so $RT/
  chmod +x $RT/wopded.x86_64 $RT/wop.x86_64
  cp $G/wop/*.pk3 $G/wop/*.cfg $G/wop/cgame_x86_64.so $G/wop/ui_x86_64.so $RT/wop/
fi
cp $TOP/obj/qagame_x86_64.so $RT/wop/qagame_x86_64.so
ls -la $RT/wop/qagame_x86_64.so
