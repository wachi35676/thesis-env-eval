#!/bin/bash
# build_ns.sh <tree>: tree is a copy root holding inexor/ (Windows or WSL path); the build name is the parent folder name (hook_only, patched, sabotage).
set -e
T="$1"
case "$T" in [A-Za-z]:*) T=$(wslpath -u "$T");; esac
N=$(basename "$(dirname "$T")")
exec bash /mnt/d/wt/bugs-inexor/bugs-work/build_tree_ns.sh "$N" "$T"
