#!/bin/bash
# Proves the hook is inert with UFA_PORT unset: the shipped real-time loop must run.
cd /mnt/d/fps-slr/adapters/work/N0041/ac
Xvfb :304 -screen 0 640x480x24 >/dev/null 2>&1 &
X=$!
sleep 2
unset UFA_PORT
DISPLAY=:304 LIBGL_ALWAYS_SOFTWARE=1 timeout 25 ./bin_unix/linux_64_client_ufa --home=home_ufa --init -t0 -w640 -h480 > /tmp/n0041_disarmed.log 2>&1
echo "client_rc=$? (124 = still running in the shipped loop when stopped)"
kill "$X"; wait "$X" 2>/dev/null
echo "listening_lines=$(grep -c 'ufa: listening' /tmp/n0041_disarmed.log)"
grep -E 'init: mainloop|read map|game mode is|audio is disabled' /tmp/n0041_disarmed.log | tail -5
rm -f /tmp/n0041_disarmed.log
