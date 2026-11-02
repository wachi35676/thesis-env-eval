#!/usr/bin/env bash
# Prepare a fresh run directory (world + configs) in Linux scratch space.
#   usage: prep_run.sh <run_dir> <udp_port> <hook_port> <display> <seed>
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
W=${UFA_WORK:-/mnt/d/fps-slr/adapters/work/R64391}
RUN=$1; UDP=$2; HOOK=$3; DISP=$4; SEED=$5
case "$RUN" in /tmp/ufa_R64391*) ;; *) echo "refusing run dir $RUN"; exit 1;; esac
if [ ! -f "$W/games/block_assault/game.conf" ] || [ ! -x "$W/luanti/bin/luantiserver" ]; then
  bash "$HERE/apply.sh" >/dev/null
else
  # refresh only the hook (cheap)
  rm -rf "$W/template/worldmods/ufa_hook"; mkdir -p "$W/template/worldmods"
  cp -r "$HERE/ufa_hook" "$W/template/worldmods/ufa_hook"
fi
# Linux-native cache of the working copy: loading ~30 MB of mods and media over
# /mnt/d (9p) made server start take > 2 minutes. The cache is a plain copy of the
# D: working copy, rebuilt whenever it is missing.
C=/tmp/ufa_R64391/cache
if [ ! -f "$C/.ok" ]; then
  rm -rf "$C"; mkdir -p "$C"
  cp -r "$W/luanti" "$C/luanti"; cp -r "$W/games" "$C/games"
  chmod +x "$C/luanti/bin/luanti" "$C/luanti/bin/luantiserver"
  touch "$C/.ok"
fi
bash "$HERE/compat_fix.sh" "$C/games/block_assault"
# keep the log of a run the server died in: the next line would delete the only evidence
if grep -q 'ERROR\[Main\]' "$RUN/server.log" 2>/dev/null; then
  cp "$RUN/server.log" "/tmp/ufa_R64391/crash-$(date +%s).server.log"
fi
rm -rf "$RUN"; mkdir -p "$RUN"
cp -r "$W/template" "$RUN/world"
cat > "$RUN/server.conf" <<CONF
secure.trusted_mods = ufa_hook
ufa_port = $HOOK
ufa_display = $DISP
ufa_agent = agent
ufa_client_fov = 72
bind_address = 127.0.0.1
port = $UDP
server_announce = false
enable_damage = true
creative_mode = false
default_privs = interact, shout
dedicated_server_step = 0.03333
fixed_map_seed = $SEED
LoadOnLoginMenu = false
ShowMenuToPlayerWhenEndedRounds = false
disallow_empty_password = false
max_users = 4
CONF
cat > "$RUN/client.conf" <<CONF
screen_w = 960
screen_h = 540
fullscreen = false
enable_sound = false
enable_shaders = false
fov = 72
fps_max = 30
fps_max_unfocused = 30
pause_on_lost_focus = false
viewing_range = 80
name = agent
show_debug = false
enable_minimap = false
CONF
echo "prep ok $RUN"
