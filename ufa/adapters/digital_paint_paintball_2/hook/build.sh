#!/bin/bash
# Builds the working copy (32 bit, because the shipped game module is i386 only) and fills the
# runtime tree on ext4. Needs gcc-multilib and the i386 X11, GL, jpeg and png development packages.
W=/mnt/d/fps-slr/adapters/work/R61857
cd $W/engine && mkdir -p ../bin
make -j8 release ARCH=i386 CC="gcc -m32 -g -fcommon -fno-pie -w -std=gnu89 -DUFA_HOOK -mstackrealign" LOCALBASE=/usr X11BASE=/usr BINDIR=$W/bin \
  BUILD_ALSA_SND=NO BUILD_OSS_SND=NO BUILD_SDL_SND=NO _LIB= VERBOSE=NO 2>&1 | grep -vE "^(Compiling|\*\*|make\[|$)|^-|^ *$" | tail -${1:-25}
test -f ../bin/paintball2 || exit 1
R=/root/ufa-r61857
mkdir -p $R/home
cp -ru /mnt/d/fps-slr/games/R61857-paintball2/game/paintball2/. $R/
cp -f ../bin/paintball2 ../bin/ref_pbgl.so ../bin/dp_botlib.so $R/
chmod +x $R/paintball2
