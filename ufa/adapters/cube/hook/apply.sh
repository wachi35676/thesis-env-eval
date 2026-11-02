#!/bin/bash
# Build the UFA-hooked Cube client in a WORKING COPY. Never touches the pristine download.
#   pristine: /mnt/d/fps-slr/games/R61859-cube/{build,game/cube}
#   working : /mnt/d/fps-slr/adapters/work/R61859/{build,cube}
# The hook is inert unless UFA_PORT is set (see ufa_hook.cpp).
set -e
HOOK="$(cd "$(dirname "$0")" && pwd)"
PRIS=/mnt/d/fps-slr/games/R61859-cube
WORK=/mnt/d/fps-slr/adapters/work/R61859
mkdir -p "$WORK"
if [ ! -d "$WORK/build" ]; then cp -r "$PRIS/build" "$WORK/build"; fi
if [ ! -d "$WORK/cube" ]; then cp -r "$PRIS/game/cube" "$WORK/cube"; fi
cd "$WORK/build/src"
cp "$HOOK/ufa_hook.cpp" ufa_hook.cpp
# main.cpp: one call before the shipped main loop (idempotent)
grep -q ufa_hook_main main.cpp || sed -i 's|^    log("mainloop");|    { extern void ufa_hook_main(); ufa_hook_main(); }   // UFA hook, no-op unless UFA_PORT is set\n    log("mainloop");|' main.cpp
# weapon.cpp hit(): record who damaged whom (instrument, no-op unless UFA_PORT is set)
grep -q ufa_on_hit weapon.cpp || sed -i '/^void hit(int target/{n;s|^{|{\n    { extern void ufa_on_hit(int, dynent *, dynent *); ufa_on_hit(damage, d, at); }   // UFA instrument|}' weapon.cpp
# clientextras.cpp renderclient(): stable animation phase instead of the heap address (shipped value when disarmed)
grep -q ufa_mphase clientextras.cpp || sed -i -e 's|^#include "cube.h"|#include "cube.h"\nextern int ufa_mphase(dynent *d);   // UFA, returns (int)d unless UFA_PORT is set|' -e 's|-((int)d\&0xFFF)|-(ufa_mphase(d)\&0xFFF)|' -e 's|n = (int)d%3;|n = ufa_mphase(d)%3;|' clientextras.cpp
grep -q ufa_hook.o Makefile || sed -i 's/^SERVER_LIBS=/CLIENT_OBJS += ufa_hook.o\n\nSERVER_LIBS=/' Makefile
if [ ! -f ../enet/libenet.a ]; then
  cd ../enet
  for f in host list memory packet peer protocol unix callbacks; do gcc -O1 -w -include string.h -DHAS_SOCKLEN_T -DHAS_FCNTL -DHAS_POLL -Iinclude -c $f.c -o $f.o; done
  ar rcs libenet.a *.o
  cd ../src
fi
make client > make.log 2>&1 || { grep -E 'error|undefined' make.log | head -30; echo BUILD FAILED; exit 1; }
cp cube_client "$WORK/cube/bin_unix/cube_client_ufa"
sha256sum ufa_hook.cpp main.cpp weapon.cpp clientextras.cpp "$WORK/cube/bin_unix/cube_client_ufa"
