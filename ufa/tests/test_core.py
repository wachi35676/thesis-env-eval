"""Unit tests for the UFA core. Run: python -m unittest discover -s ufa/tests -t .

Standard library only, except the UfaEnv test, which is skipped without gymnasium.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from ufa.base import (JsonLineChannel, ProcessGroup, RealTimeStepper, find_free_port,
                      validate_capabilities, win_to_wsl_path)
from ufa.contract import (ACTION_FIELDS, EVENT_TYPES, N_ACTIONS, STEP_S, Action, empty_obs,
                          make_event, validate_obs)
from ufa.humanlike import HumanLikeLayer, horizontal_fov, in_frustum
from ufa.adapters._dummy.adapter import DummyAdapter

REPO = Path(__file__).resolve().parents[2]


class ContractTests(unittest.TestCase):
    def test_n_actions(self) -> None:
        self.assertEqual(N_ACTIONS, 5 * 5 * 3 * 2 ** 7)          # 9600: aim added in contract 1.1

    def test_encode_decode_roundtrip_all(self) -> None:
        for i in range(N_ACTIONS):
            self.assertEqual(Action.decode(i).encode(), i)

    def test_roundtrip_random_and_dict(self) -> None:
        rng = random.Random(3)
        for _ in range(500):
            a = Action.random(rng)
            self.assertEqual(Action.decode(a.encode()), a)
            self.assertEqual(Action.from_dict(a.to_dict()), a)
        self.assertEqual(Action.noop().encode(), 0)
        self.assertEqual(Action.decode(N_ACTIONS - 1).to_dict(),
                         {k: n - 1 for k, n in ACTION_FIELDS.items()})

    def test_bad_actions_raise(self) -> None:
        with self.assertRaises(ValueError):
            Action(move=5)
        with self.assertRaises(ValueError):
            Action.decode(N_ACTIONS)
        with self.assertRaises(ValueError):
            Action.from_dict({"strafe": 1})

    def test_cadence(self) -> None:
        self.assertAlmostEqual(STEP_S, 0.13333, places=4)


class ValidatorTests(unittest.TestCase):
    def test_skeleton_valid(self) -> None:
        self.assertEqual(validate_obs(empty_obs()), [])

    def test_full_valid(self) -> None:
        o = empty_obs()
        o["actors"] = [{"id": 1, "kind": "bot", "team": 2, "pos": [1, 2, 0], "hp": 50.0,
                        "alive": True, "hostile": True, "los": None}]
        o["events"] = [make_event(t, 3) for t in EVENT_TYPES]
        self.assertEqual(validate_obs(o), [])

    def test_detects_problems(self) -> None:
        o = empty_obs()
        del o["self"]["fov_deg"]
        o["self"]["pos"] = [0, 0]
        o["self"]["yaw_deg"] = 270.0
        o["actors"] = [{"id": 1, "kind": "monster", "pos": [0, 0, 0], "alive": True}]
        o["events"] = [{"type": "explosion", "tick": 0}]
        o["episode"] = {"done": "no"}
        probs = " | ".join(validate_obs(o))
        for needle in ("fov_deg", "self.pos", "yaw_deg", "kind", "team", "explosion",
                       "missing key 'source'", "episode.done", "episode.reason"):
            self.assertIn(needle, probs)
        self.assertEqual(validate_obs([]), ["obs is not a dict"])

    def test_event_type_closed(self) -> None:
        with self.assertRaises(ValueError):
            make_event("teleport", 0)


class FakeAdapter(DummyAdapter):
    """Feeds scripted observations to the human-like layer."""

    def __init__(self, frames: list[dict], caps_fov: bool = True, caps_los: bool = True) -> None:
        super().__init__()
        self.frames, self.i, self.sent = frames, 0, []
        self.caps_fov, self.caps_los = caps_fov, caps_los

    def launch(self, seed, config=None) -> None:
        pass

    def reset(self, seed):
        self.i = 0
        return json.loads(json.dumps(self.frames[0]))

    def step(self, action):
        self.sent.append(action)
        self.i = min(self.i + 1, len(self.frames) - 1)
        o = json.loads(json.dumps(self.frames[self.i]))
        return o, o["events"]

    def capabilities(self):
        c = super().capabilities()
        c["humanlike"] = dict(c["humanlike"], fov_deg=self.caps_fov, los=self.caps_los,
                              eye_height=0.0, aspect=1.0, turn_deg=None)
        return c


def frame(actor_pos, los=True, yaw=0.0):
    o = empty_obs()
    o["self"].update(pos=[0.0, 0.0, 0.0], yaw_deg=yaw, pitch_deg=0.0, fov_deg=90.0, hp=100.0)
    o["actors"] = [{"id": 7, "kind": "bot", "team": 2, "pos": list(actor_pos), "hp": 10.0,
                    "alive": True, "hostile": True, "los": los}]
    return o


class HumanLikeTests(unittest.TestCase):
    def test_frustum(self) -> None:
        eye = (0.0, 0.0, 0.0)
        self.assertTrue(in_frustum(eye, 0, 0, 90, 1.0, (10, 0, 0)))
        self.assertFalse(in_frustum(eye, 0, 0, 90, 1.0, (-10, 0, 0)))      # behind
        self.assertTrue(in_frustum(eye, 0, 0, 90, 1.0, (10, 9.9, 0)))      # 44.7 deg left
        self.assertFalse(in_frustum(eye, 0, 0, 90, 1.0, (10, 10.2, 0)))    # beyond 45
        self.assertFalse(in_frustum(eye, 0, 0, 90, 1.0, (10, 0, 10.5)))    # above
        self.assertTrue(in_frustum(eye, 0, 45, 90, 1.0, (10, 0, 10.5)))    # pitched up: inside
        self.assertTrue(in_frustum(eye, 90, 0, 60, 1.0, (0, 10, 0)))       # yaw 90 looks +y
        # aspect widens the horizontal fov only
        self.assertAlmostEqual(horizontal_fov(90, 1.0), 90.0)
        self.assertGreater(horizontal_fov(75, 16 / 9), 100.0)
        self.assertTrue(in_frustum(eye, 0, 0, 60, 16 / 9, (10, 8, 0)))
        self.assertFalse(in_frustum(eye, 0, 0, 60, 1.0, (10, 8, 0)))

    def test_two_step_delay_and_occlusion(self) -> None:
        frames = [frame((-10, 0, 0))] + [frame((10, 0, 0))] * 4 + [frame((10, 0, 0), los=False)] \
            + [frame((10, 0, 0))] * 3
        hl = HumanLikeLayer(FakeAdapter(frames))
        hl.launch(1)
        o = hl.reset(1)
        self.assertEqual(o["perceived"], [])                     # behind the player
        counts = []
        for _ in range(8):
            o, _ = hl.step(Action.noop())
            counts.append(len(o["perceived"]))
        # appears at step 1: perceived from step 3 (delay 2); occluded at step 5: gone at once;
        # reappears at step 6: perceived again only from step 8.
        self.assertEqual(counts, [0, 0, 1, 1, 0, 0, 0, 1])
        self.assertEqual(len(o["actors"]), 1)                    # authoritative list untouched

    def test_unsupported(self) -> None:
        hl = HumanLikeLayer(FakeAdapter([frame((10, 0, 0))], caps_los=False))
        hl.launch(1)
        self.assertFalse(hl.supported)
        o = hl.reset(1)
        self.assertIsNone(o["perceived"])
        self.assertFalse(o["humanlike"]["supported"])
        with self.assertRaises(RuntimeError):
            HumanLikeLayer(FakeAdapter([frame((1, 0, 0))], caps_fov=False), strict=True).launch(1)

    def test_turn_cap(self) -> None:
        fa = FakeAdapter([frame((10, 0, 0))])
        hl = HumanLikeLayer(fa)
        hl.launch(1)
        self.assertAlmostEqual(hl.max_turn_deg_step, 400 / 7.5)
        a = Action(turn=4)
        self.assertEqual(hl.cap_action(a), a)                    # 27.5 deg is under 53.33
        hl._turn_deg = {"slow": 20.0, "fast": 80.0}             # a game that turns too fast
        self.assertEqual(hl.cap_action(Action(turn=3)).turn, 1)
        self.assertEqual(hl.cap_action(Action(turn=4)).turn, 2)
        hl._turn_deg = {"slow": 60.0, "fast": 120.0}
        self.assertEqual(hl.cap_action(Action(turn=4)).turn, 0)
        # realised-yaw monitor counts a jump larger than the cap
        frames = [frame((10, 0, 0), yaw=0.0), frame((10, 0, 0), yaw=90.0)]
        hl2 = HumanLikeLayer(FakeAdapter(frames))
        hl2.launch(1)
        hl2.reset(1)
        hl2.step(Action.noop())
        self.assertEqual(hl2.counters["yaw_violations"], 1)


class HelperTests(unittest.TestCase):
    def test_free_port_and_channel(self) -> None:
        port = find_free_port(47100, 47200)
        import threading
        box = {}
        t = threading.Thread(target=lambda: box.setdefault("srv", JsonLineChannel.serve(port, accept_timeout=5)))
        t.start()
        cli = JsonLineChannel.connect("127.0.0.1", port, timeout=5)
        t.join(5)
        srv = box["srv"]
        cli.send({"a": 1})
        self.assertEqual(srv.recv(timeout=2), {"a": 1})
        srv.send({"b": [1, 2]})
        self.assertEqual(cli.recv(timeout=2), {"b": [1, 2]})
        with self.assertRaises(TimeoutError):
            cli.recv(timeout=0.2)
        cli.close()
        srv.close()

    def test_process_group_kills_own_pid(self) -> None:
        pg = ProcessGroup()
        p = pg.start([sys.executable, "-c", "import time; time.sleep(60)"])
        self.assertIn(p.pid, pg.alive())
        pg.close()
        self.assertIsNotNone(p.poll())
        self.assertEqual(pg.alive(), [])
        pg.close()                                               # idempotent

    def test_realtime_stepper(self) -> None:
        clock = [0.0]
        st = RealTimeStepper(clock=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        st.start()
        for _ in range(5):
            clock[0] += 0.05                                     # work shorter than a step
            self.assertEqual(st.wait(), 0.0)
        self.assertAlmostEqual(clock[0], 5 * STEP_S, places=6)
        clock[0] += 0.5                                          # a stall
        self.assertGreater(st.wait(), STEP_S)
        self.assertEqual(st.stats()["overruns"], 1)

    def test_xvfb_in_wsl(self) -> None:
        """Xvfb + a WSL process: started, screenshotted, and killed by PID (skipped without WSL)."""
        import shutil
        from ufa.base import IS_WINDOWS, Xvfb, run_wsl
        if (IS_WINDOWS and not shutil.which("wsl.exe")) or (not IS_WINDOWS and not shutil.which("Xvfb")):
            self.skipTest("no WSL / Xvfb")
        try:
            if "ok" not in run_wsl("command -v Xvfb >/dev/null && command -v xclock >/dev/null && echo ok",
                                   timeout=30).stdout:
                self.skipTest("Xvfb or xclock not installed in WSL")
        except Exception as e:
            self.skipTest(f"WSL unavailable: {e}")
        pg = ProcessGroup()
        try:
            x = Xvfb(199, pg, width=200, height=150)
            x.start()
            pg.start(["xclock"], wsl=True, env=x.env())
            time.sleep(1.0)
            with tempfile.TemporaryDirectory() as td:
                png = Path(td) / "shot.png"
                self.assertTrue(x.screenshot(png))
                self.assertTrue(png.read_bytes().startswith(b"\x89PNG"))
            self.assertTrue(all(e.get("linux_pid") for e in pg._entries) or not IS_WINDOWS)
        finally:
            pg.close()
        left = run_wsl("ps -eo args | grep -E '^(Xvfb :199|xclock)' | grep -v grep || echo none").stdout
        self.assertIn("none", left)

    def test_wsl_path(self) -> None:
        self.assertEqual(win_to_wsl_path(r"C:\Users\x\a b.png"), "/mnt/c/Users/x/a b.png")
        self.assertEqual(win_to_wsl_path("/tmp/x.png"), "/tmp/x.png")

    def test_dummy_capabilities_valid(self) -> None:
        self.assertEqual(validate_capabilities(DummyAdapter().capabilities()), [])


class DummySmokeTests(unittest.TestCase):
    def test_inproc_episode_valid(self) -> None:
        with DummyAdapter() as ad:
            ad.launch(1, {"transport": "inproc"})
            obs = ad.reset(1)
            self.assertEqual(validate_obs(obs), [])
            rng = random.Random(0)
            for _ in range(300):
                obs, ev = ad.step(Action.random(rng))
                self.assertEqual(validate_obs(obs), [], validate_obs(obs))

    def test_full_smoke_cli(self) -> None:
        """The exact per-game command, on the dummy over TCP, under 30 s."""
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "smoke.json"
            t0 = time.monotonic()
            r = subprocess.run([sys.executable, "-m", "ufa.smoke", "ufa/adapters/_dummy/adapter.py",
                                "--out", str(out), "--episodes", "3", "--steps", "600", "--seed", "1"],
                               cwd=REPO, capture_output=True, text=True, timeout=120)
            dt = time.monotonic() - t0
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertLess(dt, 30.0)
            rep = json.loads(out.read_text(encoding="utf-8"))
            v = rep["verdict"]
            self.assertEqual(v["status"], "PASS")
            self.assertTrue(v["schema_valid"])
            self.assertTrue(v["deterministic"])
            self.assertEqual(set(v["probes"].values()), {"pass"})
            self.assertIn("weapon_fired", v["events_seen"])
            self.assertTrue((Path(td) / "screenshot.png").read_bytes().startswith(b"\x89PNG"))
            self.assertEqual(rep["phases"]["close"]["status"], "ok")

    def test_humanlike_smoke_inproc(self) -> None:
        from ufa.smoke import run_smoke
        rep = run_smoke(DummyAdapter, episodes=1, steps=200, det_steps=50,
                        config={"transport": "inproc"}, humanlike=True, timeout_s=60)
        self.assertEqual(rep["verdict"]["status"], "PASS", rep["verdict"])
        self.assertTrue(rep["humanlike"]["supported"])
        self.assertEqual(rep["humanlike"]["yaw_violations"], 0)

    def test_timeout_never_hangs(self) -> None:
        from ufa.smoke import run_smoke

        class Hang(DummyAdapter):
            def reset(self, seed):
                time.sleep(30)
                return super().reset(seed)
        t0 = time.monotonic()
        rep = run_smoke(Hang, episodes=1, steps=10, config={"transport": "inproc"}, timeout_s=1.0)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(rep["verdict"]["status"], "FAIL")
        self.assertTrue(rep["timed_out"])


class RegistryTests(unittest.TestCase):
    def test_discover_and_load(self) -> None:
        from ufa.registry import discover, load_adapter_class
        slugs = {r["slug"] for r in discover()}
        self.assertIn("_dummy", slugs)
        self.assertIn("openfire", slugs)
        for spec in ("_dummy", "ufa.adapters._dummy.adapter", "ufa/adapters/_dummy/adapter.py",
                     "ufa.adapters._dummy.adapter:DummyAdapter"):
            self.assertIs(load_adapter_class(spec), DummyAdapter, spec)


class EnvTests(unittest.TestCase):
    def test_ufa_env(self) -> None:
        try:
            import gymnasium  # noqa: F401
            import numpy as np
        except ImportError:
            self.skipTest("gymnasium/numpy not installed")
        from ufa.env import OBS_DIM, UfaEnv
        env = UfaEnv(DummyAdapter(), config={"transport": "inproc"}, max_steps=50)
        try:
            x, info = env.reset(seed=3)
            self.assertEqual(x.shape, (OBS_DIM,))
            self.assertIn("obs", info)
            self.assertTrue(env.observation_space.contains(x))
            n = 0
            while True:
                x, r, term, trunc, info = env.step(env.action_space.sample())
                n += 1
                self.assertTrue(np.isfinite(x).all())
                if term or trunc:
                    break
            self.assertEqual(n, 50)
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
