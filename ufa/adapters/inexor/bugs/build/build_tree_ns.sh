#!/bin/bash
# Build a tree at the CORE build path /root/ufa_build/R01045 inside a PRIVATE mount namespace (unshare -m), so that embedded debug paths equal
# those of the CORE clean build. The real /root/ufa_build/R01045 is hidden by a bind mount of a private copy for the life of this process and
# is never written. usage: build_tree_ns.sh <name> <src dir holding inexor/>
set -e
N="$1"; T="$2"
P=/root/bugs-inexor/ns_$N          # private root, becomes /root/ufa_build/R01045 inside the namespace
mkdir -p "$P/obj" "$P/src" "$P/bin" "$P/spdlog"
rsync -a --delete "$T/" "$P/src/"
rsync -a /root/ufa_build/R01045/spdlog/ "$P/spdlog/"
rm -rf "$P/obj"; mkdir -p "$P/obj"
cat > "$P/inner.sh" <<'EOS'
set -e
mount --bind "$1" /root/ufa_build/R01045
python3 /mnt/d/wt/bugs-inexor/ufa/adapters/inexor/hook/gen_ninja.py /root/ufa_build/R01045/src /root/ufa_build/R01045/obj > /dev/null
cd /root/ufa_build/R01045/obj
ninja -j4 > ninja.log 2>&1 || { grep -E "error" ninja.log | head -30; exit 1; }
cp inexor-core-client inexor-core-server "$1/bin/"
cp ninja.log "$1/ninja.log"
EOS
unshare -m --propagation private bash "$P/inner.sh" "$P"
sha256sum "$P/bin/inexor-core-client" "$P/bin/inexor-core-server"
