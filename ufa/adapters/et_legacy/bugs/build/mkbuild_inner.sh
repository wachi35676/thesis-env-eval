set -e
W=$1; CLEANSRC=$2; CH=$3
mount --bind $W/src $CLEANSRC
mount --bind $W/build /root/ufa-R48712/build
cd /root/ufa-R48712/build
for f in $CH; do
  case $f in
    src/*.c|src/*/*.c|src/*/*/*.c|src/*.cpp|src/*/*.cpp)
      o=CMakeFiles/qagame.dir/$f.o
      if [ ! -f $o ]; then echo "skip (not in qagame): $f"; continue; fi
      d=$(strings -a $o | grep -oE '(Nov|Dec) +[0-9]+ 2026' | head -1 || true)
      case $f in src/game/g_main.c|src/game/g_cvars.c) d='Nov  3 2026';; esac
      [ -n "$d" ] || d='Nov  1 2026'
      touch $CLEANSRC/$f
      echo "rebuild $f date=[$d]"
      rm -f $o
      make -f CMakeFiles/qagame.dir/build.make $o "C_FLAGS=-I/usr/include/minizip -Werror=implicit-function-declaration -Wdeclaration-after-statement -Wunused-but-set-variable -fdiagnostics-color=always -ggdb -fvisibility=hidden -O3 -DNDEBUG -ffast-math -std=gnu90 -fPIC -Wno-builtin-macro-redefined '-D__DATE__=\"$d\"'" 2>&1 | tail -2
    ;;
  esac
done
rm -f legacy/qagame.mp.x86_64.so
make qagame 2>&1 | tail -2
