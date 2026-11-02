#!/usr/bin/env bash
# Build the UFA-hooked working copy of Enemy Lines 3 (uid N0000). Run inside WSL Ubuntu.
#   apply.sh          (re)create the working copy from the pristine tree, patch, build
#   apply.sh revert   delete the working copy (the pristine tree is never touched)
# Pristine: /mnt/d/fps-slr/games/N0000-enemylines3/src   (read only here)
# Working : /mnt/d/fps-slr/adapters/work/N0000/src
# Deps    : SDL_mixer and SDL_ttf dev files, extracted (dpkg -x, no system install) by the
#           viability stage into /root/add/el3/deps; copied to /mnt/d/fps-slr/adapters/work/N0000/deps.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PRISTINE=/mnt/d/fps-slr/games/N0000-enemylines3/src
WORK=/mnt/d/fps-slr/adapters/work/N0000
if [ "${1:-}" = "revert" ]; then rm -rf "$WORK/src"; echo "reverted $WORK/src"; exit 0; fi
mkdir -p "$WORK"
if [ ! -d "$WORK/deps" ]; then cp -r /root/add/el3/deps "$WORK/deps"; fi
rm -rf "$WORK/src"
cp -r "$PRISTINE" "$WORK/src"
cd "$WORK/src"
# The D: copy has CRLF line ends; normalise the sources (the patch is against LF).
find . -type f \( -name '*.cc' -o -name '*.h' -o -name 'Makefile*' -o -name 'SConstruct' \) -exec sed -i 's/\r$//' {} +
patch -p1 < "$HERE/el3_ufa.patch"
cp "$HERE/ufa_hook.cc" "$HERE/ufa_hook.h" .
P="$WORK/deps/usr"; L="$P/lib/x86_64-linux-gnu"
make -j8 CXXFLAGS="-O2 -w $(sdl-config --cflags) -I$P/include/SDL -I./ -Ielements/" \
  LDFLAGS="$(sdl-config --libs) -L$L -Wl,-rpath-link,$L -lGL -lGLU -lSDL_mixer -lSDL_ttf -lcurl"
sha256sum enemylines3 ufa_hook.cc ufa_hook.h main.cc game.cc game.h container.h elements/energy.h > "$WORK/build.sha256"
echo "built $WORK/src/enemylines3"
