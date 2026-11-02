#!/bin/bash
# Build the UFA-hooked AssaultCube client in a WORKING COPY. Never touches the pristine download.
#   pristine: the official release tarball under /mnt/d/fps-slr/games/N0041-assaultcube/dl/ (read only)
#   working : /mnt/d/fps-slr/adapters/work/N0041/ac
# The hook is inert unless UFA_PORT is set (see ufa_hook.cpp). Output binary:
#   $WORK/bin_unix/linux_64_client_ufa
set -e
HOOK="$(cd "$(dirname "$0")" && pwd)"
TARBALL=/mnt/d/fps-slr/games/N0041-assaultcube/dl/AssaultCube_v1.3.0.2_LockdownEdition_RC1.tar.bz2
WORK=/mnt/d/fps-slr/adapters/work/N0041/ac
if [ ! -d "$WORK" ]; then mkdir -p "$(dirname "$WORK")"; mkdir -p "$WORK"; tar -xjf "$TARBALL" -C "$WORK"; fi
cd "$WORK/source/src"
cp "$HOOK/ufa_hook.cpp" ufa_hook.cpp
# main.cpp: one call at the top of the shipped main loop body (idempotent). The shipped
# startup (first map load, welcome packet) runs in real time unchanged; once the hook's warm-up
# has elapsed it takes over the loop and never returns. No-op unless UFA_PORT is set.
sed -i '/ufa_hook_main(); }   \/\/ UFA hook, no-op unless UFA_PORT is set$/{/initlog/!d}' main.cpp
grep -q ufa_hook_main main.cpp || sed -i 's|^        static float fps = 10.0f;|&\n        { extern void ufa_hook_main(); ufa_hook_main(); }   // UFA hook, no-op unless UFA_PORT is set|' main.cpp
test "$(grep -c 'ufa_hook_main(); }' main.cpp)" = 1   # a failed patch must stop the build, not pass silently
grep -q ufa_hook.o Makefile || sed -i 's|^CLIENT_OBJS= \\|CLIENT_OBJS= ufa_hook.o \\|' Makefile
# enet: build the static library directly (the shipped autotools configure step is slow on DrvFs)
if [ ! -f ../enet/.libs/libenet.a ]; then
  cd ../enet
  mkdir -p .libs
  for f in callbacks compress host list packet peer protocol unix; do
    gcc -O2 -w -Iinclude -DHAS_SOCKLEN_T=1 -DHAS_FCNTL=1 -DHAS_POLL=1 -DHAS_GETHOSTBYNAME_R=1 -DHAS_GETHOSTBYADDR_R=1 \
        -DHAS_INET_PTON=1 -DHAS_INET_NTOP=1 -DHAS_MSGHDR_FLAGS=1 -c $f.c -o .libs/$f.o
  done
  ar rcs .libs/libenet.a .libs/*.o
  printf 'all:\n\t@true\n' > Makefile      # satisfies the Makefile's libenet target (work copy only)
  cd ../src
fi
make -j"$(nproc)" client 2>&1 | grep -E 'error|undefined|warning: .*ufa' || true
test -x ac_client
cp ac_client "$WORK/bin_unix/linux_64_client_ufa"
sha256sum ufa_hook.cpp main.cpp "$WORK/bin_unix/linux_64_client_ufa"
# Silence the game through its own `audio` variable, read by --init before initsound(). With sound on,
# audiomanager.cpp draws rnd(500) for a footstep only if the OpenAL source has stopped playing, which
# depends on wall time and shifts the shared random stream that bot AI and weapon spread also use.
mkdir -p "$WORK/home_ufa/config"
# autodownload 0 keeps the package server ping thread (autodownload.cpp) from starting, so a run makes no network call.
printf '// written by hook/apply.sh\naudio 0\nautodownload 0\n' > "$WORK/home_ufa/config/init.cfg"
