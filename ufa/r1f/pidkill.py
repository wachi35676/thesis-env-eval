"""Killing our own game by its Linux pid, only after an identity check (driver review P1-AL).

A guest pid can be reused by another job once our game has exited. So at launch the driver records
the game's IDENTITY: its pid, its start time (``/proc/<pid>/stat`` field 22, in clock ticks since
boot) and its command line (``/proc/<pid>/cmdline``, base64 of the NUL separated bytes). A kill
happens only when BOTH still match; otherwise it is refused and the refusal is recorded. The check
runs twice: here in Python, to record the reason, and again inside the guest in the same shell that
sends the signal, so no other process can take the pid between the check and the kill.

On Windows, the loop kills only the worker it started, through the ``Popen`` object it still holds;
Windows never reuses a pid while a handle to that process is open, and the loop checks that the
process is still running (``poll() is None``) before it sends ``taskkill``.
"""
from __future__ import annotations

import os
import subprocess
from typing import Any, Callable

NOWIN = 0x08000000

#: Prints "<field 22> <base64 cmdline>" for a pid, or "gone".
_READ = ('p={pid}; [ -r /proc/$p/stat ] || {{ echo gone; exit 0; }}; '
         'st=$(sed "s/^.*) //" /proc/$p/stat | cut -d" " -f20); '
         'cm=$(base64 -w0 < /proc/$p/cmdline); echo "$st $cm"')
#: Kills only if both still match, in one shell.
_KILL = ('p={pid}; [ -r /proc/$p/stat ] || {{ echo gone; exit 0; }}; '
         'st=$(sed "s/^.*) //" /proc/$p/stat | cut -d" " -f20); '
         'cm=$(base64 -w0 < /proc/$p/cmdline); '
         'if [ "$st" = "{st}" ] && [ "$cm" = "{cm}" ]; then kill -9 $p && echo killed; else echo refused; fi')


def wsl(script: str, timeout: float = 30.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN if os.name == "nt" else 0)
    return (r.stdout or "").strip()


def identity(pid: int | None, run: Callable[[str], str] = wsl) -> dict[str, Any] | None:
    """The identity of a live guest process, or None."""
    if not pid:
        return None
    out = run(_READ.format(pid=int(pid)))
    if not out or out == "gone":
        return None
    parts = out.split(" ", 1)
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1]:
        return None
    return {"linux_pid": int(pid), "starttime": parts[0], "cmdline_b64": parts[1]}


def kill_checked(ident: dict[str, Any] | None, run: Callable[[str], str] = wsl) -> str:
    """Kill the process ``ident`` names only if it is still that process. Returns "killed",
    "refused" (the pid now belongs to another process), "gone" (no such pid) or "no_identity"."""
    if not ident or not ident.get("linux_pid") or not ident.get("starttime") or not ident.get("cmdline_b64"):
        return "no_identity"
    now = identity(ident["linux_pid"], run)
    if now is None:
        return "gone"
    if now["starttime"] != ident["starttime"] or now["cmdline_b64"] != ident["cmdline_b64"]:
        return "refused"
    out = run(_KILL.format(pid=int(ident["linux_pid"]), st=ident["starttime"], cm=ident["cmdline_b64"]))
    return out if out in ("killed", "refused", "gone") else "refused"
