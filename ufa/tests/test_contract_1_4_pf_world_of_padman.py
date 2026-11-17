"""Contract 1.4, World of Padman: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from ``TB_BuildState`` in hook/thesis_ctl.c, the default runtime's hook) through a fake
channel on the instance, which records every line sent to the game; the boot is replaced by the state
it leaves (``_fresh``, ``_boot_seed``, ``_last`` and the static item list of ``TB_BuildItems`` without
``ent``, so the default runtime). Group ``contract_1_4`` off, under every GROUP_SETS entry:
observations, events, capabilities and sent lines byte equal. Group on: sent lines equal,
observations equal after ``strip_1_4``, every observation valid under ``EpisodeValidator14``. No
outcome is claimed, so none may appear.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "world_of_padman"

ITEMS = [{"class": "weapon_pumper", "pos": [100.0, 200.0, 24.0]},
         {"class": "item_health", "pos": [-50.0, 10.0, 24.0]}]


def agent(t: int, *, ground: int = 1, alive: int = 1, hp: int = 100, **kw: Any) -> dict[str, Any]:
    a = {"cn": 0, "spawned": 1, "team": 0, "alive": alive, "pmtype": 0 if alive else 3,
         "pos": [10.0 + t, 20.0, 24.0], "vel": [100.0, 0.0, 0.0 if ground else 50.0], "ang": [30.0 + t, -2.0],
         "hp": hp, "hpmax": 100, "armor": 0, "weapon": 2, "ammo": 50, "weapons": 6, "wstate": 0,
         "pmf": 1 if t == 3 else 0, "vh": 26, "ground": ground, "score": 0, "powerups": 0, "holdable": 0,
         "kills": 0, "deaths": 0, "shots": 0, "hits": 0, "dmg_out": 0, "dmg_in": 0, "dmg_self": 0,
         "dmg_team": 0, "d_suicides": 0, "d_kills": 0, "d_deaths": 0, "d_pickups": 0, "acc_hits": 0,
         "acc_shots": 0, "hit_mod": 0, "hit_target": -1, "dmg_from": -1, "dmg_mod": 0, "killed_by": -1,
         "last_victim": -1, "last_mod": 0, "rays": [512, 300, 512, 40]}
    a.update(kw)
    return a


def wop_st(t: int, ag: dict[str, Any], *, inter: int = 0) -> dict[str, Any]:
    return {"step": t, "time": 5000 + 133 * t, "intermission": inter, "agent": ag,
            "players": [{"cn": 1, "name": "PADMAN", "bot": 1, "team": 0, "pos": [300.0, 20.0, 24.0],
                         "hp": 100, "alive": 1, "los": int(t % 2 == 0)}],
            "items_up": "10" if t < 3 else "11"}


def _seq(end: str) -> tuple[list[dict[str, Any]], int]:
    raws = [wop_st(0, agent(0)),
            wop_st(1, agent(1, ground=0, shots=1, hits=1, dmg_out=20, hit_target=1, hit_mod=2)),
            wop_st(2, agent(2, alive=0, hp=0, d_deaths=1, deaths=1, killed_by=1, dmg_in=100, dmg_from=1)),
            wop_st(3, {"spawned": 0, "alive": 0}),
            wop_st(4, agent(4, d_pickups=1))]
    if end == "cap":
        return raws + [wop_st(5, agent(5))], 5
    if end == "intermission":    # another config with a limit; no winner is sent
        return raws + [wop_st(5, agent(5), inter=1)], 0
    raise ValueError(end)


ENDS = ("cap", "intermission")


class _Sock:
    def __init__(self, sent: list[bytes]) -> None:
        self.sent = sent

    def settimeout(self, t: Any) -> None:
        pass

    def sendall(self, b: bytes) -> None:
        self.sent.append(bytes(b))


class FakeCh:
    io_timeout = 60.0

    def __init__(self, raws: list[dict[str, Any]]) -> None:
        self.sent: list[bytes] = []
        self.sock = _Sock(self.sent)
        self._it = iter(raws)

    def recv(self, timeout: float | None = None) -> dict[str, Any]:
        return next(self._it)


def run_wop(mod, groups, end: str):
    raws, max_steps = _seq(end)
    seed = 8801763
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.cfg = {"map": "wop_backyard", "gametype": 0, "kticks": 7, "max_steps": max_steps, "spawn_steps": 60}
    # the state _boot leaves on the default runtime (items without "ent")
    a._items = [dict(it) for it in ITEMS]
    a._v13 = False
    a._item_rows = [{"id": n, "kind": it.get("class"), "pos": [float(v) for v in it["pos"]], "respawn_s": None}
                    for n, it in enumerate(ITEMS)]
    a._item_kind = {r["id"]: r["kind"] for r in a._item_rows}
    a._boot_seed, a._fresh, a._last = seed, True, raws[0]
    a._ch = FakeCh(raws[1:])
    obs = [a.reset(seed)]
    for i in range(5):
        o, _ = a.step(Action(move=1 + i % 4, turn=i % 3, pitch=i % 2, fire=i % 2, jump=int(i == 1),
                             crouch=int(i == 2), use=int(i == 3)))
        obs.append(o)
    ch, a._ch = a._ch, None      # nothing to close
    return obs, ch.sent, a.capabilities()


class WorldOfPadmanDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_wop(old, g, end)
                    o_new, s_new, c_new = run_wop(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(s_old, s_new)
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_wop(new, g | {"contract_1_4"}, end)
                    self.assertEqual(s_old, s_on)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    for k in ("extra.streak", "episode.outcome", "extra.objective", "extra.zone"):
                        self.assertNotIn(k, c_on["obs"])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                        self.assertNotIn("outcome", o["episode"])
                    self.assertTrue(o_on[-1]["episode"]["done"])

    def test_fields_come_from_the_hook(self):
        new = _load_new(GAME)
        o, _s, _c = run_wop(new, frozenset({"contract_1_4"}), "cap")
        # null while the hook reports no spawned agent, unlike 1.3's extra.onground (last record)
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], [True, False, True, None, True, True])
        self.assertEqual([x["extra"]["onground"] for x in o], [True, False, True, True, True, True])


if __name__ == "__main__":
    unittest.main()
