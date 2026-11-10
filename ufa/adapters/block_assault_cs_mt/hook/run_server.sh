#!/usr/bin/env bash
# usage: run_server.sh <run_dir>
W=${UFA_CACHE:-/tmp/ufa_R64391/cache}   # UFA_CACHE (opt-in, bugs/ba_cache.sh) selects an armed-set copy cache. Linux-native copy of the D: working copy (see prep_run.sh)
RUN=$1
export MINETEST_GAME_PATH=$W/games LUANTI_GAME_PATH=$W/games
exec "$W/luanti/bin/luantiserver" --world "$RUN/world" --gameid block_assault \
  --config "$RUN/server.conf" --logfile "$RUN/server.log"
