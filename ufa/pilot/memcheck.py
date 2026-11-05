"""Memory gate before a game process starts (injection pilot brief rule 6). Standard library only.

Require available physical memory >= 4 GB and free commit >= 10 GB. Waits, checking every
``poll_s`` seconds, up to ``max_wait_s``; returns the last reading and whether it passed.
On a machine without the Windows API (tests on Linux) it reports ``unknown`` and passes.
"""
from __future__ import annotations

import ctypes
import sys
import time
from typing import Any

MIN_AVAIL_GB = 4.0
MIN_COMMIT_GB = 10.0


class _MEMSTATUS(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def reading() -> dict[str, Any]:
    if sys.platform != "win32":
        return {"avail_gb": None, "commit_free_gb": None, "basis": "unknown platform"}
    st = _MEMSTATUS()
    st.dwLength = ctypes.sizeof(_MEMSTATUS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))   # type: ignore[attr-defined]
    return {"avail_gb": round(st.ullAvailPhys / 2 ** 30, 2),
            "commit_free_gb": round(st.ullAvailPageFile / 2 ** 30, 2),
            "basis": "GlobalMemoryStatusEx ullAvailPhys, ullAvailPageFile"}


def ok(r: dict[str, Any]) -> bool:
    if r["avail_gb"] is None:
        return True
    return r["avail_gb"] >= MIN_AVAIL_GB and r["commit_free_gb"] >= MIN_COMMIT_GB


def wait_for_memory(max_wait_s: float = 900.0, poll_s: float = 30.0, log: Any = None) -> dict[str, Any]:
    t0 = time.time()
    while True:
        r = reading()
        r["passed"] = ok(r)
        r["waited_s"] = round(time.time() - t0, 1)
        if r["passed"] or time.time() - t0 >= max_wait_s:
            return r
        if log:
            log(f"memory gate waiting: {r}")
        time.sleep(poll_s)
