#!/usr/bin/env bash
# Build the UFA-hooked working copy of Quest For Nothing (uid R29142). Run inside WSL Ubuntu.
#   apply.sh          (re)create the working copy from the pristine tree, patch, build
#   apply.sh revert   delete the working copy (the pristine tree is never touched)
# Pristine: /mnt/d/fps-slr/games/R29142-quest-for-nothing/{src,SDL/build}   (read only here)
# Working : /mnt/d/fps-slr/adapters/work/R29142/{src,lib}
# Needs apt clang-19 (the game uses #embed, so clang 18 fails).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PRISTINE=/mnt/d/fps-slr/games/R29142-quest-for-nothing
WORK=/mnt/d/fps-slr/adapters/work/R29142
if [ "${1:-}" = "revert" ]; then rm -rf "$WORK"; echo "reverted $WORK"; exit 0; fi
mkdir -p "$WORK/lib"
rm -rf "$WORK/src"
mkdir -p "$WORK/src"
cp -r "$PRISTINE/src/src" "$WORK/src/src"
cp "$PRISTINE/src/LICENSE.txt" "$WORK/src/"
cp -L "$PRISTINE/SDL/build/libSDL3.so.0.2.24" "$WORK/lib/libSDL3.so"
cd "$WORK/src"
# The D: copy has CRLF line ends; normalise them (the edits below match whole lines)
find src -type f \( -name '*.c' -o -name '*.h' \) -exec sed -i 's/\r$//' {} +
cp "$HERE/ufa_hook.h" src/qfn/ufa_hook.h
# main.c: the hook include before os_main, one call after the app is loaded
sed -i 's|^static void os_main(void) {$|#include "qfn/ufa_hook.h"\n\nstatic void os_main(void) {|' src/qfn/main.c
sed -i 's|^    Engine \*eng = app->eng;$|    Engine *eng = app->eng;\n    ufa_maybe_run(app); // UFA hook, returns at once unless UFA_HOOK_PORT is set|' src/qfn/main.c
[ "$(grep -c ufa_ src/qfn/main.c)" = 2 ] || { echo "PATCH FAILED"; exit 1; }
# monster.h: a distance test in front of wall_collide, see UFA_SKIP_R2 in ufa_hook.h.
# The bound is infinite unless the hook is armed, so the shipped path is unchanged.
sed -i 's|^typedef struct Monster Monster;$|typedef struct Monster Monster;\nstatic f32 UFA_SKIP_R2 = 1e30f;|' src/qfn/monster.h
sed -i 's|^        mon->pos += wall_collide(obj->mtx, r, old + offset, mon->pos + offset);$|        if (v3_distance_sq(old + offset, obj->mtx.w) > UFA_SKIP_R2) continue;\n&|' src/qfn/monster.h
[ "$(grep -c UFA_SKIP_R2 src/qfn/monster.h)" = 2 ] || { echo "PATCH FAILED"; exit 1; }
mkdir -p out
clang-19 --std=c23 -O2 -w -Isrc --embed-dir=src -o out/qfn src/qfn/main.c
sha256sum out/qfn src/qfn/main.c src/qfn/monster.h src/qfn/ufa_hook.h > "$WORK/build.sha256"
echo "built $WORK/src/out/qfn"
