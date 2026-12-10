"""live_ic10.py: the irr chung live driver of round IC10 (irr_chung bug worker, 2026-12-10), a port of the archive CORE run loop
D:/wt/core-verify-arch/irr_chung/core_reflex/run.py main() (the path that recorded the spent irr chung streams), in the shape of the
Black Shades driver D:/wt/bugs-black_shades/bugs-work/bs10/live_bs10.py.

The frozen CORE bodies (coach, reflex_v3, random, imported unchanged from the archive) PLAY the game live as that run.py plays an
arm: same arm objects, PassHarness, play_episode, CoreMeter, RecordingEnv, the lane through oq_trial.isolation, the launch through
ufa.r1f.launch_f.make_env, the launch gate slot through core_reflex.run.wait_memory_floor, 1000 steps, no restart. Every episode is
a fresh game process (the adapter's reset relaunches). A harness failure (EpisodeCrashed) relaunches and retries the episode (at
most 3 attempts, as run.py); a game crash (process exit 0xC0000005) is a recorded game outcome that ends the episode (adapter
_crashed, reason game_crash) and is NOT retried (PLAN-LIVE-IC10 item 6). Differences from run.py, and nothing else:
  * --build patched: the launch config adds game_dir (a private copy of the CORE hook working copy whose my_irr_wrapper.dll is the
    IC10 build) and ufa_bugs (the armed list, [] for the disarmed twin); launch_f.check_launch_config runs with exactly those two
    keys taken out after checking they hold exactly those values. --build clean: the plan's launch config unchanged (the CORE
    clean pin: working copy D:/fps-slr/adapters/work/R61954/game, four files hash pinned).
  * the channel copy (install_channel): the raw reply key "bc" (cause numbers of armed causes whose gate passed at this step)
    goes into obs extra.ufa_chan ([] when absent), every leg; the raw key "ba" (the armed list the hook read from UFA_BUGS) is
    kept on the adapter at every reply and recorded per episode. Recorder only.
  * the lane: --lane A (TCP 46080..46089) or B (46090..46099), halves of the CORE lane 46080..46099; a patched lane B uses its own
    copy of the patched build (the adapter rewrites irr_chung.ini in the game folder at every launch).
  * build hashes: the four served files are hashed at every episode start and recorded; a patched DLL must equal --dll-sha.
usage: live_ic10.py --armed <ids|all|none> --bodies coach,reflex_v3,random --groups g1,.. --k 3 --launch-seed N --out <root>
                    [--build patched|clean] [--lane A|B] [--steps 1000] [--episodes 0] [--dll-sha <sha256>]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

GAME = "irr_chung"
DRIVER_VERSION = "live_ic10 (2026-12-10 r1)"
CLEAN_DIR = Path(r"D:\fps-slr\adapters\work\R61954\game")
PATCHED = {"A": Path(r"D:\fps-slr\bugs-2026-12\irr_chung\ic10\patched\A\game"),
           "B": Path(r"D:\fps-slr\bugs-2026-12\irr_chung\ic10\patched\B\game")}
CLEAN_PIN = {"irr_chung.exe": "7c07d657dbd50a374f70324bd8501c60aa12da7d96e4df90c811136bd90757ce",
             "my_irr_wrapper.dll": "ef28a2bf9c80cac5dc030fd17f1677e40f200175f5361487f819237f8d707e68",
             "my_irr_wrapper_orig.dll": "de01188f932b63a0c801a06ce142e73acc7665e1e8beab6d018202374d3173ff",
             "Irrlicht.dll": "1b575a6408e6357695116ede8b45478a021f01bc22cac82a6c5ecdeb74455b10"}
LANES = {"A": {"PORTS": (46080, 46090)}, "B": {"PORTS": (46090, 46100)}}
IDS = ["IC-R01", "IC-R02", "IC-R03", "IC-R04", "IC-R05", "IC-R06", "IC-R07", "IC-R08",
       "IC-P01", "IC-P02", "IC-P03", "IC-P04", "IC-P05", "IC-P06", "IC-P07", "IC-P08", "IC-P09", "IC-P10",
       "IC-RP01", "IC-RP02", "IC-RP03", "IC-RP04", "IC-RP05", "IC-RP06", "IC-RP07", "IC-RP08", "IC-RP09"]  # channel number = index + 1


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def served_hashes(d: Path) -> dict:
    return {n: sha(d / n) for n in CLEAN_PIN}


def install_channel() -> None:
    """Copy the raw "bc" list into obs extra.ufa_chan ([] when absent); keep the raw "ba" (armed list) on the adapter. Recorder only."""
    from ufa.adapters.irr_chung import adapter as A
    if getattr(A.IrrChungAdapter, "_ic10_chan", False):
        return
    orig = A.IrrChungAdapter._canon

    def _canon(self, r, events):
        obs = orig(self, r, events)
        bc = r.get("bc") if isinstance(r, dict) else None
        obs["extra"]["ufa_chan"] = [int(x) for x in bc] if isinstance(bc, list) else []
        ba = r.get("ba") if isinstance(r, dict) else None
        ba = [int(x) for x in ba] if isinstance(ba, list) else None
        if any(e.get("type") == "round_start" for e in events):
            self._ic10_ba_reset = ba
            self._ic10_ba_changes = 0
        elif ba != getattr(self, "_ic10_ba_reset", None):
            self._ic10_ba_changes = getattr(self, "_ic10_ba_changes", 0) + 1
        return obs
    A.IrrChungAdapter._canon = _canon
    A.IrrChungAdapter._ic10_chan = True


def make_env_ic10(L, P, aim_version, launch_seed, unit_dir, adapter, added):
    pc = {**dict(P.GAMES[GAME]["launch_config"]), **added}
    if not added:
        return L.make_env(GAME, aim_version, launch_seed, unit_dir, adapter=adapter)
    orig = L.check_launch_config

    def narrow(g, config, plan_config, unit_dir_):
        for k, v in added.items():
            if config.get(k) != v or plan_config.get(k) != v:
                raise L.LaunchRefused(f"{g}: armed launch config key {k} is {config.get(k)!r}, the checked value is {v!r}")
        return orig(g, {k: v for k, v in config.items() if k not in added},
                    {k: v for k, v in plan_config.items() if k not in added}, unit_dir_)
    L.check_launch_config = narrow
    try:
        return L.make_env(GAME, aim_version, launch_seed, unit_dir, adapter=adapter, plan_config=pc)
    finally:
        L.check_launch_config = orig


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--armed", required=True)
    ap.add_argument("--bodies", default="coach,reflex_v3,random")
    ap.add_argument("--groups", required=True)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--episodes", default="")
    ap.add_argument("--launch-seed", type=int, required=True)
    ap.add_argument("--steps", type=int, default=1000)
    ap.add_argument("--build", default="patched")
    ap.add_argument("--lane", default="A")
    ap.add_argument("--dll-sha", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="live")
    a = ap.parse_args(argv)

    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES":
            del os.environ[k]
    install_channel()
    patched = a.build == "patched"
    if a.build not in ("patched", "clean") or a.lane not in LANES:
        raise SystemExit(f"bad build {a.build!r} or lane {a.lane!r}")
    armed = [] if a.armed in ("", "none") else (list(IDS) if a.armed == "all" else [x for x in a.armed.split(",") if x])
    if armed and not patched:
        raise SystemExit("nothing can be armed on the clean build")
    for cid in armed:
        if cid not in IDS:
            raise SystemExit(f"unknown cause {cid}")
    want_ba = sorted(IDS.index(c) + 1 for c in armed) if armed else None
    if patched:
        gdir = PATCHED[a.lane]
        h = served_hashes(gdir)
        if not a.dll_sha or h["my_irr_wrapper.dll"] != a.dll_sha:
            raise SystemExit(f"patched dll {h['my_irr_wrapper.dll']} is not --dll-sha {a.dll_sha}")
        for n in ("irr_chung.exe", "my_irr_wrapper_orig.dll", "Irrlicht.dll"):
            if h[n] != CLEAN_PIN[n]:
                raise SystemExit(f"patched copy {n} {h[n]} is not the clean pin")
        added = {"game_dir": str(gdir), "ufa_bugs": list(armed)}
    else:
        if a.lane != "A":
            raise SystemExit("the clean working copy runs on lane A only (one shared irr_chung.ini)")
        gdir = CLEAN_DIR
        h = served_hashes(gdir)
        if h != CLEAN_PIN:
            raise SystemExit(f"the clean working copy hashes {h}, not the CORE clean pin")
        added = {}
    bodies = [b for b in a.bodies.split(",") if b]
    groups = [int(x) for x in a.groups.split(",") if x]
    eps = [int(x) for x in a.episodes.split(",") if x] if a.episodes else list(range(a.k))
    root = Path(a.out)
    root.mkdir(parents=True, exist_ok=True)
    tmp = r"D:\tmp-corereflex-games"
    os.makedirs(tmp, exist_ok=True)
    os.environ["TMP"] = os.environ["TEMP"] = tmp

    from core_reflex import games as G
    from core_reflex import arms as core_arms
    from core_reflex.run import _build_meter, wait_memory_floor
    from core_reflex.config_games import ALL_CONFIGS_V3
    from oq_trial import trialrun, isolation
    from oq_trial.arms_base import PassHarness
    from ufa.r1f import plan_f as P
    from ufa.r1f import launch_f as L
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.episode_f import EpisodeCrashed, play_episode
    from ufa.registry import load_adapter_class

    G.register_plan(GAME)
    lane = dict(LANES[a.lane])
    trialrun.LANE.clear()
    trialrun.LANE.update(lane)
    CoreMeter = _build_meter(ALL_CONFIGS_V3[GAME].units_per_m, float(getattr(ALL_CONFIGS_V3[GAME], "vel_scale", 1.0)),
                             log_look=hasattr(ALL_CONFIGS_V3[GAME], "own_ff_gain_yaw"))

    rc = 0
    for body in bodies:
        out = root / body
        out.mkdir(parents=True, exist_ok=True)
        logf = open(out / "run.log", "a", encoding="utf-8")

        def log(m, _f=logf):
            s = time.strftime("%H:%M:%S ") + m
            print(s, flush=True)
            _f.write(s + "\n")
            _f.flush()

        jl = out / "episodes.jsonl"
        done = set()
        if jl.exists():
            for ln in jl.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    r = json.loads(ln)
                    done.add((r["group"], r["episode"]))
        todo = [(g, k) for g in groups for k in eps if (g, k) not in done]
        log(f"{DRIVER_VERSION} body {body} armed {len(armed)} build {a.build} lane {a.lane} {lane} launch seed "
            f"{a.launch_seed}: {len(done)} done, {len(todo)} to do")
        if not todo:
            continue
        recf = out / "live.json"
        rec = json.loads(recf.read_text(encoding="utf-8")) if recf.exists() else {"launches": [], "relaunches": 0}
        rec.update(driver=DRIVER_VERSION, driver_sha256=sha(__file__), body=body, armed=armed, build=a.build,
                   game_dir=str(gdir), served=h, launch_seed=a.launch_seed, steps=a.steps, tag=a.tag, lane=a.lane)
        arm = core_arms.make_arm(body, a.launch_seed, GAME)
        arm.launch_seed = a.launch_seed
        rec["arm_class"] = type(arm).__name__
        st = {"env": None, "lrec": None, "meter": None, "adapter": None}

        def save(_rec=rec, _f=recf):
            _f.write_text(json.dumps(_rec, indent=1, default=str), encoding="utf-8")

        def close(_st=st, log=log):
            if _st["env"] is not None:
                try:
                    L.close_launch(_st["env"], _st["lrec"])
                except Exception as e:                                  # noqa: BLE001
                    log(f"close error {e!r}")
                _st["env"] = None

        def fresh(_st=st, _arm=arm, _out=out, _rec=rec, log=log, save=save, close=close):
            close()
            mem = wait_memory_floor(log, game=GAME)
            adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
            isolation.VALUES[(GAME, "core")] = dict(lane)
            res = isolation.apply(GAME, "core", adapter)
            t0 = time.time()
            env, lrec = make_env_ic10(L, P, _arm.aim_version, a.launch_seed, _out, adapter, added)
            _st.update(env=env, lrec=lrec, adapter=adapter)
            _arm.bind(env, env.capabilities())
            _rec["launches"].append({"n": lrec["n"], "at": time.strftime("%F %T"), "memory": mem, "adapter_resources": res,
                                     "launch_s": round(time.time() - t0, 1), "contract": lrec.get("contract"),
                                     "server_log": lrec.get("server_log"), "ba_at_launch": getattr(adapter, "_ic10_ba_reset", None)})
            save()
            log(f"launch {lrec['n']}: {res}; armed read back at launch {getattr(adapter, '_ic10_ba_reset', None)}")
            m = CoreMeter(RecordingEnv(env))
            m.arm = _arm
            _st["meter"] = m

        try:
            for g, k in todo:
                seed = P.episode_seed(g, k)
                for attempt in range(3):
                    if st["env"] is None:
                        fresh()
                    hh = served_hashes(gdir)
                    if hh != h:
                        raise SystemExit(f"served files changed: {hh} against {h}")
                    sp = out / "streams" / f"{body}_g{g}_e{k}.a{attempt}.jsonl.gz"
                    apth = out / "actions" / f"{body}_g{g}_e{k}.a{attempt}.jsonl"
                    try:
                        r = play_episode(st["meter"], arm, PassHarness(arm), GAME, f"ic10:{body}", g, k, seed, a.steps, sp, apth,
                                         "exploration", kill_own_game=lambda: None,
                                         meta_extra={"launch_seed": a.launch_seed, "attempt": attempt, "ufa_bugs": armed,
                                                     "build": a.build, "driver": DRIVER_VERSION})
                    except EpisodeCrashed as e:
                        log(f"g{g} e{k} attempt {attempt} crashed: {e}")
                        close()
                        rec["relaunches"] += 1
                        save()
                        continue
                    ad = st["adapter"]
                    ba = getattr(ad, "_ic10_ba_reset", None)
                    r.update(st["meter"].extra())
                    r.update(arm=body, armed_n=len(armed), attempt=attempt, build=a.build, stream_file=str(sp), lane=a.lane,
                             ba_reset=ba, ba_changes=getattr(ad, "_ic10_ba_changes", 0), served=hh,
                             arming_ok=(ba == want_ba and getattr(ad, "_ic10_ba_changes", 0) == 0))
                    st["meter"].flush(out / "core" / f"{body}_g{g}_e{k}.jsonl.gz")
                    with open(jl, "a", encoding="utf-8") as f:
                        f.write(json.dumps(r, default=str) + "\n")
                    log(f"g{g} e{k}: kills {r.get('kills')} steps {r.get('steps')} done {r.get('done_reason')} wall {r.get('wall_s')}s "
                        f"armed read back {'ok' if r['arming_ok'] else 'MISMATCH ' + str(ba)}")
                    if not r["arming_ok"]:
                        rc = 3
                    break
                else:
                    log(f"g{g} e{k}: gave up after 3 attempts")
                    rc = 2
        finally:
            close()
            rec["ended"] = time.strftime("%F %T")
            save()
    (root / f"live.finished.{'-'.join(bodies)}").write_text(f"rc={rc} {time.strftime('%F %T')}\n", encoding="utf-8")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
