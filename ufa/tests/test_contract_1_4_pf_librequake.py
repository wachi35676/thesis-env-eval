"""Contract 1.4, LibreQuake: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook states
(field names from hook/ufa_hook.c ``ufa_state``) through a fake ``_raw`` on the instance. Group
``contract_1_4`` off, under every GROUP_SETS entry: observations, events and capabilities byte equal.
Group on: equal after ``strip_1_4``, every observation valid under ``EpisodeValidator14``, and the
outcome as the game's own end says, for every end kind.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "librequake"
MAP = "lq_e0m6"


def lq_raw(t: int, *, intermission: int = 0, map_: str = MAP, self_none: bool = False,
           flags: int = 512) -> dict[str, Any]:
    r: dict[str, Any] = {"status": "ok", "frame": 8 * t, "sv_time": 1.0 + 0.133 * t, "map": map_,
                         "signon": 4, "intermission": intermission, "fov_x": 90.0, "vid_w": 640,
                         "vid_h": 480, "key_dest": 0}
    if self_none:
        r.update({"self": None, "actors": []})
    else:
        r["counts"] = [t, 12, int(t >= 3), 2]
        r["self"] = {"num": 1, "pos": [100.0 + t, 50.0, 24.0], "vel": [10.0, 0.0, 0.0],
                     "v_angle": [0.0, 30.0 + t, 0.0], "view_ofs": 22.0, "health": 100.0,
                     "max_health": 100.0, "armor": 0.0, "weapon": 1, "currentammo": 25,
                     "ammo": [25, 0, 0, 0], "items": 1 | 4096 | 256, "deadflag": 0, "frags": t,
                     "flags": flags}
        r["actors"] = [{"id": 5, "pos": [300.0, 0.0, 24.0], "health": 30.0, "deadflag": 0, "los": 1,
                        "yaw": 90.0, "name": "monster_army"}]
    r["events"] = ([{"type": "hit", "tick": 8 * t, "source": "self", "target": 5, "amount": 4,
                     "detail": None}] if t == 2 else [])
    if intermission and t > 0:
        r["events"].append({"type": "round_end", "tick": 8 * t, "source": None, "target": None,
                            "amount": 0, "detail": "intermission"})
    return r


#: end kind -> (raw states for reset and 5 steps, max_steps, wanted outcome)
def _seq(end: str) -> tuple[list[dict[str, Any]], int, str]:
    raws = [lq_raw(0), lq_raw(1, flags=512 | 16), lq_raw(2, flags=8), lq_raw(3, self_none=True), lq_raw(4)]
    if end == "exit":            # SVC_INTERMISSION: the player touched the exit
        return raws + [lq_raw(5, intermission=1)], 0, "won"       # cl_parse.c 1311-1312
    if end == "finale":          # SVC_FINALE: the episode end
        return raws + [lq_raw(5, intermission=2)], 0, "won"       # cl_parse.c 1318-1319
    if end == "cutscene":        # SVC_CUTSCENE: not a level end
        return raws + [lq_raw(5, intermission=3)], 0, "unknown"
    if end == "level_change":    # a map change the adapter detects by name
        return raws + [lq_raw(5, map_="lq_e0m7")], 0, "unknown"
    if end == "cap":
        return raws + [lq_raw(5)], 5, "unknown"
    raise ValueError(end)


ENDS = ("exit", "finale", "cutscene", "level_change", "cap")


def run_lq(mod, groups, end: str):
    raws, max_steps, _want = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"map": MAP, "skill": 1, "warm_frames": 30, "max_steps": max_steps}
    seq = iter(raws)
    a._raw = lambda line, timeout=60.0: next(seq)
    obs = [a.reset(8801745)]
    for i in range(5):
        o, _ = a.step(Action(move=1, fire=i % 2, jump=int(i == 1)))
        obs.append(o)
    return obs, a.capabilities()


class LibreQuakeDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, c_old = run_lq(old, g, end)
                    o_new, c_new = run_lq(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, c_on = run_lq(new, g | {"contract_1_4"}, end)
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

    def test_fields_come_from_the_hook(self):
        new = _load_new(GAME)
        o, _c = run_lq(new, frozenset({"contract_1_4"}), "exit")
        ms = [x["extra"]["move_state"] for x in o]
        self.assertEqual(ms[0], {"on_ground": True, "wall_contact": None, "on_ladder": None, "mode": "dry"})   # H262
        self.assertEqual(ms[1]["mode"], "liquid")                    # FL_INWATER
        self.assertIs(ms[2]["on_ground"], False)                    # FL_ONGROUND clear
        self.assertIsNone(ms[3]["on_ground"])                       # self null during the restart
        obj = {r["id"]: r for r in o[3]["extra"]["objective"]}
        self.assertIsNone(obj["monsters"]["count"])
        obj = {r["id"]: r for r in o[4]["extra"]["objective"]}
        self.assertEqual((obj["monsters"]["count"], obj["monsters"]["goal"]), (4, 12))
        self.assertEqual((obj["secrets"]["count"], obj["secrets"]["goal"]), (1, 2))
        self.assertIsNone(obj["monsters"]["progress"])


if __name__ == "__main__":
    unittest.main()
