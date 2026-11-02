#!/bin/bash
# Remove the hooked binary and the build tree; the pristine download is never modified.
# (The working copy's game data is left in place; delete $WORK by hand to remove it all.)
WORK=/mnt/d/fps-slr/adapters/work/N0306-S
rm -f "$WORK/sauerbraten/bin_unix/linux_64_client_ufa"
case /root/ufa_build/N0306-S in /root/ufa_build/N0306-S) rm -rf /root/ufa_build/N0306-S;; esac
