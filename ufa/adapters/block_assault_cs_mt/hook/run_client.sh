#!/usr/bin/env bash
# usage: run_client.sh <run_dir> <udp_port>   (DISPLAY must point at the game's own Xvfb)
W=${UFA_CACHE:-/tmp/ufa_R64391/cache}   # UFA_CACHE (opt-in, bugs/ba_cache.sh) selects an armed-set copy cache. Linux-native copy of the D: working copy (see prep_run.sh)
RUN=$1; UDP=$2
export MINETEST_GAME_PATH=$W/games LUANTI_GAME_PATH=$W/games
exec "$W/luanti/bin/luanti" --go --address 127.0.0.1 --port "$UDP" --name agent --password "" \
  --config "$RUN/client.conf" --logfile "$RUN/client.log"
