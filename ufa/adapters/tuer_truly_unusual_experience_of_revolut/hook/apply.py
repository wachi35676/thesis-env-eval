"""Build the TUER hook overlay in the WORKING COPY; never touches the pristine game.

    python apply.py            patch copies of four sources, compile, jar, mirror to WSL ext4
    python apply.py --revert   remove the WSL mirror and the work-copy build output

Sources come from D:\\fps-slr\\games\\R61990-tuer\\src (read only). Output:
    D:\\fps-slr\\adapters\\work\\R61990\\overlay\\   patched sources and ufa-overlay.jar
    /var/tmp/ufa-R61990/                             ext4 mirror of the release plus a HOME

Every patched line is guarded by engine.ufa.UfaHook.ON, which is true only when the
environment variable UFA_PORT is set. Disarmed, the overlay behaves as the shipped game.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
UID = "R61990"
PRISTINE_SRC = Path(r"D:\fps-slr\games\R61990-tuer\src\src\main\java")
WORK = Path(r"D:\fps-slr\adapters\work") / UID / "overlay"
W_RELEASE = "/mnt/d/fps-slr/games/R61990-tuer/lin/tuer"
W_WORK = "/mnt/d/fps-slr/adapters/work/R61990/overlay"
MIRROR = "/var/tmp/ufa-R61990"

ON = "engine.ufa.UfaHook.ON"
PATCHES = {
    "engine/misc/ApplicativeTimer.java": [
        ("final long rawSystemNanoTime = System.nanoTime();",
         "final long rawSystemNanoTime = engine.ufa.UfaHook.nanoTime();"),
    ],
    "engine/service/Ardor3DGameServiceProvider.java": [
        ("    private final Timer timer;", "    private final engine.ufa.UfaTimer timer;"),
        ("        timer = new Timer();", "        timer = new engine.ufa.UfaTimer();"),
        ("            timer.update();\n            updateLogicalLayer(timer);",
         f"            if ({ON}) engine.ufa.UfaHook.beforeFrame(canvas);\n"
         "            timer.update();\n            updateLogicalLayer(timer);"),
        ("            canvas.draw(null);\n            // Thread.yield();",
         f"            if (!{ON} || engine.ufa.UfaHook.drawThisFrame()) canvas.draw(null);\n"
         f"            if ({ON}) engine.ufa.UfaHook.afterFrame();\n            // Thread.yield();"),
    ],
    "engine/statemachine/ScenegraphStateMachine.java": [
        ("        // goes to the content rating system state\n",
         f"        if ({ON}) engine.ufa.UfaHook.bind(internalStateMachine, mainMenuState, gameState, gameOverState, taskManager);\n"
         "        // goes to the content rating system state\n"),
    ],
    "engine/statemachine/GameState.java": [
        ("            private final void createProjectile(final Spatial weaponSpatial) {\n",
         "            private final void createProjectile(final Spatial weaponSpatial) {\n"
         f"                if ({ON}) engine.ufa.UfaHook.playerShot();\n"),
        ("                                    soldierData.decreaseHealth(25);\n",
         "                                    soldierData.decreaseHealth(25);\n"
         f"                                    if ({ON}) engine.ufa.UfaHook.enemyHit(soldierData, projectileData.getOriginator());\n"),
        ("                                    playerData.decreaseHealth(10);\n",
         "                                    playerData.decreaseHealth(10);\n"
         f"                                    if ({ON}) engine.ufa.UfaHook.playerHit(projectileData.getOriginator());\n"),
        ("                            // removes it from the list of collectible objects\n",
         f"                            if ({ON}) engine.ufa.UfaHook.pickup(((CollectibleUserData<?>) collectibleNode.getUserData()).getLabel(), collectedSubElementsCount);\n"
         "                            // removes it from the list of collectible objects\n"),
        ("            private void createEnemyProjectile(EnemyData enemyData, Mesh enemyMesh, Mesh enemyWeaponMesh) {\n",
         "            private void createEnemyProjectile(EnemyData enemyData, Mesh enemyMesh, Mesh enemyWeaponMesh) {\n"
         f"                if ({ON}) engine.ufa.UfaHook.enemyShot();\n"),
    ],
}


def wsl(script: str, timeout: float = 900) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True,
                       text=True, timeout=timeout)
    if r.returncode != 0:
        raise SystemExit(f"wsl failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
    return r.stdout


def revert() -> None:
    wsl(f"rm -rf {MIRROR}")
    shutil.rmtree(WORK, ignore_errors=True)
    print("reverted: mirror and overlay removed")


def apply() -> None:
    src = WORK / "src"
    shutil.rmtree(WORK, ignore_errors=True)
    src.mkdir(parents=True)
    for rel, edits in PATCHES.items():
        text = (PRISTINE_SRC / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
        for old, new in edits:
            if text.count(old) != 1:
                raise SystemExit(f"{rel}: patch anchor found {text.count(old)} times: {old[:60]!r}")
            text = text.replace(old, new)
        dst = src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text, encoding="utf-8", newline="\n")
    for f in (HERE / "java" / "engine" / "ufa").glob("*.java"):
        dst = src / "engine" / "ufa" / f.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dst)
    config = "\\n".join(["FULLSCREEN=false", "VSYNC=false", "SOUND=false", "SCREEN_WIDTH=640",
                         "SCREEN_HEIGHT=360", "LANGUAGE=en"])
    script = f"""set -e
mkdir -p {MIRROR}
[ -d {MIRROR}/tuer ] || cp -r {W_RELEASE} {MIRROR}/tuer
mkdir -p {MIRROR}/home/.TUER
printf '{config}\\n' > {MIRROR}/home/.TUER/config
printf 'pcm.!default {{ type null }}\\nctl.!default {{ type null }}\\n' > {MIRROR}/home/.asoundrc
J={MIRROR}/tuer/jre/bin
rm -rf {MIRROR}/build && mkdir -p {MIRROR}/build
$J/javac -nowarn -encoding UTF-8 -cp {MIRROR}/tuer/tuer.jar -d {MIRROR}/build $(find {W_WORK}/src -name '*.java')
$J/jar cf {MIRROR}/ufa-overlay.jar -C {MIRROR}/build .
cp {MIRROR}/ufa-overlay.jar {W_WORK}/ufa-overlay.jar
ls -la {MIRROR}
"""
    print(wsl(script))


if __name__ == "__main__":
    revert() if "--revert" in sys.argv else apply()
