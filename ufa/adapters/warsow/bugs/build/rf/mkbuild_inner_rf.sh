set -e
# REFILL COPY (warsow refill 2026-12-14) of bugs-work/mkbuild_inner.sh, byte identical below this line.
W=$1; CH=$2
mount --bind $W/build /root/ufa-N0036/build
cd /root/ufa-N0036/build/source
for f in $CH; do mkdir -p $(dirname $f); cp -f $W/src/$f $f; done
cd game
AS=asinc
CF="-O2 -g -fPIC -fno-strict-aliasing -ffast-math -funroll-loops -msse2 -fvisibility=hidden -w -DNDEBUG"
HDR=$(echo "$CH" | grep -E '\.(h|hpp)$' || true)
[ -z "$HDR" ] || { echo "header change, not supported by this script: $HDR"; exit 5; }
for f in $CH; do
  case $f in
    game/ai/*.cpp|game/*.cpp) b=${f#game/}; o=obj/$(echo "$b" | tr / _).o
      rm -f $o; g++ -std=gnu++11 -fpermissive $CF -I. -I$AS -c "$b" -o "$o" ;;
    gameshared/*.c) b=$(basename $f); rm -f obj/$b.o; gcc -std=gnu99 -D_GNU_SOURCE $CF -I. -I$AS -c "../gameshared/$b" -o "obj/$b.o" ;;
    *) echo "unsupported $f"; exit 6 ;;
  esac
  echo "compiled $f"
done
rm -f libgame_x86_64.so
g++ -shared -o libgame_x86_64.so obj/*.o -lm -ldl
