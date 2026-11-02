#!/bin/bash
# Build the hooked game in WSL. Never touches the pristine download.
#   apply.sh          fetch sources if absent, build into /root/ufa_R62073/run, archive to D:
#   apply.sh --revert remove the build, the mirror and the D: archive
set -e
W=/root/ufa_R62073
HOOK="$(cd "$(dirname "$0")" && pwd)"
PRISTINE="/mnt/d/fps-slr/games/R62073-2-slowa-do-ojca-dyr/bin"
ARCHIVE=/mnt/d/fps-slr/adapters/work/R62073/run
FNA_COMMIT=6f9735ad5b495b36581b1387824fa57f371937a2
if [ "$1" = "--revert" ]; then rm -rf "$W" "$ARCHIVE"; echo reverted; exit 0; fi
mkdir -p "$W"; cd "$W"
[ -d src/.svn ] || svn checkout -q -r 29 https://svn.code.sf.net/p/dwaslowadoojca/code/trunk src
if [ ! -d FNA/.git ]; then
  git clone -q https://github.com/FNA-XNA/FNA.git FNA
  git -C FNA checkout -q "$FNA_COMMIT"
  git -C FNA submodule update -q --init --recursive
fi
if [ ! -e b3d/libFNA3D.so.0 ]; then
  cmake -S FNA/lib/FNA3D -B b3d -DBUILD_SDL3=OFF -DCMAKE_BUILD_TYPE=Release >/dev/null
  cmake --build b3d -j4 >/dev/null 2>&1
fi
if [ ! -e bfa/libFAudio.so.0 ]; then
  cmake -S FNA/lib/FAudio -B bfa -DBUILD_SDL3=OFF -DCMAKE_BUILD_TYPE=Release >/dev/null
  cmake --build bfa -j4 >/dev/null 2>&1
fi
[ -e FNA/bin/Release/FNA.dll ] || make -C FNA release >/dev/null
rm -rf build run; mkdir -p build run
G=src/WindowsGame20110420/WindowsGame20110420
cp $G/*.cs build/; cp -r $G/Properties build/
python3 "$HOOK/patch_source.py" build
cp "$HOOK/UfaHook.cs" build/
cp -r "$PRISTINE/Content" "$PRISTINE/data" run/
cp "$PRISTINE"/Community.CsharpSqlite*.dll run/
cp FNA/bin/Release/FNA.dll FNA/bin/Release/FNA.dll.config run/
cp -a b3d/libFNA3D.so* bfa/libFAudio.so* run/
(cd build && mcs -nologo -warn:0 -optimize -define:WINDOWS -target:exe -out:../run/game.exe \
   -r:../run/FNA.dll -r:../run/Community.CsharpSqlite.dll -r:../run/Community.CsharpSqlite.SQLiteClient.dll \
   -r:System.Data -r:System.Drawing -r:System.Windows.Forms -r:System.Xml -r:System.Core -r:System.Xml.Linq \
   *.cs Properties/*.cs)
rm -rf "$ARCHIVE"; mkdir -p "$ARCHIVE"; cp -r run/. "$ARCHIVE"/
sha256sum run/game.exe
