#!/usr/bin/env bash
# Engine compatibility fix on a WORKING COPY tree (argument: its games/block_assault).
# hud_events calls job.cancel() without self. Luanti 5.18 needs job:cancel(), and the
# dot form raises and shuts the whole server down the second time a quick HUD notice
# shows within its display time (seen by right clicking the shop table mid round).
# No behaviour change: this is what the original call did on older engines.
set -euo pipefail
G=$1
sed -i 's/quick_event_timer\[pname\]\.cancel()/quick_event_timer[pname]:cancel()/' "$G/mods/apis/hud_events/init.lua"
grep -q 'quick_event_timer\[pname\]:cancel()' "$G/mods/apis/hud_events/init.lua"
# mhud builds one-axis HUD vectors. 5.18 rejects them, and the text form shut the server
# down the first time a body died in a respawn delay round (DoRespawnDelay -> hud_add:
# "Invalid vector coordinate y"). Same rule as the earlier compat.patch: {x=N} -> {x=N,y=N}.
sed -i -e 's/(def\.text_scale and {x = def\.text_scale})/(def.text_scale and {x = def.text_scale, y = def.text_scale})/' \
       -e 's/(def\.image_scale and {x = def\.image_scale})/(def.image_scale and {x = def.image_scale, y = def.image_scale})/' \
  "$G/mods/apis/mhud/mhud.lua"
! grep -qE 'and \{x = def\.(text|image)_scale\}\)' "$G/mods/apis/mhud/mhud.lua"
