"""Apply / revert / verify the Astra Floor T1 hook on the WORKING COPY only.

    python ufa/adapters/astra_floor/hook/apply_hook.py apply  [--work D:\\fps-slr\\adapters\\work\\R15350\\src]
    python ufa/adapters/astra_floor/hook/apply_hook.py revert [--work ...]
    python ufa/adapters/astra_floor/hook/apply_hook.py status [--work ...]

The hook is two guarded lines.

* ``app/page.tsx``: after the page creates its ``Game`` it publishes the
  instance as ``window.__UFA_GAME__`` only when ``window.__UFA_HOOK__`` is
  truthy. ``__UFA_HOOK__`` is set exclusively by the adapter (through the
  DevTools protocol, before any page script runs), so with the hook disarmed
  the line is a no-op and the game behaves bit identically.
* ``vite.config.ts``: the Cloudflare worker inspector (fixed port 9229, outside
  this game's port block and shared by every vinext project) is disabled only
  when the adapter sets ``UFA_INSPECTOR_PORT``. Build tooling only; no gameplay.

Everything else (lockstep frame pump, seeded RNG, input, telemetry) is injected
at runtime by ``hook/ufa_hook.js``; no other game file is touched.

The pristine download under D:\\fps-slr\\games\\ is never written: this script
refuses any path below it.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

DEFAULT_WORK = Path(r"D:\fps-slr\adapters\work\R15350\src")
PRISTINE_ROOT = Path(r"D:\fps-slr\games")

PAGE_ANCHOR = "      engine.current = g;\n"
PAGE_LINE = ("      if ((window as unknown as { __UFA_HOOK__?: boolean }).__UFA_HOOK__) "
             "(window as unknown as { __UFA_GAME__?: unknown }).__UFA_GAME__ = g; "
             "// UFA R15350 guarded hook: no-op unless the adapter sets __UFA_HOOK__\n")
VITE_ANCHOR = "        viteEnvironment: { name: 'rsc', childEnvironments: ['ssr'] },\n"
VITE_LINE = ("        inspectorPort: process.env.UFA_INSPECTOR_PORT ? false : undefined, "
             "// UFA R15350 guarded: no worker inspector port only under the adapter\n")

PATCHES = (("app/page.tsx", PAGE_ANCHOR, PAGE_LINE),
           ("vite.config.ts", VITE_ANCHOR, VITE_LINE))


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(cmd: str, work: Path) -> int:
    work = work.resolve()
    try:
        work.relative_to(PRISTINE_ROOT.resolve())
        print("refusing: path is inside the pristine games folder", file=sys.stderr)
        return 2
    except ValueError:
        pass
    rc = 0
    for rel, anchor, line in PATCHES:
        f = work / rel
        # Keep the file's own line endings byte for byte (the upstream tree is CRLF).
        text = f.read_bytes().decode("utf-8")
        eol = "\r\n" if "\r\n" in text else "\n"
        anchor, line = anchor.replace("\n", eol), line.replace("\n", eol)
        hooked = line in text
        if cmd == "apply" and not hooked:
            if text.count(anchor) != 1:
                print(f"{rel}: anchor not found exactly once; upstream changed", file=sys.stderr)
                rc = 2
                continue
            f.write_bytes(text.replace(anchor, anchor + line).encode("utf-8"))
        elif cmd == "revert" and hooked:
            f.write_bytes(text.replace(line, "").encode("utf-8"))
        state = "HOOKED" if line in f.read_bytes().decode("utf-8") else "clean"
        print(f"{cmd} {rel}: {state} sha256={sha(f)}")
    return rc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["apply", "revert", "status"])
    ap.add_argument("--work", default=str(DEFAULT_WORK))
    a = ap.parse_args(argv)
    return run(a.cmd, Path(a.work))


if __name__ == "__main__":
    raise SystemExit(main())
