#!/bin/bash
# REFILL COPY (warsow refill 2026-12-14) of bugs-work/more8/mkrt8.sh: only the root (/root/bugs-warsow8rf) changed.
# usage: mkrt_rf.sh <build name> <lane dir name>   (WS8) -> /root/bugs-warsow8rf/<lane>/{rt,home,logs}
# Same packing as hook/build_runtime.sh and bugs-work/mkrt.sh: links to the release runtime, modules_21.pk3 rebuilt from the
# shipped pk3 with only libgame_x86_64.so replaced. One runtime per lane (the adapter rewrites rt/basewsw/ufa_env.cfg at boot).
set -e
B=/root/bugs-warsow8rf/$1; D=/root/bugs-warsow8rf/$2; RT0=/root/ufa-N0036/rt; REL=/root/ufa-N0036/warsow-2.1.2
SO=$B/build/source/game/libgame_x86_64.so
[ -e $D/rt ] && { echo "$D/rt exists"; exit 4; }
mkdir -p $D/rt/basewsw $D/home $D/logs
for f in $RT0/*; do b=$(basename $f); [ $b = basewsw ] || ln -sfn $f $D/rt/$b; done
for f in $RT0/basewsw/*; do b=$(basename $f); case $b in modules_21.pk3|ufa_env.cfg|tempmodules_*) ;; *) ln -sfn $f $D/rt/basewsw/$b;; esac; done
cp $RT0/basewsw/ufa_env.cfg $D/rt/basewsw/ufa_env.cfg
python3 - "$REL/basewsw/modules_21.pk3" "$D/rt/basewsw/modules_21.pk3" "$SO" <<'PY'
import sys, zipfile
src, dst, so = sys.argv[1:4]
zi = zipfile.ZipFile(src); zo = zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED)
for i in zi.infolist():
    data = zi.read(i.filename)
    if i.filename == "libgame_x86_64.so": data = open(so, "rb").read()
    zo.writestr(i, data)
zo.close()
PY
sha256sum $D/rt/basewsw/modules_21.pk3 $SO
