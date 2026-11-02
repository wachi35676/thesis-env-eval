#!/usr/bin/env bash
# Start one hooked LinkinLand game. Run inside WSL by the adapter, as ONE process group, so
# that launch and close need a single wsl.exe client and one kill.
#   run.sh DISPLAY_NUMBER [cheat ...]     (UFA_HOOK_PORT, UFA_MAP and UFA_LEVEL come from the caller)
# The game loads over 300 files. Reading them through /mnt/d takes 3 to 7 times longer, so the
# working copy is mirrored to the WSL disk first.
set -u
WORK=/mnt/d/fps-slr/adapters/work/R62496
RUN=/tmp/ufa-work-R62496
N="$1"; shift
if [ -e "/tmp/.X$N-lock" ]; then echo "display :$N already in use" >&2; exit 3; fi
mkdir -p "$RUN" && cp -ru "$WORK/classes" "$WORK/lib" "$WORK/LinkinLand.jar" "$RUN/" || exit 4
cd "$RUN" || exit 4
Xvfb ":$N" -screen 0 1000x720x24 -nolisten tcp >/dev/null 2>&1 &
XP=$!
trap 'kill "$XP" 2>/dev/null' EXIT
for _ in $(seq 1 100); do
  [ -S "/tmp/.X11-unix/X$N" ] && break
  sleep 0.1
done
DISPLAY=":$N" java -Xms128m -Xmx1024m -XX:+UseSerialGC -XX:ActiveProcessorCount=2 \
  -Djava.net.preferIPv4Stack=true -classpath classes:LinkinLand.jar com.main.MainFrame "$@"
