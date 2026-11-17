"""Contract 1.4, nazi_zombies_portable: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned bridge replies
(field names from the bridge's own ``NZPB_WriteState``, hook/fteqw-f937b9d-nzp-bridge-hl2.patch)
through a fake transport. Group ``contract_1_4`` off, under every GROUP_SETS entry: observations,
events, capabilities and every command sent byte equal. Group on: capabilities valid, observations
equal after ``strip_1_4``, every observation valid under ``EpisodeValidator14``, outcome null while
running and as the game's own end says when done. A points drop beside a wall buy is in the canned
data, and no buy event may appear, because the bridge reports none.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "nazi_zombies_portable"


def nzp_raw(k: int, *, map_: str = "nzp_warehouse", gameover: bool = False, restarted: bool = False,
            active: bool = True) -> dict[str, Any]:
    """One bridge reply ``k`` control steps after the reset row."""
    tick = 8 * k
    head = {"kind": "state", "episode": 1, "seed": 8801742, "step": k, "tick": tick, "hz": 60,
            "ticks_per_step": 8, "map": map_, "spawncount": 2 if restarted else 1,
            "map_restarted": int(restarted), "sv_time": 1.0 + tick / 60.0, "physicstime": 1.0 + tick / 60.0,
            "frametime": 1 / 60.0}
    if not active:
        return {**head, "active": 0}
    zhp = 150.0 if k < 2 else 130.0
    z = [[40, 0, 100.0, 50.0, 0.0, zhp, 1], [41, 1, 300.0, 50.0, 0.0, 60.0, 0]]
    if k >= 3:
        z = z[:1]                                         # the dog is gone at step 3 (kills rises)
    return {**head, "active": 1,
            "g": {"time": 1.0 + tick / 60.0, "rounds": 1.0 if k < 4 else 2.0, "Total_Zombies": 6.0,
                  "Current_Zombies": 2.0, "Remaining_Zombies": 6.0 - min(k, 3),
                  "isPowerOn": 1.0 if k >= 3 else 0.0, "activated_power_switches": 1.0 if k >= 3 else 0.0,
                  "dogRound": 0.0, "roundinit": 1.0, "player_count": 1.0},
            "gameover": int(gameover),
            "me": {"ent": 1, "origin": [10.0 + k, 20.0, 32.0], "v_angle": [-2.0, 90.0 + k, 0.0],
                   "velocity": [10.0, 0.0, 0.0], "view_ofs": [0.0, 0.0, 32.0],
                   "health": 100.0 - 10 * min(k, 2), "max_health": 100.0,
                   "points": 500.0 if k < 2 else (510.0 if k < 3 else 10.0), "score": 10.0 * min(k, 2),
                   "kills": 0.0 if k < 3 else 1.0, "downed": 0.0, "perks": 0.0,
                   "weapon": 1.0 if k < 3 else 2.0, "currentammo": 32.0, "currentmag": 8.0 - min(k, 2),
                   "weapon_count": 1.0, "zoom": 0.0, "stance": 2.0, "semi_actions": 0.0, "flags": 512.0,
                   "movetype": 3.0, "solid": 3.0,
                   "buttons": [1.0 if k in (1, 2) else 0.0, 0, 0, 0, 0, 0, 0, 0], "impulse": 0.0,
                   "classname": "player"},
            "hl": {"viewzoom": 1.0, "tz": [[40, 0, 0, 0, 0, 0, 0, 1]]},
            "z": z,
            "it": [[60, "buy_weapon", 12.0, 22.0, 40.0, 1.0, 0.0, 500.0, 0.0],
                   [61, "weapon_wall", 12.0, 22.0, 40.0, 0.0, 0.0, -1.0, 0.0],
                   [62, "power_switch", 80.0, 80.0, 40.0, 1.0, 1.0 if k >= 3 else 0.0, -1.0, 0.0]]}


def script(end: str) -> list[dict[str, Any]]:
    """The RESET row, the absorbed no-op step, then five step replies; the fifth is the end."""
    other = "4all" if end == "gameover_other_map" else "nzp_warehouse"
    rows = [nzp_raw(0, map_=other), nzp_raw(0, map_=other)]
    for k in range(1, 6):
        last = k == 5
        if last and end in ("gameover", "gameover_other_map"):
            rows.append(nzp_raw(k, map_=other, gameover=True))
        elif last and end == "restart":
            rows.append(nzp_raw(k, restarted=True))
        elif last and end == "inactive":
            rows.append(nzp_raw(k, active=False))
        else:
            rows.append(nzp_raw(k, map_=other))
    return rows


def run_nzp(mod, groups, end: str = "gameover"):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"map": "4all" if end == "gameover_other_map" else "nzp_warehouse",
                "max_steps": 4 if end == "cap" else 0, "connect_timeout": 60.0}
    seq = iter(script(end))
    sent: list[str] = []

    def fake(line: str, timeout: float = 60.0) -> dict[str, Any]:
        sent.append(line)
        return next(seq)
    a._raw = fake
    obs = [a.reset(8801742)]
    for i in range(4 if end == "cap" else 5):
        if i == 1:
            act = Action(move=3, fire=1, look=(2.0, 1.0))
        else:
            act = Action(move=1, fire=int(i == 0), turn=1, use=int(i == 2), crouch=int(i == 3))
        o, _ = a.step(act)
        obs.append(o)
    return obs, sent, a.capabilities()


class NazizombiesPortableDiff(unittest.TestCase):
    ENDS = {"gameover": "lost",      # auditor note 2026-11-17 item 1: the solo game over on nzp_warehouse
            "gameover_other_map": "unknown", "restart": "unknown",
            "inactive": "unknown", "cap": "unknown"}

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in self.ENDS.items():
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_nzp(old, g, end)
                    o_new, s_new, c_new = run_nzp(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_nzp(new, g | {"contract_1_4"}, end)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(s_old), j(s_on))
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["outcome"], want)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))

    def test_rows_buys_and_claims(self):
        o, _s, c = run_nzp(_load_new(GAME), frozenset({"contract_1_4", "items"}), "gameover")
        self.assertNotIn("events.pickup.via_buy", c["obs"])
        self.assertNotIn("extra.move_state", c["obs"])
        # the canned points fall at step 3 (the adapter's own spent_points event), yet no buy event
        self.assertTrue(any((e.get("detail") or {}).get("spent_points") for e in o[3]["events"]))
        for o_ in o:
            for e in o_["events"]:
                self.assertNotEqual((e.get("detail") or {}).get("via"), "buy")
        rnd, pw = o[0]["extra"]["objective"]
        self.assertEqual((rnd["kind"], rnd["count"], rnd["goal"], rnd["total_zombies"], rnd["remaining_zombies"]),
                         ("wave", 1, None, 6, 6))
        self.assertEqual((pw["state"], o[3]["extra"]["objective"][1]["state"]), ("off", "on"))
        self.assertEqual(o[4]["extra"]["objective"][0]["count"], 2)
        oi, _s, _c = run_nzp(_load_new(GAME), frozenset({"contract_1_4"}), "inactive")
        self.assertEqual([r["count"] for r in oi[-1]["extra"]["objective"]], [None, None])
        self.assertIsNone(oi[-1]["extra"]["objective"][1]["state"])


if __name__ == "__main__":
    unittest.main()
