"""Tests for the smoke harness probe rules: readiness wait, not-applicable weapon probes
and the reload sequence. Run: python -m unittest discover -s ufa -t . -p "test_*.py"

Every test drives the dummy adapter in process (``transport: inproc``) through a small
subclass that imitates one shipped behaviour: a start freeze, an unarmed start, a
magazine the game refills on its own, an edge-triggered trigger.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.adapters._dummy.adapter import DummyAdapter
from ufa.adapters._dummy.game import WEAPON_ORDER, WEAPONS
from ufa.base import make_capabilities, validate_capabilities
from ufa.contract import Action
from ufa.smoke import (MAX_READY_STEPS, NA_MAG_FULL, NA_NO_AMMO, NA_NO_WEAPON, NOT_APPLICABLE,
                       run_smoke)

INPROC = {"transport": "inproc"}


def smoke(cls: type[DummyAdapter], **kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = dict(episodes=1, steps=40, det_steps=20, config=INPROC, timeout_s=120)
    args.update(kw)
    return run_smoke(cls, **args)


class Frozen(DummyAdapter):
    """The game ignores every input for FREEZE steps after reset (a buy freeze)."""
    FREEZE = 40

    def reset(self, seed: int) -> dict[str, Any]:
        self._n = 0
        return super().reset(seed)

    def step(self, action: Action):
        self._n += 1
        if self._n <= self.FREEZE:
            action = Action.noop()
        return super().step(action)


class FrozenCanAct(Frozen):
    """As Frozen, and publishes extra.can_act."""

    def _mark(self, obs: dict[str, Any]) -> dict[str, Any]:
        obs["extra"]["can_act"] = self._n >= self.FREEZE
        return obs

    def reset(self, seed: int) -> dict[str, Any]:
        obs = super().reset(seed)
        return self._mark(obs)

    def step(self, action: Action):
        obs, ev = super().step(action)
        return self._mark(obs), ev


class FrozenDeclared(Frozen):
    """As Frozen, and declares ready_after_steps in its capabilities."""

    def capabilities(self) -> dict[str, Any]:
        c = super().capabilities()
        c["ready_after_steps"] = self.FREEZE
        return c


class Transport(Frozen):
    """Carried at a constant speed with no control for FREEZE steps (XO beta's transport)."""

    def step(self, action: Action):
        if self._n < self.FREEZE:
            self._game.p["x"] = min(30.0, self._game.p["x"] + 0.5)
        return super().step(action)


class NeverMoves(DummyAdapter):
    """Movement never works (the generic test must give up and not wait)."""

    def step(self, action: Action):
        return super().step(action.replace(move=0))


def _declares_weapon(caps: dict[str, Any]) -> dict[str, Any]:
    caps["obs"] = {**caps["obs"], "self.weapon": "authoritative",
                   "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative"}
    return caps


class Unarmed(DummyAdapter):
    """The player starts with no weapon: weapon null, no ammo, fire and reload do nothing."""
    DECLARE_WEAPON = True

    def capabilities(self) -> dict[str, Any]:
        c = super().capabilities()
        return _declares_weapon(c) if self.DECLARE_WEAPON else c

    def _strip(self, obs: dict[str, Any]) -> dict[str, Any]:
        obs["self"].update(weapon=None, ammo_mag=None, ammo_reserve=None)
        return obs

    def reset(self, seed: int) -> dict[str, Any]:
        return self._strip(super().reset(seed))

    def step(self, action: Action):
        obs, ev = super().step(action.replace(fire=0, reload=0, next_weapon=0))
        obs = self._strip(obs)
        return obs, obs["events"]


class UnarmedUndeclared(Unarmed):
    """Same game, but the adapter does not say it reads self.weapon: null means unknown."""
    DECLARE_WEAPON = False


class ArmedFalse(DummyAdapter):
    """Publishes extra.armed = False and ignores fire (the optional explicit signal)."""

    def _mark(self, obs: dict[str, Any]) -> dict[str, Any]:
        obs["extra"]["armed"] = False
        return obs

    def reset(self, seed: int) -> dict[str, Any]:
        return self._mark(super().reset(seed))

    def step(self, action: Action):
        obs, ev = super().step(action.replace(fire=0, reload=0))
        return self._mark(obs), ev


class EmptyGun(DummyAdapter):
    """Holds a weapon with no ammunition at all."""

    def capabilities(self) -> dict[str, Any]:
        return _declares_weapon(super().capabilities())

    def reset(self, seed: int) -> dict[str, Any]:
        super().reset(seed)
        for k in self._game.p["ammo"]:
            self._game.p["ammo"][k] = [0, 0]
        return self._game.obs()


class AutoRefill(DummyAdapter):
    """The game refills the magazine on its own before the next step (Blue Nebula)."""

    def step(self, action: Action):
        p = self._game.p
        wid = WEAPON_ORDER[p["w"]]
        p["ammo"][wid][0] = WEAPONS[wid]["mag"]
        return super().step(action)


class SemiAuto(DummyAdapter):
    """Edge-triggered fire: a held trigger fires once, a new press is needed for the next shot."""

    def reset(self, seed: int) -> dict[str, Any]:
        self._prev_fire = 0
        return super().reset(seed)

    def step(self, action: Action):
        edge = int(action.fire == 1 and self._prev_fire == 0)
        self._prev_fire = action.fire
        return super().step(action.replace(fire=edge))


class ReadinessTests(unittest.TestCase):
    def test_immediately_ready_waits_nothing(self) -> None:
        rep = smoke(DummyAdapter)
        rd = rep["readiness"]
        self.assertEqual(rd["basis"], "generic_movement")
        self.assertEqual(rd["steps_waited"], 0)
        self.assertEqual({v["waited"] for v in rd["per_probe"].values()}, {0})
        self.assertEqual(rep["verdict"]["status"], "PASS", rep["verdict"])
        self.assertEqual(rep["verdict"]["readiness"], {"basis": "generic_movement", "steps_waited": 0})

    def test_generic_wait_through_a_start_freeze(self) -> None:
        rep = smoke(Frozen)
        rd = rep["readiness"]
        self.assertEqual(rd["basis"], "generic_movement")
        # every probe starts after the freeze: preamble + wait > FREEZE
        self.assertGreater(rd["preamble_steps"] + rd["steps_waited"], Frozen.FREEZE)
        self.assertLessEqual(rd["steps_waited"], MAX_READY_STEPS)
        for name in ("move", "fire", "reload"):
            self.assertEqual(rd["per_probe"][name]["waited"], rd["steps_waited"])
        self.assertEqual(rep["verdict"]["status"], "PASS", rep["verdict"])
        for name in ("move", "turn", "fire", "jump"):
            self.assertEqual(rep["probes"][name]["status"], "pass", name)
        self.assertEqual(rep["probes"]["reload"]["status"], "pass")

    def test_drift_on_a_transport_is_not_readiness(self) -> None:
        rep = smoke(Transport)
        rd = rep["readiness"]
        self.assertEqual(rd["basis"], "generic_movement")
        self.assertGreater(rd["preamble_steps"] + rd["steps_waited"], Transport.FREEZE)
        self.assertEqual(rep["probes"]["move"]["status"], "pass")

    def test_can_act_signal(self) -> None:
        rep = smoke(FrozenCanAct)
        rd = rep["readiness"]
        self.assertEqual(rd["basis"], "obs_extra_can_act")
        self.assertEqual(rd["per_probe"]["fire"], {"waited": FrozenCanAct.FREEZE - rd["preamble_steps"],
                                                    "can_act": True})
        self.assertEqual(rep["verdict"]["status"], "PASS", rep["verdict"])

    def test_declared_ready_after_steps(self) -> None:
        rep = smoke(FrozenDeclared)
        rd = rep["readiness"]
        self.assertEqual(rd["basis"], "declared_ready_after_steps")
        self.assertEqual(rd["declared"], FrozenDeclared.FREEZE)
        self.assertEqual(rd["steps_waited"], FrozenDeclared.FREEZE - rd["preamble_steps"])
        self.assertEqual(rep["verdict"]["status"], "PASS", rep["verdict"])

    def test_generic_gives_up_and_keeps_the_old_verdict(self) -> None:
        rep = smoke(NeverMoves)
        rd = rep["readiness"]
        self.assertEqual(rd["basis"], "generic_movement_not_seen")
        self.assertEqual(rd["steps_waited"], 0)
        self.assertEqual(rd["cycles_tried"], MAX_READY_STEPS // 6)
        self.assertEqual(rep["probes"]["move"]["status"], "fail")
        self.assertEqual(rep["verdict"]["status"], "PARTIAL")

    def test_wait_issues_only_noops(self) -> None:
        episodes: list[list[Action]] = []

        class Spy(FrozenDeclared):
            def reset(self, seed: int):
                episodes.append([])
                return super().reset(seed)

            def step(self, action: Action):
                episodes[-1].append(action)
                return super().step(action)
        rep = smoke(Spy)
        n_probe_resets = len(rep["readiness"]["per_probe"])
        self.assertEqual(n_probe_resets, 10)
        lead = rep["readiness"]["preamble_steps"] + rep["readiness"]["steps_waited"]
        self.assertEqual(lead, FrozenDeclared.FREEZE)
        for seq in episodes[-n_probe_resets:]:
            self.assertGreater(len(seq), lead)
            self.assertTrue(all(a.is_noop() for a in seq[:lead]))
            self.assertFalse(all(a.is_noop() for a in seq[lead:]))

    def test_capability_validation(self) -> None:
        c = make_capabilities(tier="T1", engine="x", actions=["move"], obs={}, speed="lockstep",
                              determinism="expected", headless=True, ready_after_steps=60)
        self.assertEqual(c["ready_after_steps"], 60)
        self.assertEqual(validate_capabilities(c), [])
        c2 = make_capabilities(tier="T1", engine="x", actions=["move"], obs={}, speed="lockstep",
                               determinism="expected", headless=True)
        self.assertNotIn("ready_after_steps", c2)
        self.assertTrue(validate_capabilities({**c, "ready_after_steps": -1}))
        self.assertTrue(validate_capabilities({**c, "ready_after_steps": True}))


class WeaponProbeTests(unittest.TestCase):
    def test_unarmed_is_not_applicable_and_not_partial(self) -> None:
        rep = smoke(Unarmed)
        for name in ("fire", "reload", "next_weapon"):
            pr = rep["probes"][name]
            self.assertEqual(pr["status"], NOT_APPLICABLE, (name, pr))
            self.assertEqual(pr["reason"], f"not applicable: {NA_NO_WEAPON}")
            self.assertIsNone(pr["state_at_probe"]["weapon"])
        v = rep["verdict"]
        self.assertEqual(v["status"], "PASS", v)
        self.assertEqual(v["probes"]["fire"], NOT_APPLICABLE)
        self.assertIn("fire", v["not_applicable"])
        self.assertTrue(any(w.startswith("probe fire: not applicable") for w in v["warnings"]))

    def test_null_weapon_without_declaration_still_fails(self) -> None:
        rep = smoke(UnarmedUndeclared)
        self.assertEqual(rep["probes"]["fire"]["status"], "fail")
        self.assertEqual(rep["verdict"]["status"], "PARTIAL")

    def test_extra_armed_false(self) -> None:
        rep = smoke(ArmedFalse)
        self.assertEqual(rep["probes"]["fire"]["status"], NOT_APPLICABLE)
        self.assertEqual(rep["probes"]["fire"]["state_at_probe"]["extra.armed"], False)
        self.assertEqual(rep["verdict"]["status"], "PASS", rep["verdict"])

    def test_no_ammunition(self) -> None:
        rep = smoke(EmptyGun)
        self.assertEqual(rep["probes"]["fire"]["status"], NOT_APPLICABLE)
        self.assertEqual(rep["probes"]["fire"]["reason"], f"not applicable: {NA_NO_AMMO}")
        self.assertEqual(rep["probes"]["reload"]["status"], NOT_APPLICABLE)
        # next_weapon does not depend on ammunition, so it is still tested and passes
        self.assertEqual(rep["probes"]["next_weapon"]["status"], "pass")

    def test_a_passing_probe_is_never_rewritten(self) -> None:
        class ArmedFalseButFires(DummyAdapter):
            def step(self, action: Action):
                obs, ev = super().step(action)
                obs["extra"]["armed"] = False
                return obs, ev
        rep = smoke(ArmedFalseButFires)
        self.assertEqual(rep["probes"]["fire"]["status"], "pass")


class ReloadProbeTests(unittest.TestCase):
    def test_sequence_on_the_dummy(self) -> None:
        pr = smoke(DummyAdapter)["probes"]["reload"]
        self.assertEqual(pr["status"], "pass", pr)
        self.assertEqual(pr["shots_fired"], 1)
        self.assertEqual(pr["mag_before"], pr["mag_at_probe"] - 1)
        self.assertGreater(pr["mag_max_after"], pr["mag_before"])
        self.assertLess(pr["reserve_min_after"], pr["reserve_before"])

    def test_semi_automatic_fires_once_then_reloads(self) -> None:
        pr = smoke(SemiAuto)["probes"]["reload"]
        self.assertEqual(pr["shots_fired"], 1)
        self.assertEqual(pr["status"], "pass", pr)

    def test_game_refilled_magazine_is_full(self) -> None:
        rep = smoke(AutoRefill)
        pr = rep["probes"]["reload"]
        self.assertEqual(pr["status"], NOT_APPLICABLE, pr)
        self.assertEqual(pr["reason"], f"not applicable: {NA_MAG_FULL}")
        self.assertEqual(pr["mag_before"], pr["mag_at_probe"])
        self.assertEqual(rep["verdict"]["status"], "PASS", rep["verdict"])
        self.assertNotIn("probe reload: declared supported but failed", rep["verdict"]["warnings"])


if __name__ == "__main__":
    unittest.main()
