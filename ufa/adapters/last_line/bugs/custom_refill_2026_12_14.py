"""Oracle of the Last Line REFILL causes (2026-12-14, BRIEF-NEWCAUSES-2026-12-14, design bugs-work/refill1214/DESIGN.md).

New versioned file; the frozen plugins custom and custom_2026_12_07r3 are imported and used unchanged. The refill causes use the
FROZEN gate type LL8 (links only). Their symptom channel is the harness kill statistic extra.stats.kills, because the game kill counter
extra.kills carries the 47 frozen cause bits 6..52 and has no free exact bit below 2^53.

LLRF_BIT: cfg {"bit": b}, b in 6..52. Fires at every step t (t-1 and t alive, t not a restart) where bit b of the cause part of
extra.stats.kills (the value less its value modulo 2^6) differs between t-1 and t. A line by line copy of custom_2026_12_07r3.LL8_BIT
with the field changed. The hook raises e.stats.kills by 1 per kill event of the agent and resets it at each episode reset, and a
life has at most 49 kills, so the cause part never changes on the clean build.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num
from ufa.adapters.last_line.bugs.custom_2026_12_07r3 import _pair, NAT_BITS


def _f(s: Stream, t: int, check: str, **detail) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def _skills(s: Stream, t: int):
    st = s.extra(t, "stats")
    return st.get("kills") if isinstance(st, dict) else None


def _kbits(v) -> int | None:
    x = num(v)
    if x is None:
        return None
    k = int(x)
    return k - (k % (1 << NAT_BITS))


def oracle_llrf_bit(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    b = int(cfg["bit"])
    out = []
    for t in range(1, len(s)):
        if not _pair(s, t):
            continue
        k0, k1 = _kbits(_skills(s, t - 1)), _kbits(_skills(s, t))
        if k0 is None or k1 is None:
            continue
        if ((k0 ^ k1) >> b) & 1:
            out.append(_f(s, t, "stats_kill_bit", bit=b, kills_before=_skills(s, t - 1), kills_after=_skills(s, t)))
    return out


register_oracle("LLRF_BIT", oracle_llrf_bit, replace=True)
