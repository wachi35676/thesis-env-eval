#!/usr/bin/env bash
# REFILL COPY (2026-12-14) of build_qc_bugs.sh: own stage, output and game root (refill1214); nothing else changed.
# Build qwprogs.dat from a QuakeC tree for the bug phase of nazi_zombies_portable (own stage and output folders only).
# usage: build_qc_bugs.sh <tree (wsl path)> <tag>
# Same compiler and flags as runtime/nzp/build_qc_armed.sh pristine mode (-O3 -DFTE -Wall, fteqcc r6202), no macro.
# FTEQCC stamps the compile date in the progs header banner (Compiled [yyyy/mm/dd]). After the build the banner date is
# rewritten to 2026/09/19 (the day the pinned progs were built, a same length edit) so builds of different days compare,
# and the raw hash is also printed (raw_sha256) for the record.
set -u
SRC=$1; TAG=$2
B=/root/nzp-build
QCC=$B/fteqw-6202/engine/release/fteqcc64
ST=$B/refill1214-stage-$TAG
OUT=/root/ufa-N0305/bugs/refill1214/out/$TAG
GAME=/root/ufa-N0305/bugs/refill1214/game
rm -rf $ST $OUT && mkdir -p $ST $OUT $GAME
cp -a /mnt/d/fps-slr/bugs-2026-12/nazi_zombies_portable/trees/hook/. $ST/   # the full hook only tree, then the touched files of the copy over it
cp -a $SRC/. $ST/
cd $ST
$B/qcvenv/bin/python bin/qc_hash_generator.py -i tools/asset_conversion_table.csv -o source/server/hash_table.qc > $OUT/hash.log 2>&1 || { echo "hash generator failed"; exit 3; }
mkdir -p build/fte build/standard
cd progs
$QCC -O3 -DFTE -Wall -srcfile ssqc.src > $OUT/qcc.log 2>&1
RC=$?
echo "tag=$TAG qcc_rc=$RC"
grep -iE "error" $OUT/qcc.log | head -20
[ $RC -eq 0 ] || exit 4
cp -f ../build/fte/qwprogs.dat $OUT/qwprogs.raw.dat
echo "raw_sha256 $(sha256sum $OUT/qwprogs.raw.dat | cut -d' ' -f1)"
cp -f $OUT/qwprogs.raw.dat $OUT/qwprogs.dat
$B/qcvenv/bin/python $(dirname $0)/../normalize_banner.py $OUT/qwprogs.dat
echo "sha256 $(sha256sum $OUT/qwprogs.dat | cut -d' ' -f1)"
echo "ndiff_raw_vs_norm $(cmp -l $OUT/qwprogs.raw.dat $OUT/qwprogs.dat | wc -l)"
mkdir -p $GAME/nzp_$TAG
cp -f $OUT/qwprogs.dat $GAME/nzp_$TAG/qwprogs.dat
[ -e $GAME/nzp ] || ln -s /mnt/d/fps-slr/adapters/work/N0305/game/nzp $GAME/nzp
[ -e $GAME/nzp.fmf ] || cp /root/ufa-N0305/bugs/rollout1108/game/nzp.fmf $GAME/nzp.fmf
cat > $GAME/nzp_$TAG.fmf <<EOT
FTEMANIFEST 1
GAME nzp_$TAG
NAME "Nazi Zombies: Portable (bug phase 2026-12 build $TAG)"
BASEGAME nzp
GAMEDIR nzp_$TAG
MAINCONFIG config.cfg
EOT
