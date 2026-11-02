#!/bin/bash
# Remove the UFA working copy entirely. The pristine download is never modified.
set -e
WORK=/mnt/d/fps-slr/adapters/work/N0041/ac
case "$WORK" in /mnt/d/fps-slr/adapters/work/N0041/*) rm -rf "$WORK" ;; *) echo "refusing"; exit 1 ;; esac
