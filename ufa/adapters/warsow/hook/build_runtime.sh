#!/bin/bash
# Rebuild the Warsow runtime for the adapter inside WSL Ubuntu. Reads the pristine release under
# /mnt/d/fps-slr/games and never writes it. Revert with: rm -rf /root/ufa-N0036
set -e
TOP=/root/ufa-N0036
HOOK=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$TOP"
cd "$TOP"
[ -d warsow-2.1.2 ] || tar xzf /mnt/d/fps-slr/games/N0036-warsow/dl/warsow-2.1.2.tar.gz
if [ ! -d qf21 ]; then
  git clone --branch warsow_2.1 --single-branch --shallow-since=2016-01-01 \
      https://github.com/Qfusion/qfusion.git qf21
fi
git -C qf21 -c advice.detachedHead=false checkout -q b9ea97f   # tag warsow_2_1_0, Mar 26 2016
rm -rf build && mkdir -p build && cp -r qf21/source build/source
python3 "$HOOK/apply.py" build/source "$HOOK"
cd build/source/game
AS=asinc
mkdir -p $AS
# The header's 2015 trait names were dropped by modern libstdc++; types only, no ABI change.
sed -e 's/std::has_trivial_default_constructor/std::is_trivially_default_constructible/g'     -e 's/std::has_trivial_copy_constructor/std::is_trivially_copy_constructible/g'     -e 's/std::has_trivial_copy_assign/std::is_trivially_copy_assignable/g'     ../mac/Frameworks/Angelscript.framework/Versions/2.29.2/Headers/angelscript.h > $AS/angelscript.h
CF="-O2 -g -fPIC -fno-strict-aliasing -ffast-math -funroll-loops -msse2 -fvisibility=hidden -w -DNDEBUG"
mkdir -p obj
n=0
for f in *.cpp ai/*.cpp; do
  o=obj/$(echo "$f" | tr / _).o
  g++ -std=gnu++11 -fpermissive $CF -I. -I$AS -c "$f" -o "$o" &
  n=$((n+1)); if [ $((n%8)) = 0 ]; then wait; fi
done
wait
for f in ../gameshared/*.c ../matchmaker/mm_rating.c; do
  gcc -std=gnu99 -D_GNU_SOURCE $CF -I. -I$AS -c "$f" -o "obj/$(basename "$f").o" &
done
wait
g++ -shared -o libgame_x86_64.so obj/*.o -lm -ldl
sha256sum libgame_x86_64.so
cd "$TOP"
# The runtime tree is a copy: only its modules pk3 changes.
rm -rf rt && cp -r warsow-2.1.2 rt
cp build/source/game/libgame_x86_64.so ./libgame_x86_64.so
python3 - <<'PY'
import zipfile, shutil
src, dst = "warsow-2.1.2/basewsw/modules_21.pk3", "rt/basewsw/modules_21.pk3"
zi = zipfile.ZipFile(src)
zo = zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED)
for i in zi.infolist():
    data = zi.read(i.filename)
    if i.filename == "libgame_x86_64.so":
        data = open("libgame_x86_64.so", "rb").read()
    zo.writestr(i, data)
zo.close()
PY
gcc -shared -fPIC -O2 -o ufa_preload.so "$HOOK/ufa_preload.c" -ldl
echo built
