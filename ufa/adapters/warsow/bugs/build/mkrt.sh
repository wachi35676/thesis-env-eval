#!/bin/bash
# usage: mkrt.sh <name>   builds /root/bugs-warsow/<name>/rt from the libgame built by mkbuild.sh (same packing as hook/build_runtime.sh)
set -e
W=/root/bugs-warsow/$1; RT0=/root/ufa-N0036/rt; REL=/root/ufa-N0036/warsow-2.1.2
SO=$W/build/source/game/libgame_x86_64.so
rm -rf $W/rt; mkdir -p $W/rt/basewsw
for f in $RT0/*; do b=$(basename $f); [ $b = basewsw ] || ln -sfn $f $W/rt/$b; done
for f in $RT0/basewsw/*; do b=$(basename $f); case $b in modules_21.pk3|ufa_env.cfg) ;; *) ln -sfn $f $W/rt/basewsw/$b;; esac; done
cp $RT0/basewsw/ufa_env.cfg $W/rt/basewsw/ufa_env.cfg
python3 - "$REL/basewsw/modules_21.pk3" "$W/rt/basewsw/modules_21.pk3" "$SO" <<'PY'
import sys, zipfile
src, dst, so = sys.argv[1:4]
zi = zipfile.ZipFile(src); zo = zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED)
for i in zi.infolist():
    data = zi.read(i.filename)
    if i.filename == "libgame_x86_64.so": data = open(so, "rb").read()
    zo.writestr(i, data)
zo.close()
PY
sha256sum $W/rt/basewsw/modules_21.pk3 $SO
