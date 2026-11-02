#!/usr/bin/env bash
# Build the UFA-hooked working copy of Rind (uid R15687). Run inside WSL Ubuntu.
#   apply.sh          (re)create the working copy from the pristine tree, patch, build
#   apply.sh rebuild  reinstall the hook files and rebuild, keeping the build tree
# Pristine: /mnt/d/fps-slr/games/R15687-rind/src    (read only here)
# Working : /mnt/d/fps-slr/adapters/work/R15687/src
# Build   : /root/ufa_build/R15687 (ext4, compiling 184 MB of embedded assets over the
#           Windows mount is slow); the binary is copied to the working folder.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PRISTINE=/mnt/d/fps-slr/games/R15687-rind/src
WORK=/mnt/d/fps-slr/adapters/work/R15687
SRC=/root/ufa_build/R15687/src
BUILD=/root/ufa_build/R15687/build
TAR=/mnt/d/fps-slr/tools/dxc/linux_dxc_2026_09_28.x86_x64.tar.gz

install_hook() {
  cp "$HERE/UfaClock.h" "$SRC/include/engine/UfaClock.h"
  cp "$HERE/UfaHook.h" "$SRC/src/rind/include/rind/UfaHook.h"
  cp "$HERE/UfaHook.cpp" "$SRC/src/rind/UfaHook.cpp"
}

mkdir -p "$WORK/bin" "$WORK/home" /root/ufa_build/R15687
if [ "${1:-}" != "rebuild" ]; then
  rm -rf "$SRC"
  mkdir -p "$SRC"
  (cd "$PRISTINE" && tar --exclude=.git -cf - .) | tar -xf - -C "$SRC"
  find "$SRC/src" "$SRC/include/engine" "$SRC/cmake" -type f \
    \( -name '*.cpp' -o -name '*.h' -o -name '*.hpp' -o -name '*.cmake' -o -name '*.txt' \) -exec sed -i 's/\r$//' {} +
  python3 "$HERE/patch_sources.py" "$SRC"
fi
install_hook
# The D: clone has empty submodule folders: fetch the official repositories at the commits
# pinned by the game's own tree. Kept outside the source copy so a re-apply does not refetch.
EXT=/root/ufa_build/R15687/external
mkdir -p "$EXT"
while read -r name url commit; do
  if [ ! -e "$EXT/$name/.ufa_done" ]; then
    rm -rf "$EXT/$name"
    git clone --quiet "$url" "$EXT/$name"
    git -C "$EXT/$name" checkout --quiet "$commit"
    touch "$EXT/$name/.ufa_done"
  fi
  rm -rf "$SRC/include/external/$name"
  cp -r "$EXT/$name" "$SRC/include/external/$name"
done <<'PINS'
fastgltf https://github.com/spnda/fastgltf d3d6ee651f878347e29352000a1f0fa1324236b4
freetype https://github.com/freetype/freetype fe0a9649fca1a2080485f5de20f9a8774921b92b
glfw https://github.com/glfw/glfw.git 162896e5b9a40dc382c5c438cd12c90a5ff86ddd
glm https://github.com/g-truc/glm.git a583c59e1616a628b18195869767ea4d6faca5f4
miniaudio https://github.com/mackron/miniaudio f40cf03f80cdb7e741d43e53b7e706e8c1394bcf
smaa https://github.com/iryoku/smaa 71c806a838bdd7d517df19192a20f0c61b3ca29d
stb https://github.com/nothings/stb.git f1c79c02822848a9bed4315b12c8c8f3761e1296
PINS
if [ ! -x /root/ufa_build/R15687/dxc/bin/dxc ]; then
  mkdir -p /root/ufa_build/R15687/dxc
  tar -xzf "$TAR" -C /root/ufa_build/R15687/dxc
fi
cd "$SRC"
for pass in 1 2; do   # the second configure picks up the compiled shaders in the registry
  cmake -S . -B "$BUILD" -G Ninja -DCMAKE_BUILD_TYPE=Release -DRIND_USE_ZIG=OFF \
    -DDXC_EXECUTABLE=/root/ufa_build/R15687/dxc/bin/dxc -DBUNDLE_LINUX_RUNTIMES=OFF > "$BUILD.cmake$pass.log" 2>&1
  ninja -C "$BUILD" -j 6 > "$BUILD.ninja$pass.log" 2>&1 || { tail -30 "$BUILD.ninja$pass.log"; exit 1; }
done
BIN=$(find "$SRC/bin" "$BUILD" -type f -name Rind -perm -u+x | head -1)
cp "$BIN" "$WORK/bin/Rind"
# Keep the patched text sources on D: too, so the working copy there is the record.
mkdir -p "$WORK/src"
(cd "$SRC" && tar --exclude=src/assets --exclude=src/rind/assets --exclude=src/engine/assets --exclude=include/external -cf - src include CMakeLists.txt) | tar -xf - -C "$WORK/src"
sha256sum "$WORK/bin/Rind" "$HERE"/UfaHook.cpp "$HERE"/UfaHook.h "$HERE"/UfaClock.h "$HERE"/patch_sources.py > "$WORK/build.sha256"
echo "built $WORK/bin/Rind"
