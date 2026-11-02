#!/bin/bash
# Builds the hooked working copy of The Communist Dogifesto inside WSL.
#   bash apply.sh          copy pristine -> work/src, normalise CRLF, patch, build
#   bash apply.sh revert   delete the working copy
# The pristine tree under D:\fps-slr\games is only read. The hook is inert unless
# UFA_HOOK_PORT is set.
set -e
PRISTINE=/mnt/d/fps-slr/games/R60082-communist-dogifesto/src
WORK=/mnt/d/fps-slr/adapters/work/R60082
HOOK="$(cd "$(dirname "$0")" && pwd)"
if [ "$1" = "revert" ]; then rm -rf "$WORK/src" "$WORK/orig" "$WORK/new"; echo reverted; exit 0; fi
rm -rf "$WORK/src"; mkdir -p "$WORK/src" "$WORK/deps"
(cd "$PRISTINE" && tar --exclude=.git -cf - .) | tar -xf - -C "$WORK/src"
cd "$WORK/src"
find . -type f \( -name '*.c' -o -name '*.h' -o -name 'Makefile' -o -name '*.gperf' -o -name '*.glsl' -o -name '*.txt' \) -print0 | xargs -0 sed -i 's/\r$//'
patch -p1 -s < "$HOOK/dog_ufa.patch"
cp "$HOOK/ufa_hook.c" "$HOOK/ufa_hook.h" src/BORK_of_DOOM/
# gperf, not installed system wide: the Makefile backgrounds this step and races the link
if ! command -v gperf >/dev/null && [ ! -x "$WORK/deps/usr/bin/gperf" ]; then
  (cd "$WORK/deps" && apt-get download gperf && dpkg -x gperf_*.deb .)
fi
GPERF=$(command -v gperf || echo "$WORK/deps/usr/bin/gperf")
"$GPERF" src/procgl/sdf_keywords.gperf -H pg_sdf_keyword_hash -N pg_sdf_keyword_read -t --omit-struct-type > src/procgl/sdf_keywords.gperf.c
# the generated shader headers define the same arrays in several units: gcc >= 10 refuses
# that by default, and the copies are identical, so the linker may keep the first
rm -f src/procgl/shaders/*.glsl.h
make dump_shaders >/dev/null
make procgame -j6 LIBS="$(pkg-config --libs-only-l glew) -lSDL2 -lGL -lm"   CFLAGS="-Wall -g -O3 -std=c11 -rdynamic -DPROCGL_STATIC_SHADERS -D_POSIX_C_SOURCE=200809L -DGLEW_STATIC -Wl,--allow-multiple-definition" 2>&1 | grep -E 'error|Error' | tail -5 || true
ls -la procgame
sha256sum procgame > "$WORK/build.sha256"
