"""Contract 1.4, Dead Signal: Exclusion Zone: canned telemetry diff test (no game, no browser, no build).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies (field
names from the hook's own ``canonicalState`` in hook/ufa_hook.ts) through a fake CDP object set on the
instance, so no Edge, HTTP server or page starts. Group ``contract_1_4`` off, under every GROUP_SETS
entry: observations, events, capabilities and every expression sent to the page byte equal. Group on:
equal after ``strip_1_4``, the page expressions unchanged, every observation valid under
``EpisodeValidator14``, and the outcome as the game's own Mission.outcome says, for every end kind.
"""
from __future__ import annotations

import copy
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "dead_signal_exclusion_zone"


def ds_raw(t: int, *, state: str = "playing", outcome: str = "active", remaining: float | None = None,
           defense: str = "inactive", dprog: float = 0.0, hunt: str = "tracking", extraction: str = "locked",
           grounded: bool = True, shots: int = 0, events: list | None = None) -> dict[str, Any]:
    return {"tick": 100 + 8 * t, "state": state,
            "pos": {"x": 1.0 + t, "y": 0.0, "z": -2.0}, "vel": {"x": 0.1, "y": 0.0, "z": 0.0},
            "yaw": 0.1 * t, "pitch": 0.0, "eyeY": 1.63, "height": 1.75,
            "health": 100.0 - t, "maxHealth": 100.0, "armor": 25.0, "plates": 1, "alive": state != "dying",
            "crouched": False, "grounded": grounded, "sprinting": False, "fov": 75.0,
            "weapon": "rifle", "mag": 30 - shots, "reserve": 90, "cash": 500, "grenades": 2,
            "mission": {"time": 10.0 + 0.1333 * t, "remaining": 890.0 - 0.1333 * t if remaining is None else remaining,
                        "outcome": outcome, "defense": defense, "defenseProgress": dprog, "hunt": hunt,
                        "extraction": extraction},
            "stats": {"kills": 0, "headshots": 0, "salvageEarned": 0, "cratesLooted": 0, "platesUsed": 0,
                      "shots": shots, "hits": 0},
            "weaponStats": {"shots": shots, "hits": 0},
            "actors": [{"id": "z0", "type": "walker", "elite": False, "x": 5.0, "y": 0.0, "z": -7.0, "hp": 100,
                        "maxHp": 100, "helmet": 0, "alive": True, "state": "chase", "los": True, "yaw": 0.0}],
            "events": events or []}


def _seq(end: str) -> tuple[list[dict[str, Any]], int, str]:
    raws = [ds_raw(0),
            ds_raw(1, grounded=False, shots=2,
                   events=[{"type": "pickup", "tick": 108, "source": "self", "target": None, "amount": 1,
                            "detail": {"item": "ammo_drop"}}]),
            ds_raw(2, defense="active", dprog=0.25,
                   events=[{"type": "objective", "tick": 116, "source": None, "target": None, "amount": None,
                            "detail": {"mission_event": "defenseComplete"}}]),
            ds_raw(3, defense="complete", dprog=1.0, hunt="complete", extraction="available"),
            ds_raw(4, defense="complete", dprog=1.0, hunt="complete", extraction="landed")]
    if end == "victory":
        last = ds_raw(5, state="extracting", outcome="victory", defense="complete", dprog=1.0, hunt="complete",
                      extraction="boarded",
                      events=[{"type": "round_end", "tick": 140, "source": None, "target": None, "amount": None,
                               "detail": {"reason": "victory"}}])
        return raws + [last], 0, "won"
    if end == "dead":
        last = ds_raw(5, state="dying", outcome="dead", extraction="failed",
                      events=[{"type": "death", "tick": 140, "source": None, "target": "self", "amount": None,
                               "detail": {"outcome": "dead"}}])
        return raws + [last], 0, "lost"
    if end == "timeout":
        last = ds_raw(5, state="dying", outcome="timeout", remaining=0.0, extraction="failed",
                      events=[{"type": "round_end", "tick": 140, "source": None, "target": None, "amount": None,
                               "detail": {"reason": "timeout"}}])
        return raws + [last], 0, "lost"
    if end == "max_steps":      # the adapter's own end; the game is still playing
        return raws + [ds_raw(5)], 5, "unknown"
    if end == "other_state":    # a non playing state the game names no outcome for
        return raws + [ds_raw(5, state="paused")], 0, "unknown"
    raise ValueError(end)


ENDS = ("victory", "dead", "timeout", "max_steps", "other_state")


class FakeCdp:
    def __init__(self, raws: list[dict[str, Any]]) -> None:
        self.raws = iter(raws)
        self.sent: list[Any] = []

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        self.sent.append(["call", method, params])
        return {}

    def eval(self, expr: str) -> Any:
        self.sent.append(["eval", expr])
        return copy.deepcopy(next(self.raws))


def run_ds(mod, groups, end: str):
    raws, max_steps, _want = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"width": 1280, "height": 720, "connect_timeout": 90.0, "max_steps": max_steps,
                "log_dir": "", "dist_root": None, "ufa_bugs": [], "port_block": None, "bug_obs": False}
    a._cdp = FakeCdp(raws)
    obs = [a.reset(8801791)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._cdp.sent, a.capabilities()


class DeadSignalDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_ds(old, g, end)
                    o_new, s_new, c_new = run_ds(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_ds(new, g | {"contract_1_4"}, end)
                    self.assertEqual(j(s_old), j(s_on))          # nothing new reaches the page
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    self.assertEqual(o_on[-1]["episode"]["outcome"], _seq(end)[2])

    def test_expiry_flag_makes_the_game_deadline_unknown(self):
        from ufa.adapters.dead_signal_exclusion_zone import c14
        old = c14.GAME_EXPIRY_IS_LOST
        try:
            c14.GAME_EXPIRY_IS_LOST = False
            o, _s, _c = run_ds(_load_new(GAME), frozenset({"contract_1_4"}), "timeout")
            self.assertEqual(o[-1]["episode"]["outcome"], "unknown")
            o, _s, _c = run_ds(_load_new(GAME), frozenset({"contract_1_4"}), "dead")
            self.assertEqual(o[-1]["episode"]["outcome"], "lost")
        finally:
            c14.GAME_EXPIRY_IS_LOST = old

    def test_fields_come_from_the_hook(self):
        for g in (frozenset({"contract_1_4"}), frozenset({"contract_1_4", "events"})):
            o, _s, c = run_ds(_load_new(GAME), g, "victory")
            rows = [{r["id"]: r for r in x["extra"]["objective"]} for x in o]
            self.assertEqual(rows[0]["mission_clock"]["timer_s"], 890.0)
            self.assertEqual(rows[0]["mission_clock"]["state"], "active")
            self.assertEqual([r["defense"]["progress"] for r in rows], [0.0, 0.0, 0.25, 1.0, 1.0, 1.0])
            self.assertEqual([r["defense"]["state"] for r in rows[:4]], ["inactive", "inactive", "active", "complete"])
            self.assertEqual([r["hunt"]["state"] for r in rows[2:4]], ["tracking", "complete"])
            self.assertEqual([r["extraction"]["state"] for r in rows[3:]], ["available", "landed", "boarded"])
            self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o[:3]], [True, False, True])
            self.assertTrue(all(x["extra"]["move_state"]["on_ladder"] is False for x in o))   # H261
            self.assertNotIn("zone", o[0]["extra"])
            self.assertNotIn("extra.zone", c["obs"])
            self.assertNotIn("events.pickup.via_buy", c["obs"])

    def test_progress_outside_unit_range_is_null_not_clamped(self):
        from ufa.adapters.dead_signal_exclusion_zone import c14
        obs = {"extra": {}, "episode": {"done": False, "reason": None}}
        c14.post_obs(ds_raw(0, dprog=1.2), obs)
        self.assertIsNone({r["id"]: r for r in obs["extra"]["objective"]}["defense"]["progress"])


if __name__ == "__main__":
    unittest.main()
