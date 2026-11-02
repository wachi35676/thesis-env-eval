"""Apply or revert the Claude of Duty working copy (R00049).

The hook needs NO change to the game's files: ``ufa_hook.js`` is injected into the
running page by ``driver.mjs`` through Playwright's ``page.evaluate``, after the game
has booted in its own shipped lockstep capture mode. The working copy is a byte copy
of the pristine built ``dist/`` so the driver serves files that no other process
touches; the pristine tree under ``D:\\fps-slr\\games\\`` is only ever read.

    python -m ufa.adapters.claude_of_duty.hook.apply            # create the working copy
    python -m ufa.adapters.claude_of_duty.hook.apply --force    # recreate it
    python -m ufa.adapters.claude_of_duty.hook.apply --revert   # delete it
"""
from __future__ import annotations

import sys

from ufa.adapters.claude_of_duty.adapter import apply_work_copy, revert_work_copy


def main(argv: list[str]) -> int:
    if "--revert" in argv:
        revert_work_copy()
        print("reverted")
        return 0
    print(apply_work_copy(force="--force" in argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
