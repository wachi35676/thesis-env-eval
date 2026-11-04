#!/bin/bash
# Rebuild hook/ufa.patch from the working copy, then prove it reproduces the working copy
# when applied to normalised pristine files. Touches only the hook folder and a temp dir.
set -e
P=/mnt/d/fps-slr/games/R26857-ex-astris/src
W=/mnt/d/fps-slr/adapters/work/R26857/src
H=/mnt/c/Users/wasif/Documents/GitHub/thesis-env-eval/ufa/adapters/ex_astris/hook
FILES="barcode/src/barcode/gamestate.cpp barcode/src/main.cpp hydra/include/hydra/ufa.hpp hydra/include/hydra/ufactl.hpp hydra/src/ufa.cpp
hydra_graphics/src/system/camerasystem.cpp hydra_physics/src/component/lifecomponent.cpp hydra_physics/src/pathing/behaviour.cpp
hydra_physics/src/system/bulletphysicssystem.cpp hydra_physics/src/system/perksystem.cpp hydra_physics/src/system/playersystem.cpp
hydra_network/src/network/tcpclient.cpp server/src/clienthandler.cpp
server/include/server/gameserver.hpp server/src/gameserver.cpp server/src/main.cpp server/src/tilegeneration.cpp"
T=$(mktemp -d)
mkdir -p $T/a $T/b $T/check
for f in $FILES; do
  mkdir -p $T/a/$(dirname $f) $T/b/$(dirname $f) $T/check/$(dirname $f)
  if [ -f $P/$f ]; then sed 's/\r$//' $P/$f > $T/a/$f; cp $T/a/$f $T/check/$f; fi
  cp $W/$f $T/b/$f
done
cd $T
: > new.patch
for f in $FILES; do
  if [ -f a/$f ]; then diff -u a/$f b/$f >> new.patch || true
  else diff -u /dev/null b/$f | sed "1s|^--- /dev/null|--- a/$f|" >> new.patch || true; fi
done
cd check; patch -p1 -N -s < ../new.patch
cd ..; bad=0
for f in $FILES; do cmp -s check/$f b/$f || { echo "DIFF $f"; bad=1; }; done
[ $bad = 0 ] || exit 1
cp new.patch $H/ufa.patch
grep -c '^+++ b/' $H/ufa.patch
wc -c $H/ufa.patch
rm -rf $T
echo patch_verified
