#!/bin/bash
# Build the UFA-hooked Sauerbraten client in the WORKING COPY. Never touches the pristine
# download (D:\fps-slr\games\N0306-S-sauerbraten\dl\sauerbraten_2020_12_29_linux.tar.bz2).
#   working copy: /mnt/d/fps-slr/adapters/work/N0306-S/sauerbraten
# The hook is inert unless UFA_PORT is set (see ufa_hook.cpp); the three observer lines
# added to fpsgame call NULL function pointers when it is not armed.
set -e
HOOK="$(cd "$(dirname "$0")" && pwd)"
TAR=/mnt/d/fps-slr/games/N0306-S-sauerbraten/dl/sauerbraten_2020_12_29_linux.tar.bz2
WORK=/mnt/d/fps-slr/adapters/work/N0306-S
mkdir -p "$WORK"
cd "$WORK"
for part in src bin_unix data packages; do
  [ -d "sauerbraten/$part" ] || tar xjf "$TAR" "sauerbraten/$part"
done
# build in a Linux-native directory (much faster than /mnt/d), then copy the binary back
BUILD=/root/ufa_build/N0306-S
mkdir -p "$BUILD"
rsync -a --delete "$WORK/sauerbraten/src/" "$BUILD/src/"
cd "$BUILD/src"
cp "$HOOK/ufa_hook.cpp" fpsgame/ufa_hook.cpp
# engine/main.cpp: one call before the shipped main loop
grep -q ufa_hook_main engine/main.cpp || sed -i 's|^    ignoremousemotion();$|    ignoremousemotion();\n    { extern void ufa_hook_main(); ufa_hook_main(); }   // UFA hook, no-op unless UFA_PORT is set|' engine/main.cpp
# fpsgame observers (record only)
grep -q ufa_cb_damaged fpsgame/fps.cpp || sed -i 's|^    void damaged(int damage, fpsent \*d, fpsent \*actor, bool local)$|    extern void (*ufa_cb_damaged)(int, fpsent *, fpsent *);   // UFA observer, NULL unless armed\n    extern void (*ufa_cb_killed)(fpsent *, fpsent *);\n&|' fpsgame/fps.cpp
python3 - <<'PY'
import re
p='fpsgame/fps.cpp'; s=open(p).read()
if 'if(ufa_cb_damaged)' not in s:
    s=s.replace("    void damaged(int damage, fpsent *d, fpsent *actor, bool local)\n    {\n",
                "    void damaged(int damage, fpsent *d, fpsent *actor, bool local)\n    {\n        if(ufa_cb_damaged) ufa_cb_damaged(damage, d, actor);   // UFA observer\n",1)
    s=s.replace("    void killed(fpsent *d, fpsent *actor)\n    {\n",
                "    void killed(fpsent *d, fpsent *actor)\n    {\n        if(ufa_cb_killed) ufa_cb_killed(d, actor);   // UFA observer\n",1)
    open(p,'w').write(s)
p='fpsgame/entities.cpp'; s=open(p).read()
if 'ufa_cb_pickup' not in s:
    s=s.replace("    void pickupeffects(int n, fpsent *d)\n    {\n        if(!ents.inrange(n)) return;\n",
                "    void pickupeffects(int n, fpsent *d)\n    {\n        if(!ents.inrange(n)) return;\n        { extern void (*ufa_cb_pickup)(int, fpsent *); if(ufa_cb_pickup) ufa_cb_pickup(n, d); }   // UFA observer\n",1)
    open(p,'w').write(s)
# cosmetic draws get their own stream when armed: ufa_fxrandom() is randomMT() when disarmed
fx = ('extern uint ufa_fxrandom();   // UFA hook\n#undef rnd\n#undef rndscale\n'
      '#define rnd(x) ((int)(ufa_fxrandom()&0x7FFFFFFF)%(x))\n'
      '#define rndscale(x) (float((ufa_fxrandom()&0x7FFFFFFF)*double(x)/double(0x7FFFFFFF)))\n')
for p in ('engine/renderparticles.cpp', 'engine/decal.cpp'):
    s=open(p, encoding='latin-1', newline='').read()
    if 'ufa_fxrandom' not in s:
        nl = chr(13) + chr(10) if chr(13) in s else chr(10)
        a = '#include "engine.h"' + nl
        assert s.count(a) == 1
        s=s.replace(a, a + fx.replace(chr(10), nl))
        open(p, 'w', encoding='latin-1', newline='').write(s)
p='Makefile'; s=open(p).read()
if 'fpsgame/ufa_hook.o' not in s:
    s=s.replace("\tfpsgame/fps.o \\\n","\tfpsgame/fps.o \\\n\tfpsgame/ufa_hook.o \\\n",1)
    assert 'fpsgame/ufa_hook.o' in s
    open(p,'w').write(s)
PY
grep -c 'UFA' engine/main.cpp fpsgame/fps.cpp fpsgame/entities.cpp
make -j8 client 2>&1 | grep -E 'error|undefined' || true
test -f sauer_client
cp sauer_client "$WORK/sauerbraten/bin_unix/linux_64_client_ufa"
sha256sum fpsgame/ufa_hook.cpp engine/main.cpp engine/renderparticles.cpp engine/decal.cpp fpsgame/fps.cpp fpsgame/entities.cpp "$WORK/sauerbraten/bin_unix/linux_64_client_ufa"
