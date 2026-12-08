#!/bin/bash
# Manual launch probe (no episode, no seed): start the game of one b1208 build under Xvfb :428 for N seconds, report whether the
# hook listens on port 45590, then stop exactly the processes started here. Usage: wine_probe.sh <game_dir> <seconds>
G="$1"; N="${2:-90}"
Xvfb :428 -screen 0 640x360x24 -nolisten tcp >/dev/null 2>&1 & XP=$!
sleep 1
cd "$G" || exit 3
DISPLAY=:428 WINEPREFIX=/root/ufa-R00105/bugs1203/wp WINEARCH=win64 WINEDEBUG=err+all WINEDLLOVERRIDES="mscoree,mshtml=" LIBGL_ALWAYS_SOFTWARE=1 UFA_PORT=45590 \
  setsid wine dq_ufa.exe > /tmp/dq8_probe.log 2>&1 & WP=$!
t=0; while [ $t -lt $N ]; do if ss -ltn | grep -q ':45590 '; then echo "LISTEN after ${t}s"; break; fi; sleep 2; t=$((t+2)); done
[ $t -ge $N ] && echo "NO LISTEN after ${N}s"
WINEPREFIX=/root/ufa-R00105/bugs1203/wp wineserver -k 2>/dev/null; kill $WP $XP 2>/dev/null; sleep 1
rm -f /tmp/.X428-lock /tmp/.X11-unix/X428
tail -15 /tmp/dq8_probe.log
