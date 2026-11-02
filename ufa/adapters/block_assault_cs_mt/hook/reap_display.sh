#!/usr/bin/env bash
# usage: reap_display.sh <display number>
# Kills the Xvfb that owns this game's own display, by the pid in its lock file.
N=$1
case "$N" in 310) ;; *) echo "refusing display $N"; exit 1;; esac
f=/tmp/.X$N-lock
[ -e "$f" ] || exit 0
p=$(tr -d ' ' < "$f")
if [ -n "$p" ] && [ -d "/proc/$p" ] && tr '\0' ' ' < "/proc/$p/cmdline" | grep -q "^Xvfb :$N "; then
  kill "$p"
  sleep 0.3
  [ -d "/proc/$p" ] && kill -9 "$p"
fi
rm -f "$f"
exit 0
