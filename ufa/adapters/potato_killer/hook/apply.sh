#!/bin/bash
# Build the Python 3 working copy of Potato Killer (run inside WSL).
# Pristine: /mnt/d/fps-slr/games/R63742-potato-killer/src (Python 2.6 source, never written)
# Work    : /mnt/d/fps-slr/adapters/work/R63742/src   (2to3 converted + guarded patches + ufa_hook.py)
# Venv    : /root/pk_venv (pygame, PyOpenGL, numpy), per-project, not system wide
#           (python3 -m venv /root/pk_venv && /root/pk_venv/bin/pip install pygame PyOpenGL numpy)
# Needs   : apt package python3-lib2to3 (WSL apt)
set -e
PRIS=/mnt/d/fps-slr/games/R63742-potato-killer/src
W=/mnt/d/fps-slr/adapters/work/R63742
HOOKDIR="$(cd "$(dirname "$0")" && pwd)"
rm -rf "$W/src"; mkdir -p "$W/src"
cp -r "$PRIS/data" "$PRIS/engine" "$PRIS/pkgame" "$PRIS/PotatoKiller.py" "$W/src/"
find "$W/src" -name '*.pyc' -delete
python3 -W ignore -m lib2to3 -w -n "$W/src/engine" "$W/src/pkgame" >/dev/null 2>&1
python3 "$HOOKDIR/patch_py3.py" "$W/src"
cp "$HOOKDIR/ufa_hook.py" "$W/src/ufa_hook.py"
echo applied
