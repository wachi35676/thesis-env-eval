"""Apply / revert the working copy for Dust Corridor (R26664).

apply : copy the pristine built game D:\fps-slr\games\R26664-dust-corridor\src\dist
        into D:\fps-slr\adapters\work\R26664\dist (the hook is injected at run time
        by hook/driver.mjs, so no file of the game is modified at all).
revert: delete the working copy.
"""
import shutil
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R26664-dust-corridor\src\dist")
WORK = Path(r"D:\fps-slr\adapters\work\R26664\dist")

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "apply"
    if cmd == "apply":
        shutil.copytree(PRISTINE, WORK, dirs_exist_ok=True)
        print("applied", WORK)
    elif cmd == "revert":
        shutil.rmtree(WORK, ignore_errors=True)
        print("reverted", WORK)
    else:
        sys.exit("usage: apply.py apply|revert")
