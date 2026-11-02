#!/bin/bash
# Build the hooked Black Shades into the working copy (run inside WSL Ubuntu).
# Pristine source is read only; everything is written under the work dir.
set -euo pipefail
HOOK="$(cd "$(dirname "$0")" && pwd)"
PRISTINE=${PRISTINE:-/mnt/d/fps-slr/games/R64227-black-shades/src}
WORK=${WORK:-/mnt/d/fps-slr/adapters/work/R64227}
ZIG=${ZIG:-/mnt/d/fps-slr/tools/zig/zig-linux-x86_64-0.11.0/zig}
python3 "$HOOK/apply_hook.py" "$PRISTINE" "$WORK/src"
cd "$WORK/src"
"$ZIG" build -Doptimize=ReleaseSafe --prefix "$WORK/inst" \
  --cache-dir /root/ufa-R64227-zigcache --global-cache-dir /root/ufa-R64227-zigglobal install
echo "built: $WORK/inst/bin/blackshades"
