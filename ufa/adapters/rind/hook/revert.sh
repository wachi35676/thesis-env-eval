#!/usr/bin/env bash
# Remove the UFA working copy of Rind (uid R15687). The pristine tree is never touched.
set -euo pipefail
rm -rf /root/ufa_build/R15687 /mnt/d/fps-slr/adapters/work/R15687/bin /mnt/d/fps-slr/adapters/work/R15687/home
echo "reverted R15687"
