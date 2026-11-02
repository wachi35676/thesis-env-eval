#!/bin/bash
# Fills the runtime tree on ext4 from the shipped data and the working build. Never writes to D:.
W=/mnt/d/fps-slr/adapters/work/R61857
R=/root/ufa-r61857
test -f $W/bin/paintball2 || { echo "no build in $W/bin: run apply_work.py and build.sh"; exit 1; }
mkdir -p $R/home
cp -ru /mnt/d/fps-slr/games/R61857-paintball2/game/paintball2/. $R/
cp -f $W/bin/paintball2 $W/bin/ref_pbgl.so $W/bin/dp_botlib.so $R/
chmod +x $R/paintball2
