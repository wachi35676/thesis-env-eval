#!/usr/bin/env bash
# Build the UFA-hooked working copy of LinkinLand (uid R62496). Run inside WSL Ubuntu.
#   apply.sh          (re)create the working copy from the pristine download, patch, compile
#   apply.sh revert   delete the working copy (the pristine download is never touched)
# Pristine: /mnt/d/fps-slr/games/R62496-linkinland  (read only here)
# Working : /mnt/d/fps-slr/adapters/work/R62496
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PRISTINE=/mnt/d/fps-slr/games/R62496-linkinland
WORK=/mnt/d/fps-slr/adapters/work/R62496
if [ "${1:-}" = "revert" ]; then rm -rf "$WORK/src" "$WORK/classes" "$WORK/lib" "$WORK/LinkinLand.jar"; echo "reverted $WORK"; exit 0; fi
FILES="com/main/MainFrame.java com/main/Game.java com/Monster.java com/sound/GameSounds.java com/main/loader/GameLoader.java com/scene/Scene.java com/scene/Weapon.java"
rm -rf "$WORK/src" "$WORK/classes" "$WORK/lib"
mkdir -p "$WORK/src" "$WORK/classes"
cp "$PRISTINE/dl/LinkinLand.jar" "$WORK/"
(cd "$WORK" && unzip -q LinkinLand.jar 'lib/*')
for f in $FILES; do
  mkdir -p "$WORK/src/$(dirname "$f")"
  # The sources have CRLF line ends; the patch is against LF.
  sed 's/\r$//' "$PRISTINE/src/src/$f" > "$WORK/src/$f"
done
(cd "$WORK/src" && patch -p1 < "$HERE/linkinland_ufa.patch")
cp "$HERE/Ufa.java" "$WORK/src/com/main/Ufa.java"
cp "$HERE/run.sh" "$WORK/run.sh"
(cd "$WORK/src" && javac -nowarn -encoding ISO-8859-1 -cp ../LinkinLand.jar -d ../classes \
   com/main/Ufa.java $FILES)
test -f "$WORK/classes/com/main/Ufa.class"
(cd "$WORK" && sha256sum LinkinLand.jar classes/com/main/Ufa.class src/com/main/Ufa.java \
   $(for f in $FILES; do echo "src/$f"; done) > build.sha256)
echo "built $WORK"
