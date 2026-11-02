#!/bin/bash
# Rebuild the Alien Arena runtime for the adapter, inside WSL Ubuntu. The pristine tree under
# /mnt/d/fps-slr/games is only read. Revert with: rm -rf /root/ufa-R16166
set -e
TOP=/root/ufa-R16166
SRC=/mnt/d/fps-slr/games/R16166-alienarena/src
HOOK=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$TOP/build" "$TOP/rt"
rsync -a --exclude .git --exclude data1 --exclude arena --exclude '*.exe' --exclude '*.dll' \
      --exclude vs2010 --exclude Tools --exclude lib_zipfiles "$SRC/" "$TOP/build/"
rsync -a --exclude '*.exe' --exclude '*.dll' "$SRC/data1" "$SRC/arena" "$TOP/rt/"
cd "$TOP/build"
# The Windows clone has CRLF line ends, which break configure and the apply sites.
find . -type f \( -name '*.in' -o -name '*.am' -o -name '*.ac' -o -name '*.m4' -o -name '*.c' \
     -o -name '*.h' -o -name '*.cpp' -o -name configure -o -name 'config.*' -o -name compile \
     -o -name depcomp -o -name missing -o -name install-sh -o -name '*.sh' -o -name 'ltmain*' \) \
     -print0 | xargs -0 sed -i 's/\r$//'
chmod +x configure config/*
./configure --disable-silent-rules CFLAGS="-O2 -g -fcommon -fno-strict-aliasing -Wno-error"
python3 "$HOOK/apply.py" "$TOP/build" "$HOOK"
# 'make' at the top stops in the excluded data1 folder, so build the two binaries directly.
cd source && make -j8 alienarena-ded alienarena
sha256sum alienarena-ded alienarena
