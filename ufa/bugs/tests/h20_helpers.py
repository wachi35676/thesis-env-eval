"""Shared synthetic streams for the ruling H20 (2) PKR tests of the seven Quake family games
(2026-11-10). Each game's test builds its extra.items rows with its own adapter conversion and
then checks the shared PKR gate and oracle against the game's own params and cause."""
from __future__ import annotations

import math
from typing import Any, Callable

import ufa.bugs.ext.pkr_cube2  # noqa: F401  (registers CUBE2_PKR_AGENT)
from ufa.bugs.gates import evaluate_gate
from ufa.bugs.oracles import evaluate_oracle
from ufa.bugs.tests.helpers import DT, SB, ev

AGENT = "self"


def pkr_stream(rows: Callable[[bool], list[dict[str, Any]]], item_id: Any, pos: list[float],
               respawn_s: float, *, returns: bool, wait_extra_s: float = 1.0, away: float = 500.0,
               back: float = 10.0) -> Any:
    """rows(available) gives the extra.items list with the PKR item's availability set. The agent
    stands on the item, takes it (pickup naming the item, availability flips), walks away, and is
    back ``back`` units from it after the interval plus ``wait_extra_s``. With ``returns`` the item
    is available again at the interval, as the shipped game does."""
    far = [pos[0] + away, pos[1], pos[2]]
    sb = SB(pos=list(pos), armor=0.0)
    sb.recs[0]["obs"]["extra"]["items"] = rows(True)
    sb.step(events=[ev("pickup", AGENT, item_id, amount=1, detail={"kind": "x", "item_id": item_id})],
            extra={"items": rows(False)}, armor=50.0)
    n_wait = int(math.ceil(respawn_s / DT))
    sb.step(n=n_wait - 1, pos=far, extra={"items": rows(False)})
    sb.step(pos=far, extra={"items": rows(returns)})
    n_back = int(math.ceil(wait_extra_s / DT))
    sb.step(n=n_back, pos=[pos[0] + back, pos[1], pos[2]], extra={"items": rows(returns)})
    return sb.stream()


def check_pkr(tc, cause: dict, P, rows, item_id, pos, respawn_s) -> None:
    """The cause's gate passes and its oracle fires on the defect stream, and the oracle stays
    silent on the shipped stream (item back on time)."""
    bad = pkr_stream(rows, item_id, pos, respawn_s, returns=False)
    good = pkr_stream(rows, item_id, pos, respawn_s, returns=True)
    tc.assertTrue(evaluate_gate(cause["gate"], bad, P), "gate should pass after the interval")
    fired = evaluate_oracle(cause["oracle"], bad, P)
    tc.assertEqual(len(fired), 1)
    tc.assertEqual(fired[0].body, AGENT)
    tc.assertEqual(evaluate_oracle(cause["oracle"], good, P), [])
