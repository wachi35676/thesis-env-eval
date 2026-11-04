#!/bin/bash
# Build the adapter's game binaries into the WORKING COPY. Never touches the pristine download.
# Only compile-compatibility edits are made (include paths, file case, one identifier that
# collides with time(), BMP pack pragmas). No game logic line changes. Revert: revert.sh.
set -e
HOOK="$(cd "$(dirname "$0")" && pwd)"
WORK=/mnt/d/fps-slr/adapters/work/R62549
SRC=/mnt/d/fps-slr/games/R62549-monstersmash/src/src
B=$WORK/build
rm -rf "$B"; mkdir -p "$B"
cp -r "$SRC/src" "$SRC/include" "$SRC/vccp" "$B/"
cd "$B"
rm -f include/jpeglib.h; rm -rf include/GL include/fmod
python3 - <<'PY'
import re
def sub(p, pairs):
    s = open(p, 'rb').read()
    for a, b in pairs:
        s = s.replace(a, b)
    open(p, 'wb').write(s)
# Three headers spell Main.h with a Cyrillic capital M in code page 1251.
for f in ('include/Quake3Bsp.h', 'include/MD2Model.h', 'include/Frustum.h'):
    s = open(f, 'rb').read()
    open(f, 'wb').write(re.sub(rb'#include "[^"\n]{1,3}ain\.h"', b'#include "Main.h"', s))
sub('include/Main.h', [(b'<gl\\gl.h>', b'<GL/gl.h>'), (b'<gl\\glu.h>', b'<GL/glu.h>'),
                       (b'<gl\\glaux.h>', b'<GL/glaux.h>'), (b'"Quake3bsp.h"', b'"Quake3Bsp.h"')])
sub('include/Image.h', [(b'#include "jpeglib.h"', b'#include <windows.h>\n#include <jpeglib.h>')])
sub('src/Main.cpp', [(b'for(int k = 0; k < 19; k++)', b'int k;\n\t\tfor(k = 0; k < 19; k++)')])  # old MSVC for-scope
sub('src/Image.cpp', [(b'#include "../include/gl/glext.h"', b'')])
sub('src/Menu.cpp', [(b'#include <gl/gl.h>', b'#include <GL/gl.h>')])
for f in ('src/MD2Model.cpp', 'src/Texture.cpp'):
    sub(f, [(b'"../include/GL/glut.h"', b'"../include/Main.h"\n#include <GL/glu.h>'),
            (b'"../include/md2model.h"', b'"../include/MD2Model.h"'),
            (b'"../include/texture.h"', b'"../include/Texture.h"')])
sub('include/Sound.h', [(b'"../include/fmod/', b'"fmod/')])
s = open('src/Entity.cpp', 'rb').read()
open('src/Entity.cpp', 'wb').write(re.sub(rb'\btime\b', b'ent_time', s))
sub('include/BMP.h', [(b'#pragma pack(2)', b'#pragma pack(push,2)'),
                      (b'#pragma pack(4)', b'#pragma pack(pop)\n#pragma pack(push,4)'),
                      (b'} BITMAPINFOHEADER, *PBITMAPINFOHEADER;', b'} BITMAPINFOHEADER, *PBITMAPINFOHEADER;\n#pragma pack(pop)')])
PY
CXX="g++ -O2 -g -std=gnu++98 -fpermissive -w -DNDEBUG -fno-strict-aliasing -DGL_GLEXT_LEGACY -DGL_ARB_multitexture=1 -I$HOOK/shim -Iinclude -Isrc"
mkdir -p obj
pids=""
for f in src/*.cpp; do
  $CXX -c "$f" -o "obj/$(basename "$f" .cpp).o" & pids="$pids $!"
done
for p in $pids; do wait $p; done
# The game's clock (CalculateFrameRate's local static frameTime) sits beside g_FrameInterval in
# Camera.o's .bss. The hook reads it back at that offset (contract 1.1, game_time_s).
FT=$(nm obj/Camera.o | awk '/ b _ZZ18CalculateFrameRatevE9frameTime$/ {print $1}')
FI=$(nm obj/Camera.o | awk '/ B g_FrameInterval$/ {print $1}')
[ -n "$FT" ] && [ -n "$FI" ] || { echo "clock symbols not found in Camera.o"; exit 1; }
OFF=$(( 16#$FT - 16#$FI ))
$CXX -DUFA_FRAMETIME_OFF=$OFF -c "$HOOK/ufa_hook.cpp" -o obj/ufa_hook.o
$CXX -c "$HOOK/glstub.cpp" -o obj_glstub.o
$CXX -c "$HOOK/glosmesa.cpp" -o obj_glosmesa.o
g++ -Wl,--wrap=fopen -Wl,--wrap=_Z13CreateTextureRjPc obj/*.o obj_glstub.o -ljpeg -lm -o ms_headless
g++ -Wl,--wrap=fopen obj/*.o obj_glosmesa.o -ljpeg -lm -l:libGLU.so.1 -l:libOSMesa.so.8 -o ms_render
# LF ini: LoadIni compares against "[width]\n". Windowed, the shipped 800x600.
printf '[width]\n800\n\n[height]\n600\n\n[depth]\n32\n\n[fullscreen: 0 - no, 1 - yes]\n0\n\n[frequency]\n85\n' > "$WORK/data/MonsterSmash.ini"
sha256sum ms_headless ms_render
