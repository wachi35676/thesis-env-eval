"""Apply / revert the working copy for forest_chung (R62059).

apply : copy the pristine game D:/fps-slr/games/R62059-forest-chung/src/forest_chung to
        D:/fps-slr/adapters/work/R62059/site. No game file is modified: the hook is injected at
        run time by hook/driver.mjs.
revert: delete the working copy.
"""
import shutil
import sys
from pathlib import Path

PRISTINE = Path(r"D:\fps-slr\games\R62059-forest-chung\src\forest_chung")
SITE = Path(r"D:\fps-slr\adapters\work\R62059\site")


def ensure() -> Path:
    if not (SITE / "forest_chung.html").exists():
        shutil.copytree(PRISTINE, SITE, dirs_exist_ok=True)
    return SITE


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "apply"
    if cmd == "apply":
        print("applied", ensure())
    elif cmd == "revert":
        shutil.rmtree(SITE, ignore_errors=True)
        print("reverted", SITE)
    else:
        sys.exit("usage: apply.py apply|revert")
