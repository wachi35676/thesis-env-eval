#!/usr/bin/env bash
# Build (or refresh) the WORKING COPY for R64391 block_assault. Never touches the pristine download.
#   pristine game : /mnt/d/fps-slr/games/R64391-block-assault/src   (already carries the earlier stage's compat.patch)
#   engine        : /mnt/d/fps-slr/games/R64392-minetest-ctf/luanti (Luanti 5.18.0 RUN_IN_PLACE build, copied, not used in place)
#   working copy  : /mnt/d/fps-slr/adapters/work/R64391
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC=/mnt/d/fps-slr/games/R64391-block-assault/src
ENG=/mnt/d/fps-slr/games/R64392-minetest-ctf/luanti
W=${UFA_WORK:-/mnt/d/fps-slr/adapters/work/R64391}
mkdir -p "$W"
if [ ! -x "$W/luanti/bin/luantiserver" ]; then
  mkdir -p "$W/luanti"
  for d in bin builtin client fonts textures; do cp -r "$ENG/$d" "$W/luanti/"; done
  chmod +x "$W/luanti/bin/luanti" "$W/luanti/bin/luantiserver"
fi
if [ ! -f "$W/games/block_assault/game.conf" ]; then
  mkdir -p "$W/games"
  cp -r "$SRC" "$W/games/block_assault"
  rm -rf "$W/games/block_assault/.git"
fi
bash "$HERE/compat_fix.sh" "$W/games/block_assault"
# the hook is refreshed every time (it is the only thing this adapter adds)
mkdir -p "$W/template/worldmods"
rm -rf "$W/template/worldmods/ufa_hook"
cp -r "$HERE/ufa_hook" "$W/template/worldmods/ufa_hook"
printf 'gameid = block_assault\nbackend = sqlite3\nplayer_backend = sqlite3\nauth_backend = files\ncreative_mode = false\nenable_damage = true\n' > "$W/template/world.mt"
# local test account for the adapter's own client: name "agent", empty password (legacy auth.txt backend)
printf 'agent::interact,shout:0\n' > "$W/template/auth.txt"
echo "apply ok: $W"
