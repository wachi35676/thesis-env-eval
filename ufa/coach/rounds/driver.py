"""The coach v3 round driver (ROUNDS-REGISTRATION.md section 17, as committed in 235d8688).

    python -m ufa.coach.rounds.driver plan          --round 0
    python -m ufa.coach.rounds.driver verify-seeds  --round 0
    python -m ufa.coach.rounds.driver name          --round 0
    python -m ufa.coach.rounds.driver pins          --round 0
    python -m ufa.coach.rounds.driver run           --round 0 --game alien_arena
    python -m ufa.coach.rounds.driver report        --round 0
    python -m ufa.coach.rounds.driver status        --round 0
    python -m ufa.coach.rounds.driver dry-run       --round 0
    python -m ufa.coach.rounds.driver replay-proof  --from-round 0 --games ...

Only ``run`` starts a game. Every other command starts no game process, so the OpenFire first
look gate (which counts ``ufa.coach.rounds`` with ``run`` as a game job) tells them apart by the
subcommand.

What it never does (section 17.1). It edits and monkey patches no pinned file. It calls
``acceptance.run_episode`` unchanged and never ``acceptance.run_game``. It imports nothing from
``ufa.bugs`` itself and opens no file under a bugs folder: the launch settings of every game come
only from ``docs/fps-expansion/coach-v3/LAUNCH-SETTINGS.json``, written by the non blind auditor and
pinned by hash in the plan, and the adapter census pins from ``rounds/ADAPTER-PINS.json``. It arms
nothing, removes nothing from a config itself and refuses a config with a bug or oracle key. It
commits nothing and writes nothing inside a game tree or an adapter folder. It never decides a
rerun from an episode's numbers.

One fact the brief did not foresee. ``ufa.coach.acceptance`` (pinned) imports ``ufa.bugs.stream``
for two file name helpers, which loads the ``ufa.bugs`` package and the five modules its
``__init__`` names. That set is fixed (``BUGS_MODULES_VIA_ACCEPTANCE``), no further ``ufa.bugs``
module is ever loaded, and ``check_bugs_modules`` proves it after every launch.

Line ends. The repository has ``core.autocrlf=true`` and no ``.gitattributes``, so a pinned file may
be checked out with CRLF or LF. Every pin comparison of a text file is made on the content with CRLF
turned to LF, the pin may be the LF or the CRLF hash of that content, and the raw and the
normalised hash are both recorded.
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import gzip
import importlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Mapping

from . import hashing as H
from . import seeds as S
from .games import (GAMES, MEASURED, NEEDS_SCREEN, ONE_LAUNCH_PER_EPISODE, RUNS_ALONE, TRIGGER15, cheapest_first,
                    timing_class,
                    development_refusal)

REPO = H.REPO
DOCS = REPO / "docs" / "fps-expansion" / "coach-v3"
REGISTRATION = DOCS / "ROUNDS-REGISTRATION.md"
SEED_LEDGER = DOCS / "SEED-LEDGER.md"
LAUNCH_SETTINGS = DOCS / "LAUNCH-SETTINGS.json"
#: The auditor's file as handed over on 2026-11-14 (LAUNCH-SETTINGS-NOTE.md). plan and name refuse another.
#: Section 25. The merged file of 2026-11-14 (the three waiting games joined). The handed over file was
#: 304dd16a651b6840dc2a8a8fa130c0cd4b35c45127c09aaafc3d12d9a69e9fec.
#: Section 32 item 3. ex_astris set to waits, because our own first smoke overwrote two recorded files of its
#: hook only root. The file of section 25 was c325e89d6d799f29a6db3a6f83aff5e35c75c551476d9da826d300421147e743.
#: Orchestrator ruling of 2026-11-17 (EX-ASTRIS-HOOK-ROOT-REBUILD-2026-11-17.md): the auditor rebuilt ex_astris's hook
#: only root from the pristine source; it is re-recorded as 809881dc (67746de2 superseded), its run/map.bmp and
#: run/map.pvs listed as runtime written files under rule H34 (2), and its waits lifted. The file of section 32 item 3
#: was ca0060739768022f0f74b133292823fa09a69cdf690b3ea7dda5067cdac83912.
#: Orchestrator ruling of 2026-11-17 (round 38, option a): ex_astris's tree record is the driver rule hash ef86a504
#: (runtime files of H34 (2) skipped, 1,172 files, confirmed by the auditor), with the whole tree 809881dc kept beside
#: it. The file of the rebuild change was 076babb59e64cb6f04f612714aefd054eda0404489d4e75dfd95046e51bcd221.
LAUNCH_SETTINGS_SHA256 = "c71aaa751677e248008d72dc7b96cd371edb7a976f8ab9e5e9992abbd809204d"
DECISION_LOG = REPO / "docs" / "fps-expansion" / "DECISION-LOG.md"
#: Kinds a launch key may have (the auditor's names and the registration's first sorting).
OK_KINDS = {"game_setting", "machine", "capability_claim", "build_path", "setting", "path"}
#: Only these markers refuse a tree (guarded patch blocks). The guard list name alone is reported.
REFUSE_MARKERS = ("UFA-BUG ", "UFA-SAB ")
ROUNDS_DOCS = DOCS / "rounds"
ADAPTER_PINS = ROUNDS_DOCS / "ADAPTER-PINS.json"
REGISTRATION_COMMIT = "235d86889709d7dd4e68c1c6bb7490b9d0484fb1"
#: Section 7 rule 1. No launch config and no stream field name may be one of these.
ORACLE_KEYS = ("bugs_obs", "bug_obs", "ufa_bugs", "bugs_bits", "bugs_masks", "bug_numbers")
OUT_ROOT = Path(os.environ.get("UFA_ROUNDS_OUT", "D:/fps-slr/coach-v3"))
ADAPTERS = REPO / "ufa" / "adapters"
FPS_SLR = Path("D:/fps-slr")
MARKERS = (b"UFA-BUG ", b"UFA-SAB ", b"UFA_BUGS")
#: Section 32 item 5. The markers a tree outside the named roots may not hold, as bare strings, so that a
#: marker followed by a colon, a line end or nothing is found too.
OUTSIDE_MARKERS = (b"UFA-BUG", b"UFA-SAB", b"UFA_BUGS")

STEP_CAP = 1000
EPISODES = 3
RANDOM_REF = "ufa.coach.coach:RandomBody"
COACH_V2_REF = "ufa.coach.coach_v2:GenericCoachV2"

#: Section 10. Each value may be the hash of the LF or of the CRLF form of the file (see the
#: module note and REGISTRATION-COMMIT-HASHES.md). A difference of content is refused.
REGISTERED_PINS = {
    "ufa/coach/acceptance_rules.json": "9b274e2fe488c86f955ca73a101a6b9631968e677ce03f2c4e6710b1557af8ac",
    "ufa/coach/acceptance_rules_v3.json": "2094f8ddd11b7af518b0e79f7a8cb122833d3bfd78542da4d9ef06848aaf2a16",
    "ufa/coach/acceptance.py": "91ff34e062cedc45654dd18b2427af1b57f0ba73eb336a1f39f5c4d13d2c017a",
    "ufa/coach/acceptance_v2.py": "471533c2acae57c1721e4a53697c55cb43c4a58f43c1e33114012e92f5694522",
    "ufa/coach/coach_v2.py": "2bb9c4fc1e4ad8001151cfe19cf5d0144703ba10c9c20621835c5724b01c99dd",
    "ufa/coach/coach.py": "94008cfbeba556b79b769c599fcf4d23f884722ba9a302a440bb8bab22fdb81d",
    "ufa/humanlike.py": "2fd97117df9058139a2d8d1765302f349e51ef2bbefb682defc99d85a3bd96c5",
    "ufa/humanlike_v1_1.py": "f27433bf4fe425074c12b0a464d47d5113eaf7384f880a6c22324424fee47ac1",
    "ufa/aim.py": "4db29cf7e8b6b8580742976fd40a839711dfbbc752346033283e2e3a86ed4390",
    "docs/fps-expansion/coach-review-2026-11-14/SYNTHESIS.md":
        "bfeb952e8412d8fc9ce5406533381dfa28efff0bd31945f950b4ab3ef2885914",
    "docs/fps-expansion/coach-v3/PLAN-REVIEW-2026-11-14.md":
        "91f9a0c36d0a38aebe9c9a7c7a736ffa347df2790e435d92ef02c965cbb300e7",
}
#: Section 10, recorded as state only. In the Round 0 worktree these files do not exist at all.
STATE_ONLY = ["ufa/adapter_fixes.py", "ufa/coach/walkable_denominators_v3.json", "ufa/coach/coach_v3.py",
              "ufa/coach/acceptance_v3.py"]
#: Closure N4. The measurement path. A change of one of these with a recorded cell makes the game VOID.
DRIVER_FILES = ["ufa/coach/rounds/__init__.py", "ufa/coach/rounds/games.py", "ufa/coach/rounds/seeds.py",
                "ufa/coach/rounds/hashing.py", "ufa/coach/rounds/driver.py",
                # Round 2 (branch round2-open): the Round 2 path is on the measurement path too
                "ufa/coach/rounds/round2.py",
                # the alignment probe holds the student's pass mark, so the review gate covers it (section 26 P2-BJ)
                "ufa/coach/rounds/probe.py",
                # the outing is a registered diagnostic run of the driver (review P1-1 of round2-open)
                "ufa/coach/rounds/outing.py"]
#: Closure N4. Hashed at every launch and reported when they differ from the pin sheet, never VOID.
REPORTED_CODE = ["ufa/coach/rounds/extract.py", "ufa/coach/rounds/supervisor.py", "ufa/coach/rounds/report.py",
                 "ufa/coach/rounds/diagnostics.py", "ufa/tests/test_rounds.py", "ufa/tests/test_rounds_tools.py"]
#: The registered documents, hashed and reported, never VOID (they are not on the measurement path).
DOC_PIN_KEYS = ["docs/fps-expansion/coach-review-2026-11-14/SYNTHESIS.md",
                "docs/fps-expansion/coach-v3/PLAN-REVIEW-2026-11-14.md"]
EVALUATOR_FILES = ["ufa/coach/rounds/evaluate3.py"]
#: Review P1-2 of round2-open. From Round 2 on, everything that plays or grades is a VOID pin: a change of one of
#: these with a recorded cell voids the game. Taken after every planned edit (the comment only adapter change and
#: the re-pinned condition hashes of handicap_conditions land before the pin sheet is written).
ROUND2_PINNED = ["ufa/contract.py", "ufa/nav/__init__.py", "ufa/nav/wiring.py",   # review P2-A
                 "ufa/coach/coach_v3.py", "ufa/coach/acceptance_v4.py", "ufa/coach/meter_v4.py",
                 "ufa/coach/held_fixes.py", "ufa/coach/handicap_conditions.py", "ufa/coach/acceptance_rules_v4.json",
                 "ufa/adapter_fixes.py", "ufa/coach/denominators_r2.py", "ufa/coach/denominator_freeze_r2.json",
                 "ufa/coach/reader_list_r2.json", "ufa/coach/walkable_denominators_v3.json",
                 "ufa/nav/denominators.py", "ufa/nav/graph.py", "ufa/nav/readers.py", "ufa/nav/source.py",
                 "ufa/nav/specs.py", "ufa/nav/fam_boxes.py", "ufa/nav/fam_bsp29.py", "ufa/nav/fam_code_graph.py",
                 "ufa/nav/fam_frogbot.py", "ufa/nav/fam_godot.py", "ufa/nav/fam_tiles.py",
                 # review P1-C: the probe results, pinned when they exist (absent means no game has a passed probe)
                 "docs/fps-expansion/coach-v3/rounds/round2/PROBES.json",
                 # review P1-I: the registered fix switch table
                 "docs/fps-expansion/coach-v3/rounds/round2/FIX-SWITCHES.json"]


def pinned_files(rnd: int) -> list[str]:
    """The measurement path of a round: the registered pins, the driver, the evaluator, the bugs modules the
    acceptance module loads and, from Round 2 on, ROUND2_PINNED."""
    files = [f for f in REGISTERED_PINS if f not in DOC_PIN_KEYS] + DRIVER_FILES + EVALUATOR_FILES + BUGS_MODULE_FILES
    from . import outing as O                    # the S3 check puts the fighter's file on its measurement path
    return files + (ROUND2_PINNED if rnd >= 2 else []) + O.check_pinned(rnd)

ROUNDS = {
    0: {"layer": "1.0", "coach": COACH_V2_REF, "coach_file": "ufa/coach/coach_v2.py", "games": "all 59"},
    1: {"layer": "1.1", "coach": COACH_V2_REF, "coach_file": "ufa/coach/coach_v2.py",
        "games": "the 15 trigger fault games"},
    # Round 2 (draft section 35 revision, 2026-11-15): Round 1 is not run, coach_v3, layer 1.1, all 59 games
    2: {"layer": "1.1", "coach": "ufa.coach.coach_v3:GenericCoachV3", "coach_file": "ufa/coach/coach_v3.py",
        "games": "all 59; the held out group is released, parked games get no development pass"},
    # the closed loop outings of coach_v3, a series of pairs (ruling on P1-B): round 20 + 2k on offset 970 + 2k
    # with its crash reproduction round 21 + 2k on 971 + 2k, for k = 0 to 14
    **{20 + 2 * k: {"layer": "1.1", "coach": "ufa.coach.rounds.outing:TimedCoachV3",
                    "coach_file": "ufa/coach/coach_v3.py",
                    "games": "the 51 games that are not parked, two episodes, faults only"} for k in range(15)},
    **{21 + 2 * k: {"layer": "1.1", "coach": "ufa.coach.rounds.outing:TimedCoachV3",
                    "coach_file": "ufa/coach/coach_v3.py",
                    "games": "only the games named for crash reproduction"} for k in range(15)},
    # the alignment probes of Round 2 (R2D section 8, ruling B5; navigation amendment of 2026-11-17): round 50 on
    # offset 930, one walk per applicable game of the frozen reader list; round 51 on 931, walks cut by the game only
    50: {"layer": "1.1", "coach": "ufa.coach.rounds.probe:RoundProbeBody", "coach_file": "ufa/coach/rounds/probe.py",
         "games": "the applicable games of the frozen reader list, one walk each, no coach"},
    51: {"layer": "1.1", "coach": "ufa.coach.rounds.probe:RoundProbeBody", "coach_file": "ufa/coach/rounds/probe.py",
         "games": "not used (ruling of 2026-11-17, the repeats moved to round 53)"},
    # after the round 50 incident (orchestrator ruling of 2026-11-17): round 52 on 932, the ten games round 50 did not
    # judge, one walk each under the same rule; round 53 on 933, the repeats of walks cut in round 50 or 52
    52: {"layer": "1.1", "coach": "ufa.coach.rounds.probe:RoundProbeBody", "coach_file": "ufa/coach/rounds/probe.py",
         "games": "the ten games round 50 did not judge, one walk each, no coach"},
    53: {"layer": "1.1", "coach": "ufa.coach.rounds.probe:RoundProbeBody", "coach_file": "ufa/coach/rounds/probe.py",
         "games": "only the games whose walk in round 50 or 52 was cut by the game"},
}
#: ``import ufa.coach.acceptance`` loads exactly these ufa.bugs modules (via ufa.bugs.stream).
BUGS_MODULES_VIA_ACCEPTANCE = frozenset({"ufa.bugs", "ufa.bugs.gates", "ufa.bugs.oracles", "ufa.bugs.params",
                                         "ufa.bugs.spec", "ufa.bugs.stream"})
#: Ruling 2 of 2026-11-14 (the amendment appended to the registration). The source files of those six
#: modules are hashed in the pin sheet, so a change to any of them stops a game like any other pin.
BUGS_MODULE_FILES = ["ufa/bugs/__init__.py", "ufa/bugs/gates.py", "ufa/bugs/oracles.py", "ufa/bugs/params.py",
                     "ufa/bugs/spec.py", "ufa/bugs/stream.py"]

EXIT_OK, EXIT_REFUSED, EXIT_PIN, EXIT_MEMORY, EXIT_STOPPED, EXIT_DEFECT, EXIT_BUSY = 0, 2, 3, 4, 5, 6, 7
#: Section 24.6. A game failed at launch before any step was answered (the circuit breaker counts these).
EXIT_LAUNCH = 8


class Refused(SystemExit):
    def __init__(self, msg: str, code: int = EXIT_REFUSED) -> None:
        super().__init__(code)
        self.msg = msg

    def __str__(self) -> str:
        return self.msg


class MemoryRefusal(RuntimeError):
    pass


class StopRequested(Exception):
    pass


def now() -> str:
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=5))).isoformat(timespec="seconds")


def rel(p: str | Path) -> str:
    try:
        return Path(p).resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(p).replace("\\", "/")


def write_json_atomic(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ====================================================================== line end aware hashes
def text_hashes(path: Path) -> dict[str, Any] | None:
    """raw, LF and CRLF hashes of a text file's content (CRLF turned to LF first)."""
    if not path.exists():
        return None
    raw = path.read_bytes()
    lf = raw.replace(b"\r\n", b"\n")
    return {"raw": H.sha256_bytes(raw), "lf": H.sha256_bytes(lf), "crlf": H.sha256_bytes(lf.replace(b"\n", b"\r\n"))}


def pin_matches(h: Mapping[str, Any] | None, pin: str | None) -> bool:
    return bool(h) and pin is not None and pin in (h["lf"], h["crlf"])


def norm_sha(relpath: str, root: Path = REPO) -> str | None:
    """The normalised (LF) hash, the value every pin comparison uses."""
    h = text_hashes(root / relpath)
    return None if h is None else h["lf"]


def round_docs(rnd: int) -> Path:
    return ROUNDS_DOCS / f"round{rnd}"


def plan_path(rnd: int) -> Path:
    return round_docs(rnd) / "plan.json"


def pinsheet_path(rnd: int) -> Path:
    return round_docs(rnd) / "PIN-SHEET.json"


def predictions_path(rnd: int) -> Path:
    return round_docs(rnd) / "PREDICTIONS.json"


def verification_path(rnd: int) -> Path:
    return round_docs(rnd) / "SEED-VERIFICATION.json"


def out_dir(rnd: int, game: str | None = None, root: Path | None = None) -> Path:
    d = (root or OUT_ROOT) / f"round{rnd}"
    return d / game if game else d


# ====================================================================== launch settings
def load_settings(path: Path | None = None) -> dict[str, Any]:
    p = path or LAUNCH_SETTINGS
    if not p.exists():
        raise Refused(f"no launch settings file {rel(p)} (written by the non blind auditor, section 4)")
    return json.loads(p.read_text(encoding="utf-8"))


def settings_problems(path: Path | None = None) -> list[str]:
    """The settings file must be the one handed over (its sha256, raw or with LF line ends)."""
    h = text_hashes(path or LAUNCH_SETTINGS)
    if h is None:
        return [f"{rel(path or LAUNCH_SETTINGS)} does not exist"]
    if LAUNCH_SETTINGS_SHA256 not in (h["raw"], h["lf"], h["crlf"]):
        return [f"{rel(path or LAUNCH_SETTINGS)} hashes {h['raw']}, the handed over file is {LAUNCH_SETTINGS_SHA256}"]
    return []


REPO_TOKEN = "repo:"


def repo_token(root: str) -> str:
    """Section 25. A root inside this repository (the main working tree or any worktree of it) is kept
    as ``repo:<relative path>``, so the plan is the same in every tree and the file hashed is the one the
    tree in use actually serves. Any other root is spelled by ``H.canon``."""
    c = H.canon(root)
    for base in {H.canon(main_repo()), H.canon(REPO)}:
        if c.lower().startswith(base.lower() + "/"):
            return REPO_TOKEN + c[len(base) + 1:]
    return c


def resolve(path: str) -> str:
    return str(REPO / path[len(REPO_TOKEN):]) if str(path).startswith(REPO_TOKEN) else path


def settings_row(settings: Mapping[str, Any], game: str) -> dict[str, Any] | None:
    """One game's row of LAUNCH-SETTINGS.json (LAUNCH-SETTINGS-NOTE.md) in the driver's own terms.
    It also reads the simpler test form (``hook_only_tree`` or ``hook_only_trees``, ``waits``)."""
    g = (settings.get("games") or {}).get(game)
    if g is None:
        return None
    trees = []
    for t in (g.get("hook_tree") or {}).get("trees") or []:
        row = {"label": "hook only root", "path": repo_token(t["root"]), "recorded_sha256": t.get("sha256"),
               "recorded_kind": t.get("kind"), "recorded_files": t.get("files"), "exists_on_record": t.get("exists")}
        if t.get("lf_sha256"):
            row["recorded_lf_sha256"] = t["lf_sha256"]
        trees.append(row)
    if isinstance(g.get("hook_only_tree"), str):
        trees.append({"label": "hook only tree", "path": H.canon(g["hook_only_tree"])})
    for t in g.get("hook_only_trees") or []:
        p = t if isinstance(t, str) else t.get("path")
        if p:
            trees.append({"label": "hook only tree", "path": H.canon(p),
                          "recorded_sha256": t.get("sha256") if isinstance(t, dict) else None})
    waits = list(g.get("waits") or []) + list(g.get("wait_reasons") or [])
    for t in (g.get("hook_tree") or {}).get("trees") or []:
        if t.get("only_top_level_entries"):
            waits.append(f"the recorded hash of {t['root']} covers only the entries {t['only_top_level_entries']}, "
                         "so the driver's whole root hash cannot reproduce it")
    st = str(g.get("status") or "ready").lower()
    if st != "ready":
        waits.append(f"the auditor's status is {g.get('status')!r}")
    if "census_build_config_reproduced" in g and g["census_build_config_reproduced"] is not True:
        waits.append("census_build_config_reproduced is not true")
    cs = g.get("census_settings") or {}
    ht = g.get("hook_tree") or {}
    return {"launch_config": dict(g.get("launch_config") or {}), "trees": trees,
            "key_kinds": dict(g.get("key_kinds") or {}),
            "map": cs.get("map", g.get("map")), "opponents": cs.get("opponents", g.get("opponents")),
            "mode": cs.get("mode", g.get("mode")), "map_check_on_record": g.get("map_check"),
            "removed_key_count": g.get("removed_key_count"), "machine_keys": g.get("machine_keys") or [],
            "tree_source": {k: ht.get(k) for k in ("source", "build_paths", "shared_with_patched_build", "location")},
            "census_build_config_sha256": g.get("census_build_config_sha256"),
            "runtime_files": list(g.get("runtime_files") or []), "waits": waits}


def config_problems(cfg: Mapping[str, Any], kinds: Mapping[str, str] | None = None) -> list[str]:
    """Section 17.4 step 5 and test 14. A config may not hold adapter_fixes, an armed list, an
    oracle observation key, or a key whose kind is not a game setting, machine or path key."""
    bad = []
    for k in cfg:
        if k == "adapter_fixes":
            bad.append("the config holds adapter_fixes")
        elif k in ORACLE_KEYS:
            bad.append(f"the config holds the bug or oracle observation key {k}")
        elif kinds is not None and kinds and kinds.get(k) not in OK_KINDS:
            bad.append(f"the config key {k} has kind {kinds.get(k)!r}, which is not a confirmed kind")
    return bad


def load_adapter_pins(path: Path = ADAPTER_PINS) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"games": {}}


# ====================================================================== plan
def make_plan(rnd: int, *, extra_games: list[str] | None = None, settings: Mapping[str, Any] | None = None,
              settings_path: Path | None = None, adapter_pins: Mapping[str, Any] | None = None,
              bodies: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if 20 <= rnd < 54:                         # the outing series, and the alignment probes 50 to 53
        from . import outing as O
        return O.make_outing_plan(rnd, extra_games)
    if rnd == 2:
        # Round 2 carries its own plan builder (round2.make_plan_r2), with timing classes and run alone marks
        return _round2().make_plan_r2(settings=settings, settings_path=settings_path, adapter_pins=adapter_pins)
    if rnd not in ROUNDS:
        raise Refused(f"round {rnd} has no plan in this registration (Rounds 2 and 3 carry their own)")
    R = ROUNDS[rnd]
    sp = settings_path or LAUNCH_SETTINGS
    if settings is None:
        bad = settings_problems(sp)
        if bad:
            raise Refused("plan refused: " + "; ".join(bad))
    st = settings if settings is not None else load_settings(sp)
    ap = adapter_pins if adapter_pins is not None else load_adapter_pins()
    games = list(MEASURED) if rnd == 0 else list(TRIGGER15) + [g for g in (extra_games or []) if g not in TRIGGER15]
    for g in games:
        if g not in MEASURED:
            raise Refused(f"{g} is not one of the 59 games")
    per_game = {}
    for g in cheapest_first(games):
        sd = S.game_seeds(g, rnd)
        row = settings_row(st, g)
        waits = []
        if row is None:
            waits.append("not in the launch settings file")
            row = {"launch_config": {}, "trees": [], "key_kinds": {}, "runtime_files": [], "waits": []}
        waits += row["waits"] + config_problems(row["launch_config"], row["key_kinds"])
        if not row["trees"]:
            waits.append("the launch settings name no hook only tree")
        pin = ((ap.get("games") or {}).get(g) or {}).get("census_pin")
        if pin is None:
            waits.append("no census pin of adapter.py in ADAPTER-PINS.json")
        per_game[g] = {"G": sd["G"], "groups": sd["groups"], "episode_seeds": sd["episode_seeds"],
                       "launch_mode": "episode" if g in ONE_LAUNCH_PER_EPISODE else "body",
                       "launch_seeds": sd["launch_seeds"], "family": GAMES[g].family,
                       # section 35 item 9: decided when the plan is written, before name, never read again live
                       "timing_class": timing_class(g), "runs_alone": RUNS_ALONE.get(g),
                       "needs_screen": NEEDS_SCREEN.get(g), "launch_config": row["launch_config"],
                       "key_kinds": row["key_kinds"], "map": row.get("map"), "opponents": row.get("opponents"),
                       "mode": row.get("mode"), "hook_only_trees": row["trees"],
                       "map_check_on_record": row.get("map_check_on_record"),
                       "removed_key_count": row.get("removed_key_count"),
                       "tree_source": row.get("tree_source"),
                       "census_build_config_sha256": row.get("census_build_config_sha256"),
                       "runtime_files": row["runtime_files"], "adapter_census_pin": pin, "waits": waits}
    return {
        "round": rnd, "kind": "confirmation",
        "registration": rel(REGISTRATION), "registration_lf_sha256": norm_sha(rel(REGISTRATION)),
        "registration_commit": REGISTRATION_COMMIT,
        "launch_settings": rel(sp), "launch_settings_lf_sha256": (text_hashes(sp) or {}).get("lf"),
        "adapter_pins": rel(ADAPTER_PINS), "adapter_pins_lf_sha256": (text_hashes(ADAPTER_PINS) or {}).get("lf"),
        "humanlike_layer": R["layer"],
        "coach": {"ref": R["coach"], "file": R["coach_file"], "sha256": REGISTERED_PINS[R["coach_file"]]},
        "random": {"ref": RANDOM_REF, "file": "ufa/coach/coach.py", "sha256": REGISTERED_PINS["ufa/coach/coach.py"]},
        "bodies": bodies or [{"name": "coach", "ref": R["coach"], "coach": True},
                             {"name": "random", "ref": RANDOM_REF, "coach": False}],
        "adapter_fixes": "off", "denominators": "none",
        "interpreter": {"executable": sys.executable, "version": sys.version},
        "step_cap": STEP_CAP, "episodes_per_group": EPISODES,
        "predictions": rel(predictions_path(rnd)),
        "games_rule": R["games"] + (f", plus {extra_games} whose replay proof failed" if extra_games else ""),
        "order": "cheapest first by the minutes of play of section 15 (section 17.10)",
        "games": per_game,
        "waiting": {g: v["waits"] for g, v in per_game.items() if v["waits"]},
    }


def validate_plan(plan: Mapping[str, Any]) -> None:
    """Section 17.3. A plan with no layer version, or one not in LAYERS, is refused, and so are
    adapter fixes other than off and denominators other than none in Rounds 0 and 1."""
    from ...humanlike_v1_1 import LAYERS
    v = plan.get("humanlike_layer")
    if not isinstance(v, str) or not v:
        raise Refused("the plan names no human-like layer version")
    if v not in LAYERS:
        raise Refused(f"the plan names layer version {v!r}, which is not a key of LAYERS {sorted(LAYERS)}")
    rnd = plan.get("round")
    if rnd in (0, 1):
        if plan.get("adapter_fixes") != "off":
            raise Refused(f"round {rnd} needs adapter fixes off, the plan says {plan.get('adapter_fixes')!r}")
        if plan.get("denominators") != "none":
            raise Refused(f"round {rnd} needs denominators none, the plan says {plan.get('denominators')!r}")
        if v != ROUNDS[rnd]["layer"]:
            raise Refused(f"round {rnd} registers layer {ROUNDS[rnd]['layer']}, the plan says {v}")
        if plan.get("kind") != "confirmation":
            raise Refused(f"round {rnd} has confirmation runs only")
    if rnd is not None and rnd >= 2:
        # Round 2 and its outing (draft section 35 revision): their own bodies, episodes and seeds
        _round2().validate_plan_r2(plan)
        return
    if plan.get("step_cap") != STEP_CAP or plan.get("episodes_per_group") != EPISODES:
        raise Refused("the plan's step cap or episodes per group differ from the registration")
    names = [b["name"] for b in plan.get("bodies") or []]
    if len(names) != len(set(names)) or "random" not in names:
        raise Refused(f"the plan's bodies are not valid: {names}")
    for g, gp in (plan.get("games") or {}).items():
        sd = S.game_seeds(g, rnd)
        if gp["groups"] != sd["groups"] or gp["launch_seeds"] != sd["launch_seeds"]:
            raise Refused(f"{g}: the plan's seeds differ from the block scheme")
        bad = config_problems(gp.get("launch_config") or {})
        if bad and not gp.get("waits"):
            raise Refused(f"{g}: {bad}")
        if plan.get("kind") == "development":
            why = development_refusal(g)
            if why:
                raise Refused(why)


def load_plan(rnd: int, path: Path | None = None) -> dict[str, Any]:
    p = path or plan_path(rnd)
    if not p.exists():
        raise Refused(f"no plan file {rel(p)}, run plan --round {rnd} first")
    plan = json.loads(p.read_text(encoding="utf-8"))
    validate_plan(plan)
    return plan


# ====================================================================== the source tree
def git(*args: str, cwd: Path = REPO) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=120,
                          encoding="utf-8", errors="replace")


OPENING_IMPORT_LIST = ROUNDS_DOCS / "round2" / "OPENING-IMPORT-LIST.json"
DRIVER_PREFIXES = ("ufa/coach/rounds/", "ufa/tests/test_rounds")


def opening_import_list(opening: str, root: Path = REPO) -> dict[str, Any]:
    """The files under ufa the Round 2 opening commit brings in against the registration commit 235d8688
    (orchestrator ruling of 2026-11-15 on P0-A). Written at the opening as a stored file and named in section 35."""
    d = git("diff", "--name-status", REGISTRATION_COMMIT, opening, "--", "ufa", cwd=root)
    rows = [ln.split("\t") for ln in d.stdout.splitlines() if ln.strip()]
    return {"registration_commit": REGISTRATION_COMMIT, "opening_commit": opening,
            "rule": "from Round 2 on the reference of the clean tree check is the opening commit named in the plan",
            "files": [{"status": r[0], "path": r[-1]} for r in rows]}


def source_tree_problems(root: Path = REPO, plan: Mapping[str, Any] | None = None) -> list[str]:
    """Section 17.1 item 7. Rounds 0 and 1 run from a clean git worktree made from the registration
    commit or a later named commit that adds only the driver, never from the main working tree. A
    linked worktree has a ``.git`` file, the main working tree a ``.git`` directory."""
    bad = []
    g = root / ".git"
    if not g.exists():
        return [f"{root} is not a git checkout"]
    if g.is_dir():
        bad.append("this is the main working tree, Rounds 0 and 1 run from a clean git worktree")
    r = git("status", "--porcelain", "--untracked-files=all", "--", "ufa", cwd=root)
    if r.returncode != 0:
        bad.append(f"git status failed: {r.stderr.strip()[:200]}")
    elif r.stdout.strip():
        lines = r.stdout.strip().splitlines()
        bad.append(f"git status shows {len(lines)} changed or untracked files under ufa, first {lines[:5]}")
    rnd = int((plan or {}).get("round") or 0)
    if rnd >= 2:
        # ruling of 2026-11-15 on P0-A: from Round 2 on (the outing rounds included) the reference is the Round 2
        # opening commit the plan names, and that commit's import list against 235d8688 is stored and must agree
        ref = (plan or {}).get("registration_commit")
        if not ref or git("merge-base", "--is-ancestor", str(ref), "HEAD", cwd=root).returncode != 0:
            bad.append(f"HEAD does not descend from the Round 2 opening commit the plan names ({ref})")
            return bad
        lp = root / rel(OPENING_IMPORT_LIST)
        if not lp.exists():
            bad.append(f"the opening import list {rel(OPENING_IMPORT_LIST)} does not exist")
        elif json.loads(lp.read_text(encoding="utf-8")) != opening_import_list(str(ref), root):
            bad.append(f"the opening import list {rel(OPENING_IMPORT_LIST)} differs from 235d8688..{str(ref)[:8]}")
    else:
        ref = REGISTRATION_COMMIT
        if git("merge-base", "--is-ancestor", ref, "HEAD", cwd=root).returncode != 0:
            bad.append(f"HEAD does not descend from the registration commit {REGISTRATION_COMMIT[:8]}")
            return bad
    d = git("diff", "--name-only", str(ref), "HEAD", "--", "ufa", cwd=root)
    extra = [x for x in d.stdout.split() if x and not x.startswith(DRIVER_PREFIXES)]
    if extra:
        bad.append(f"commits after the {'opening' if rnd >= 2 else 'registration'} commit change files beyond "
                   f"the driver: {extra[:8]}")
    return bad


def head_commit(root: Path = REPO) -> str | None:
    r = git("rev-parse", "HEAD", cwd=root)
    return r.stdout.strip() if r.returncode == 0 else None


# ====================================================================== pins
def adapter_check(game: str, pin: str | None, root: Path = REPO) -> dict[str, Any]:
    """Section 10 and 17.6. The content must equal the census pin under LF or CRLF line ends. A
    difference of line ends alone is accepted, a difference of content always refused."""
    h = text_hashes(root / "ufa" / "adapters" / game / "adapter.py")
    if h is None:
        return {"ok": False, "why": "adapter.py missing"}
    out = dict(h, census_pin=pin, ok=pin_matches(h, pin))
    out["pin_form"] = "LF" if pin == h["lf"] else "CRLF" if pin == h["crlf"] else None
    out["why"] = None if out["ok"] else ("no census pin" if pin is None else
                                         "adapter.py differs in content from its census pin")
    return out


def current_pins(plan: Mapping[str, Any], rnd: int, root: Path = REPO) -> dict[str, Any]:
    """Closure N4. The normalised hash of every file on the measurement path: the driver, games, seeds,
    hashing, evaluator, the acceptance, coach, layer and aim files, the rules files, the six ufa.bugs
    modules the acceptance module loads, the settings, the adapter pins and the plan. A difference with
    a recorded cell makes the game VOID. The adapters and hook only trees are checked per game."""
    files = pinned_files(rnd)
    out: dict[str, Any] = {}
    for f in files:
        h = text_hashes(root / f)
        out[f] = None if h is None else h["lf"]
    for name, p in (("plan", plan_path(rnd)), ("launch_settings", LAUNCH_SETTINGS), ("adapter_pins", ADAPTER_PINS)):
        h = text_hashes(p)
        out[name] = None if h is None else h["lf"]
    return out


def reported_pins(rnd: int, root: Path = REPO) -> dict[str, Any]:
    """Closure N4. Hashed at every launch and reported when they differ, never VOID. The supervisor, the
    report, the extract, the tests, the registered documents, the round's records of predictions, seed
    verification and dispositions, the registration, and the state only files."""
    out: dict[str, Any] = {}
    for f in REPORTED_CODE + DOC_PIN_KEYS + STATE_ONLY:
        h = text_hashes(root / f)
        out[f] = None if h is None else h["lf"]
    for name, p in (("predictions", predictions_path(rnd)), ("seed_dispositions", dispositions_path(rnd)),
                    ("seed_verification", verification_path(rnd)), ("registration", REGISTRATION)):
        h = text_hashes(p)
        out[name] = None if h is None else h["lf"]
    return out


def reported_differences(sheet: Mapping[str, Any] | None, rnd: int) -> list[str]:
    if not sheet:
        return []
    cur = reported_pins(rnd)
    return [f"{k}: {cur.get(k)} against pinned {v}" for k, v in (sheet.get("reported_files") or {}).items()
            if cur.get(k) != v]


def raw_hashes(root: Path = REPO) -> dict[str, Any]:
    return {f: (text_hashes(root / f) or {}).get("raw")
            for f in list(REGISTERED_PINS) + DRIVER_FILES + EVALUATOR_FILES + BUGS_MODULE_FILES + REPORTED_CODE}


def registered_pin_problems(root: Path = REPO) -> list[str]:
    bad = []
    for f, pin in REGISTERED_PINS.items():
        h = text_hashes(root / f)
        if not pin_matches(h, pin):
            bad.append(f"{f}: content hashes LF {None if h is None else h['lf']}, CRLF "
                       f"{None if h is None else h['crlf']}, section 10 pins {pin}")
    return bad


def game_pins_now(game: str, pin: Mapping[str, Any], hasher=H.hash_any) -> dict[str, Any]:
    out = {"adapter": adapter_check(game, pin.get("adapter_census_pin")), "trees": []}
    skip = pin.get("runtime_files") or []
    for t in pin.get("trees", []):
        hv = hasher(resolve(t["path"]), skip) if skip else hasher(resolve(t["path"]))
        out["trees"].append({"label": t["label"], "path": t["path"], "sha256": (hv or {}).get("sha256")})
    return out


def compare_game_pins(pin: Mapping[str, Any], nowp: Mapping[str, Any]) -> list[str]:
    bad = []
    if not nowp["adapter"].get("ok"):
        bad.append(f"adapter.py: {nowp['adapter'].get('why')}")
    pa = {t["path"]: t.get("sha256") for t in pin.get("trees", [])}
    for t in nowp.get("trees", []):
        if pa.get(t["path"]) is None or pa.get(t["path"]) != t["sha256"]:
            bad.append(f"hook only tree {t['label']} {t['path']} {t['sha256']} against pinned {pa.get(t['path'])}")
    return bad


def check_pins(sheet: Mapping[str, Any], plan: Mapping[str, Any], rnd: int, game: str | None = None,
               hasher=H.hash_any) -> list[str]:
    """Section 17.6. Recompute and compare. Returns the mismatches, never rewrites a hash."""
    bad = []
    cur = current_pins(plan, rnd)
    for k, v in (sheet.get("files") or {}).items():
        if cur.get(k) != v:
            bad.append(f"{k}: {cur.get(k)} against pinned {v}")
    if game is not None:
        gp = (sheet.get("games") or {}).get(game)
        if gp is None:
            bad.append(f"{game} is not in the pin sheet (it waits or was not named)")
        else:
            bad += compare_game_pins(gp, game_pins_now(game, gp, hasher))
    return bad


_FIND_SRC = (
    "def find(root, stem, cap):\n"
    " import os\n"
    " n = 0\n"
    " for dp, dn, fn in os.walk(root):\n"
    "  dn[:] = [d for d in dn if d not in ('.git', 'node_modules')]\n"
    "  for f in fn:\n"
    "   n += 1\n"
    "   if n > cap:\n"
    "    return None\n"
    "   if f.lower().startswith(stem.lower() + '.') or f.lower() == stem.lower():\n"
    "    return os.path.join(dp, f)\n"
    " return ''\n")


def find_map(trees: list[Mapping[str, Any]], map_name: Any, cap: int = 400000) -> dict[str, Any]:
    """Whether a file named after the census map lies in a hook only tree. Read only. A tree that is a
    single file (a server binary) cannot show it, which is recorded and does not make the game wait."""
    stem = Path(str(map_name).replace("res://", "")).stem
    ns: dict[str, Any] = {}
    exec(_FIND_SRC, ns)                                          # noqa: S102, the helper source above
    dirs = [t for t in trees if t.get("kind") == "tree"]
    if not dirs:
        return {"map": map_name, "found": None, "checkable": False,
                "note": "the hook only build is a single file, the map lies outside it"}
    for t in dirs:
        c = H.canon(t["path"])
        r = H._guest("find", _FIND_SRC, [c, stem, cap], timeout=600) if H.is_guest(c) else ns["find"](c, stem, cap)
        if r:
            return {"map": map_name, "found": str(r).replace(chr(92), "/"), "checkable": True}
    return {"map": map_name, "found": None, "checkable": True}


def tree_hash(path: str, gp: Mapping[str, Any], hasher=H.hash_any) -> dict[str, Any] | None:
    """The tree hash of a hook only root as ``launch_check`` takes it (runtime files of H34 skipped)."""
    skip = gp.get("runtime_files") or []
    return hasher(path, skip) if skip else hasher(path)


def launch_check(game: str, gp: Mapping[str, Any], *, hasher=H.hash_any, scanner=H.scan_any,
                 finder=find_map) -> tuple[dict, list]:
    """Section 4, the launch check, for one game. No game is started. Returns the pin row and the
    reasons the game waits (empty when it may run)."""
    why = list(gp.get("waits") or [])
    ac = adapter_check(game, gp.get("adapter_census_pin"))
    if not ac["ok"]:
        why.append(f"adapter.py: {ac['why']}")
    trees = []
    for t in gp.get("hook_only_trees") or []:
        rp = resolve(t["path"])
        hv = hasher(rp, gp.get("runtime_files") or []) if gp.get("runtime_files") else hasher(rp)
        if hv is None:
            why.append(f"hook only tree {t['path']} is missing")
            trees.append({"label": t["label"], "path": t["path"], "sha256": None})
            continue
        rec = t.get("recorded_sha256")
        if rec and hv.get("sha256") == t.get("recorded_lf_sha256") and str(t["path"]).startswith(REPO_TOKEN):
            rec = hv.get("sha256")     # section 25: a repository file checked out with LF ends, same content
        if rec and rec != hv.get("sha256"):
            why.append(f"hook only tree {t['path']} hashes {hv.get('sha256')}, the record says {rec}")
        if not rec:
            why.append(f"hook only tree {t['path']} has no hash on record in the launch settings (H47)")
        scan = scanner(rp, MARKERS)
        hits = {k: v[:5] for k, v in (scan or {}).get("hits", {}).items() if v}
        refuse = {k: v for k, v in hits.items() if k in REFUSE_MARKERS}
        if scan is None:
            why.append(f"the marker scan of {t['path']} could not run")
        elif refuse:
            why.append(f"hook only tree {t['path']} holds guarded patch markers {refuse}, refused")
        trees.append({"label": t["label"], "path": t["path"], "kind": hv.get("kind"), "sha256": hv.get("sha256"),
                      "recorded_sha256": rec, "files": hv.get("files"), "marker_hits": hits})
    if not trees:
        why.append("no hook only tree is named")
    why += config_problems(gp.get("launch_config") or {}, gp.get("key_kinds"))
    mapcheck = None
    if gp.get("map") and trees and gp.get("map_check_on_record"):
        mapcheck = {"on_record": gp["map_check_on_record"], "own_search": finder(trees, gp["map"])}
    elif gp.get("map") and trees:
        mapcheck = finder(trees, gp["map"])
        if mapcheck.get("checkable") and not mapcheck.get("found"):
            why.append(f"the census map {gp['map']!r} is not found as a file in the hook only tree (cannot serve)")
    pin = {"map_check": mapcheck, "adapter": ac, "adapter_census_pin": gp.get("adapter_census_pin"), "trees": trees,
           "launch_config": gp.get("launch_config"), "key_kinds": gp.get("key_kinds"), "map": gp.get("map"),
           "opponents": gp.get("opponents"), "mode": gp.get("mode"), "runtime_files": gp.get("runtime_files") or [],
           "removed_key_count": gp.get("removed_key_count"), "tree_source": gp.get("tree_source"),
           "census_build_config_sha256": gp.get("census_build_config_sha256")}
    return pin, why


def plan_rebuild_problems(rnd: int, plan: Mapping[str, Any]) -> list[str]:
    """P1-12. The plan on disk must equal the plan built again from the settings file, field for
    field, apart from nothing."""
    bad = []
    try:
        extra = [g for g in plan.get("games", {}) if g not in (MEASURED if rnd == 0 else TRIGGER15)]
        fresh = make_plan(rnd, extra_games=extra if rnd < 2 else (sorted(plan.get("games") or ())
                                                                      if rnd >= 20 and rnd % 2 == 1 else None))
    except Refused as e:
        return [f"the plan cannot be built again: {e}"]
    if rnd >= 2:
        # P1-3 of the round2-open review. The opening commit is the commit that holds the plan, so the builder
        # cannot know it; the steward writes it in. It is left out of the comparison and checked against git
        # instead: it must name a commit that HEAD descends from.
        rc = plan.get("registration_commit")
        if not rc or git("merge-base", "--is-ancestor", str(rc), "HEAD").returncode != 0:
            bad.append(f"the plan's registration_commit {rc!r} is not a commit HEAD descends from")
        fresh = dict(fresh, registration_commit=rc)
    if json.loads(json.dumps(fresh, default=str)) != json.loads(json.dumps(plan, default=str)):
        diff = sorted(k for k in set(fresh) | set(plan) if fresh.get(k) != plan.get(k))
        gd = sorted(g for g in set(fresh.get("games", {})) | set(plan.get("games", {}))
                    if (fresh.get("games") or {}).get(g) != (plan.get("games") or {}).get(g))
        return bad + [f"the plan on disk differs from the plan built again from the settings, keys {diff}, games {gd[:8]}"]
    return bad


def eol_report(root: Path = REPO) -> dict[str, Any]:
    """P0-1 (b). The line end form of every tracked adapter file outside the bugs folders, in this tree
    and in the main working tree. No content is read beyond ``git ls-files --eol``."""
    def rows(r: Path) -> dict[str, str]:
        out = {}
        g = git("ls-files", "--eol", "--", "ufa/adapters", cwd=r)
        for line in g.stdout.splitlines():
            parts = line.split(None, 3)
            if len(parts) < 4:
                continue
            path = parts[3].strip()
            if "/bugs/" in path:
                continue
            out[path] = parts[1]
        return out
    here = rows(root)
    main = rows(main_repo(root)) if main_repo(root) != root else here
    diff = sorted(p for p in here if main.get(p) != here[p])
    return {"files": len(here), "differ_from_main_tree": len(diff), "first_differences": diff[:40],
            "crlf_in_this_tree": sum(1 for v in here.values() if v == "w/crlf")}


HOOK_EOL_RULE = ("section 32 item 4: every tracked file under ufa/adapters/<game>/hook/ whose content, with CRLF read "
                 "as LF, equals a file of a named hook only root of the same game is served in this worktree with "
                 "the exact bytes of that copy, through the worktree's own attributes file (core.attributesFile in "
                 "config.worktree), and its raw hash is checked at name and at every launch")


def hook_eol_path() -> Path:
    return ROUNDS_DOCS / "HOOK-EOL.json"


def derive_hook_eol(plan: Mapping[str, Any], root: Path = REPO, finder=None) -> list[dict[str, Any]]:
    """Section 32 item 4. For every game of the plan and every tracked file of its hook folder with at least one
    line end, the copies of it in the game's named hook only roots and the form they hold. Only a file with a
    copy is listed. A file whose copies hold both forms is a conflict, which the rule cannot serve."""
    finder = finder or H.find_copies_any
    rows = []
    for g, gp in sorted(plan["games"].items()):
        ls = git("ls-files", "--", f"ufa/adapters/{g}/hook", cwd=root)
        files = [f for f in ls.stdout.split() if "/bugs/" not in f]
        wants, forms = {}, {}
        for f in files:
            raw = (root / f).read_bytes()
            if b"\0" in raw:
                continue
            lf = raw.replace(b"\r\n", b"\n")
            if b"\n" not in lf:
                continue                                 # no line end, both forms are the same bytes
            cr = lf.replace(b"\n", b"\r\n")
            forms[f] = {H.sha256_bytes(lf): "lf", H.sha256_bytes(cr): "crlf"}
            wants[f] = [[len(lf), H.sha256_bytes(lf)], [len(cr), H.sha256_bytes(cr)]]
        if not wants:
            continue
        found: dict[str, list] = {f: [] for f in wants}
        for t in gp.get("hook_only_trees") or []:
            rp = resolve(t["path"])
            if H.path_kind(rp) != "tree":
                continue
            got = finder(rp, wants) or {}
            for f, hits in got.items():
                for rel_, sha in hits:
                    found[f].append({"root": t["path"], "path": rel_, "sha256": sha, "form": forms[f][sha]})
        for f, copies in found.items():
            if not copies:
                continue
            fs = sorted({c["form"] for c in copies})
            row = {"game": g, "file": f, "copies": copies[:20], "form": fs[0] if len(fs) == 1 else None,
                   "sha256": copies[0]["sha256"] if len(fs) == 1 else None}
            if len(fs) > 1:
                row["conflict"] = "copies hold both line end forms, the rule cannot serve both"
            rows.append(row)
    return rows


def hook_eol_differs(plan: Mapping[str, Any], fresh: list[dict[str, Any]], held: list[dict[str, Any]]) -> bool:
    """Section 32 item 4 at ``name``: the list derived again now against the list on file. Section 35 item 5: the
    list on file is derived once over the 59 games and a round names only its own games, so only the entries of
    the plan's games are compared. Round 1 (15 games) would otherwise always differ."""
    held = [r for r in held if r.get("game") in plan["games"]]
    key = lambda rows: sorted((r["file"], r.get("form"), r.get("sha256")) for r in rows)  # noqa: E731
    return key(fresh) != key(held)


def hook_eol_attribute_lines(rows: list[dict[str, Any]]) -> list[str]:
    """The lines of the worktree's attributes file that the rule derives: a file served as CRLF gets eol=crlf.
    The index holds LF, so a file served as LF needs no line."""
    return sorted(f"/{r['file']} text eol=crlf" for r in rows if r.get("form") == "crlf")


def hook_eol_problems(game: str | None = None, root: Path = REPO) -> list[str]:
    """Section 32 item 4, at name and at every launch. Every listed file of the game must hold, raw, the bytes of
    its copy. A listed conflict refuses."""
    p = hook_eol_path()
    if not p.exists():
        return [f"{rel(hook_eol_path())} does not exist (section 32 item 4)"]
    bad = []
    for r in (json.loads(p.read_text(encoding="utf-8")) or {}).get("entries") or []:
        if game is not None and r.get("game") != game:
            continue
        if r.get("conflict"):
            bad.append(f"{r['file']}: {r['conflict']}")
            continue
        f = root / r["file"]
        raw = H.sha256_file(f) if f.exists() else None
        if raw != r.get("sha256"):
            bad.append(f"{r['file']} holds raw {raw}, its copy in the hook only root is {r.get('sha256')} "
                       "(section 32 item 4, the worktree attributes are not applied)")
    return bad


def smoke_carries(sr: Mapping[str, Any], game: str, plan: Mapping[str, Any], root: Path = REPO,
                  ignore: tuple[str, ...] = (), head: str = "HEAD") -> list[str]:
    """Section 25.4. A passed smoke from commit A counts at HEAD when HEAD is A, or when HEAD descends
    from A and (1) every file of the measurement path other than the settings file, the plans and the
    adapter pins is byte identical between A and HEAD, (2) this game's adapter folder is byte identical,
    (3) this game's row of the settings file and of the plan is equal in content between A and HEAD.
    Returns the reasons it does not carry, empty when it does."""
    a = sr.get("commit")
    if not a:
        return ["the smoke record names no commit"]
    hc = git("rev-parse", head, cwd=root).stdout.strip() if head != "HEAD" else head_commit(root)
    if a == hc:
        return []
    if git("merge-base", "--is-ancestor", a, head, cwd=root).returncode != 0:
        return [f"{head} does not descend from {a}"]
    skip = {rel(LAUNCH_SETTINGS), rel(ADAPTER_PINS), rel(plan_path(0)), rel(plan_path(1))}
    files = [f for f in pinned_files(int(plan.get("round") or 0)) if f not in skip and f not in ignore]
    files.append(f"ufa/adapters/{game}")
    d = git("diff", "--name-only", a, head, "--", *files, cwd=root)
    if d.returncode != 0:
        return [f"git diff failed: {d.stderr.strip()[:200]}"]
    if d.stdout.strip():
        return [f"measurement path files differ: {d.stdout.split()[:5]}"]
    bad = []
    old_s = git("show", f"{a}:{rel(LAUNCH_SETTINGS)}", cwd=root)
    try:
        if old_s.returncode != 0 or settings_row(json.loads(old_s.stdout), game) != settings_row(
                json.loads(LAUNCH_SETTINGS.read_text(encoding="utf-8")), game):
            bad.append("the game's row of the settings file changed")
    except ValueError:
        bad.append("the settings file at the smoke's commit does not parse")
    old_p = git("show", f"{a}:{rel(plan_path(plan['round']))}", cwd=root)
    try:
        if old_p.returncode != 0 or (json.loads(old_p.stdout).get("games") or {}).get(game) != plan["games"].get(game):
            bad.append("the game's row of the plan changed")
    except ValueError:
        bad.append("the plan at the smoke's commit does not parse")
    return bad


def prediction_of_record(rnd: int, root: Path = REPO) -> dict[str, Any]:
    """Section 26, P1-3. The committed blob of the prediction file is the prediction of record of the
    round. The report scores it from git, whatever the file on disk says later, and the words first draft
    in the file do not apply to the pinned blob."""
    path = rel(predictions_path(rnd))
    b = git("rev-parse", f"HEAD:{path}", cwd=root)
    return {"path": path, "git_blob": b.stdout.strip() if b.returncode == 0 else None,
            "lf_sha256": (text_hashes(predictions_path(rnd)) or {}).get("lf"),
            "note": "this pinned blob is the prediction of record of the round, the source field's words "
                    "first draft do not apply to it, and a later edit of the file is ignored and reported"}


#: The keys of a smoke record the pin sheet copies. Section 35 item 3 adds the driver state (review P2-8 of the
#: Round 0 naming review), the interpreter and the retry reason.
SMOKE_PIN_KEYS = ("at", "attempt", "passed", "steps_answered", "commit", "driver_digest", "interpreter",
                  "retry_reason", "build_identity_exposed", "state_changes", "episodes")


def name_round(rnd: int, *, hasher=H.hash_any, scanner=H.scan_any,
               verify: Callable[[int], dict[str, Any]] | None = None, write: bool = True,
               tree_check: Callable[[], list[str]] | None = None, smoke_required: bool = True,
               smoke_root: Path | None = None, hook_eol_check: bool = True,
               procs_fn: Callable[[], Any] | None = None) -> dict[str, Any]:
    """Section 17.2 ``name``. Checks the clean worktree and every pin, re-runs the seed verification,
    runs the launch check for every game, writes the pin sheet and the seed ledger, and lists every
    game that waits with its reason. Starts no game."""
    plan = load_plan(rnd)
    problems = list(tree_check() if tree_check else source_tree_problems(plan=plan))
    problems += registered_pin_problems()
    if pinsheet_path(rnd).exists():
        problems.append(f"a pin sheet already exists ({rel(pinsheet_path(rnd))}), name runs once per round (P1-1)")
    if out_dir(rnd).exists() and any(out_dir(rnd).glob("*/episodes.json")):
        problems.append(f"the round folder {out_dir(rnd)} already holds game records (P1-1)")
    problems += plan_rebuild_problems(rnd, plan)
    if rnd >= 2:
        # review P1-E: name refuses beside a supervisor or driver of another round too
        procs = (procs_fn or processes)()
        problems += (["the process query failed, so other rounds cannot be ruled out"] if procs is None else
                     rounds_jobs(procs, rnd, own_pids=own_ancestry(procs)))
    if not predictions_path(rnd).exists() and not plan.get("outing"):
        problems.append(f"no prediction file {rel(predictions_path(rnd))} (section 13, owed item 4)")
    if plan.get("registration_lf_sha256") != norm_sha(rel(REGISTRATION)):
        problems.append("the registration changed since the plan was written, write the plan again")
    if plan.get("launch_settings_lf_sha256") != (text_hashes(LAUNCH_SETTINGS) or {}).get("lf"):
        problems.append("the launch settings file changed since the plan was written, write the plan again")
    problems += settings_problems()
    if hook_eol_check:
        problems += hook_eol_problems()
        if hook_eol_path().exists():
            fresh = derive_hook_eol(plan)
            held = (json.loads(hook_eol_path().read_text(encoding="utf-8")) or {}).get("entries") or []
            if hook_eol_differs(plan, fresh, held):
                problems.append(f"{rel(hook_eol_path())} differs from the rule derived again now (section 32 item 4)")
    if not DECISION_LOG.exists() or "H47" not in DECISION_LOG.read_text(encoding="utf-8", errors="replace"):
        problems.append("the orchestrator note on where the hook only trees live (H47) is not in DECISION-LOG.md")
    if problems:
        raise Refused("name refused:\n  " + "\n  ".join(problems))
    if verify is None and plan.get("outing"):
        from . import outing as O
        verify = O.verify_ledger
    ver = (verify or (lambda r: verify_seeds(r)))(rnd)
    if not ver.get("clean"):
        raise Refused(f"name refused: the seed verification is not clean: {ver.get('summary')}")
    games, waiting = {}, {}
    for g, gp in plan["games"].items():
        pin, why = launch_check(g, gp, hasher=hasher, scanner=scanner)
        if smoke_required and not why:
            sr = latest_smoke(rnd, g, smoke_root)
            if sr is None:
                why.append("no smoke of this game from the worktree (section 23, P0-1)")
            else:
                if not sr.get("passed"):
                    kind = ("no verdict, state not restorable" if sr.get("state_not_restorable")
                            else "no verdict, did not open")
                    why.append(f"{kind} (section 26): its smoke failed ({sr.get('error')})")
                else:
                    carry = smoke_carries(sr, g, plan)
                    if carry:
                        why.append(f"its smoke ran from commit {sr.get('commit')} and does not carry to this one "
                                   f"(section 25.4): {carry[0]}")
                pin["smoke"] = {k: sr.get(k) for k in SMOKE_PIN_KEYS}
                # section 31 item 1: the reported trees outside the named roots, proven again now
                outs = []
                for r0 in sr.get("reported_outside_trees") or []:
                    row, owhy = outside_tree_row(r0["path"], gp, hasher=hasher, scanner=scanner)
                    if row.get("sha256") != r0.get("sha256"):
                        owhy = owhy + [f"the reported tree {r0['path']} hashes {row.get('sha256')}, its smoke saw "
                                       f"{r0.get('sha256')} (section 31)"]
                    why += owhy
                    outs.append(row)
                pin["reported_outside_trees"] = outs
                # section 32 item 6: the links of the named roots, read again now, must equal the smoke's
                rl = (sr.get("root_links") or {}).get("links")
                if rl is not None:
                    now_links = {}
                    for t in gp.get("hook_only_trees") or []:
                        r = resolve(t["path"])
                        if H.path_kind(r) == "tree":
                            for k2, v2 in (H.links_any(r) or {}).items():
                                now_links[f"{H.canon(r)}::{k2}"] = v2
                    if now_links != rl:
                        why.append("the links in the named roots differ from the smoke (section 32 item 6)")
                    rows = (sr.get("root_links") or {}).get("outside") or []
                    tg = sorted({r["target"] for r in rows if "covered_by" not in r})
                    now_h = H.many_any(tg) if tg else {}
                    for r in rows:
                        if "covered_by" not in r and (now_h.get(r["target"]) or {}).get("sha256") != r.get("sha256"):
                            why.append(f"the link target {r['target']} hashes differently from its smoke (section 32)")
                    pin["root_links"] = {"links": rl, "outside": rows}
                # closure N1: what the game itself wrote during its no op smoke, per folder
                pin["written_by_game"] = sr.get("written_by_game") or {}
                # section 26, P0-1: the snapshot every launch is restored to, and what a normal end looks like
                pin["state_snapshot"] = sr.get("state_snapshot") or {}
                pin["normal_end_in_smoke"] = sorted({str(e.get("done_reason")) for x in sr.get("launches") or []
                                                     for e in x.get("episodes") or []})
        if why:
            waiting[g] = {"waits": why, **pin}
        else:
            if rnd >= 2:                                 # the effective map and its source (amendment 2026-11-17)
                from .. import denominators_r2 as DR
                eff, src = DR.effective_map(g, gp.get("map"))
                pin["effective_map"] = {"map": eff, "source": src, "plan_map": gp.get("map")}
            games[g] = pin
    changed = [g for g, w in waiting.items() if not plan["games"][g].get("waits")
               and any("the record says" in x for x in w["waits"])]
    if changed:
        # P0-1 (b). A hook only root whose raw tree hash differs from its record refuses the round.
        raise Refused(f"name refused: the hook only root of {changed} hashes differently from its record")
    sheet = {"round": rnd, "written": now(), "registration": rel(REGISTRATION), "commit": head_commit(),
             "files": current_pins(plan, rnd), "reported_files": reported_pins(rnd), "raw_hashes": raw_hashes(),
             "prediction_of_record": prediction_of_record(rnd),
             "tree_rule": H.TREE_RULE,
             "out_root": str(OUT_ROOT), "eol": eol_report(),
             "hook_eol": json.loads(hook_eol_path().read_text(encoding="utf-8")) if hook_eol_path().exists() else None,
             "games": games, "waiting": waiting,
             "note": "Committed before the round's first episode. A game under waiting is not run. A mismatch "
                     "stops a game and is reported. It is never repaired by writing a new hash."}
    if write:
        write_json_atomic(pinsheet_path(rnd), sheet)
        if games:
            append_ledger(rnd, plan, games)
    return sheet


def append_ledger(rnd: int, plan: Mapping[str, Any], games: Mapping[str, Any], path: Path = SEED_LEDGER) -> None:
    lines = []
    if not path.exists():
        lines += ["# Seed ledger of the coach v3 rounds", "",
                  "Written by `python -m ufa.coach.rounds.driver name`. One section per round, with the date and "
                  "every confirmation group it uses. The ledger sits outside the bug records.", ""]
    tag = f", {plan['ledger_text']}" if plan.get("ledger_text") else ""
    lines += [f"## Round {rnd}, named {now()}{tag}", "", "| game | G | groups | launch seeds |", "|---|---|---|---|"]
    for g, gp in plan["games"].items():
        if g not in games:
            continue
        ls = gp["launch_seeds"]
        lsd = f"{ls[0]}" if len(ls) == 1 else f"{ls[0]} to {ls[-1]}, one per episode"
        lines.append(f"| {g} | {gp['G']} | {gp['groups'][0]} to {gp['groups'][-1]} | {lsd} |")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n\n")


# ====================================================================== seed verification
def allowed_for(rnd: int) -> list[Path]:
    """Section 5.3 item 4, named in advance. The registration, its draft (the same table), the
    files generated from them (the whole ``rounds`` folder of plans, pin sheets, verification and dry run
    outputs), the driver and its tests, the ledger, the driver record and the round's own output folder."""
    return [REGISTRATION, DOCS / "ROUNDS-REGISTRATION-DRAFT.md", ROUNDS_DOCS,
            REPO / "docs" / "critique" / "ROUND-DRIVER-REVIEW-2026-11-14.md",      # the review of this plan
            REPO / "docs" / "fps-expansion" / "coach-v3" / "PLAN-REVIEW-2026-11-14.md",
            SEED_LEDGER, DOCS / "ROUND-DRIVER-RECORD.md", REPO / "ufa" / "coach" / "rounds",
            REPO / "ufa" / "tests" / "test_rounds.py", REPO / "ufa" / "tests" / "test_rounds_tools.py",
            out_dir(rnd)]


def main_repo(root: Path = REPO) -> Path:
    """The main working tree of this checkout (itself, or the tree a linked worktree belongs to)."""
    r = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root)
    if r.returncode != 0 or not r.stdout.strip():
        return root
    return Path(r.stdout.strip()).resolve().parent


def dispositions_path(rnd: int) -> Path:
    return round_docs(rnd) / "SEED-HIT-DISPOSITIONS.json"


def load_dispositions(rnd: int) -> dict[str, Any] | None:
    p = dispositions_path(rnd)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _span_ok(h: Mapping[str, Any]) -> bool:
    """A stored span hit still counts under the census span rule (at most SPAN_MAX_WIDTH wide)."""
    w = str(h.get("where"))
    if not w.startswith("span "):
        return True
    try:
        a, b = (int(x) for x in w[5:].split(" to "))
    except ValueError:
        return True
    return a < b <= a + S.SPAN_MAX_WIDTH


def amended_result(hits: list[dict[str, Any]], red: Mapping[str, Any], distinct: bool, rnd: int,
                   file_sha=None) -> dict[str, Any]:
    """Section 5.3 as amended on 2026-11-14 (ROUNDS-REGISTRATION.md, the appended amendment)."""
    allowed = [str(x.resolve()).lower() for x in allowed_for(rnd)]
    main = main_repo()
    if main != REPO:
        allowed += [str((main / x.relative_to(REPO)).resolve()).lower() for x in allowed_for(rnd)
                    if str(x).startswith(str(REPO))]

    def is_allowed(f: str) -> bool:
        f = str(Path(f).resolve()).lower()
        return any(f == a or f.startswith(a.rstrip("/\\") + os.sep) for a in allowed)
    hits = [h for h in hits if not is_allowed(h["file"])]       # files named as allowed after the search
    cls = S.classify(hits)                                   # wide spans are listed, never dropped (P1-9 1)
    j = S.judge(cls, load_dispositions(rnd), file_sha=file_sha)
    clean = j["clean"] and distinct and all(r["ok"] for r in red.values())
    summary = (f"{j['structured']} structured hits, {j['seed_word']} seed word hits of which "
               f"{len(j['undisposed'])} have no disposition and {len(j['doubtful'])} a doubtful one, "
               f"{j['other_text_hits']} other text hits counted per file and value, "
               f"{sum(not r['ok'] for r in red.values())} games whose seed reduction fails, planned numbers "
               f"distinct {distinct}")
    return {"rule": "section 5.3 as amended on 2026-11-14", "clean": clean, "summary": summary,
            "structured_hits": cls["structured"], "seed_word_hits": cls["seed_word"],
            "wide_span_hits": cls["wide_spans"],
            "other_text_hits_per_file_and_value": cls["other_counts"], "judgement": j,
            "dispositions": rel(dispositions_path(rnd)),
            "dispositions_sha256": H.sha256_file(dispositions_path(rnd)) if dispositions_path(rnd).exists() else None}


def _write_verification(rnd: int, out: Mapping[str, Any]) -> None:
    write_json_atomic(verification_path(rnd), out)
    verification_path(rnd).with_suffix(".json.sha256").write_text(
        H.sha256_file(verification_path(rnd)) + "  SEED-VERIFICATION.json\n", encoding="utf-8")


def verify_seeds(rnd: int, *, roots: list[Path] | None = None, write: bool = True,
                 log: Callable[[str], None] | None = None, games: list[str] | None = None) -> dict[str, Any]:
    """Section 5.3 as amended. Reads files only. ``games`` defaults to the plan's games."""
    if games is None:
        games = list(load_plan(rnd)["games"])
    planned = S.planned_numbers(games, rnd)
    main = main_repo()
    roots = roots or list(dict.fromkeys([REPO, main, FPS_SLR]))
    log = log or (lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))
    log(f"verify-seeds round {rnd}: {len(planned)} planned numbers over {len(games)} games")
    allowed = allowed_for(rnd)
    if main != REPO:                       # the same files in the main working tree are allowed too
        allowed += [main / a.relative_to(REPO) for a in allowed if str(a).startswith(str(REPO))]
    res = S.search(planned, [r for r in roots if r.exists()], allowed, log=log)
    red = {g: S.reduction_check(g, rnd, S.adapter_reductions(g, ADAPTERS)) for g in games}
    n_planned = sum(len(S.game_seeds(g, rnd)[k]) for g in games for k in ("groups", "episode_seeds", "launch_seeds"))
    distinct = len(planned) == n_planned
    am = amended_result(res["hits"], red, distinct, rnd)
    out = {"round": rnd, "written": now(), "plan_lf_sha256": (text_hashes(plan_path(rnd)) or {}).get("lf"),
           "roots": [str(r) for r in roots], "allowed": [rel(a) for a in allowed_for(rnd)],
           "planned": {"count": len(planned), "games": len(games), "all_distinct": distinct,
                       "numbers": {str(k): v for k, v in sorted(planned.items())}},
           "search": {"stats": res["stats"], "allowed_files_with_hits": res["allowed_files_with_hits"]},
           "seed_reductions": red, **am,
           "method": "whole numbers 300000 to 3699999 matched in every text file (by extension, no NUL byte "
                     "in the first 8 KiB, at most 64 MiB), in every file name, spans 'A to B' at most "
                     f"{S.SPAN_MAX_WIDTH} wide (the census rule), and the group and seed fields of JSON rows read "
                     "as numbers. Gzip files are matched by name, and read only when the name says cache, rows, "
                     "census, manifest, ledger or plan. Directories .git, node_modules and __pycache__ are not "
                     "read. No line text is stored."}
    if write:
        _write_verification(rnd, out)
    log(f"verify-seeds round {rnd}: clean {am['clean']}. {am['summary']}")
    return out


def reclassify_seeds(rnd: int, *, write: bool = True) -> dict[str, Any]:
    """Apply the amended rule to a stored search output without searching again (the stored output
    keeps every hit with its file, line, value and kind, and no line text)."""
    old = json.loads(verification_path(rnd).read_text(encoding="utf-8"))
    hits = (old.get("search") or {}).get("hits")
    if hits is None:
        hits = (list(old.get("structured_hits") or []) + list(old.get("seed_word_hits") or [])
                + list(old.get("wide_span_hits") or []))
        other = old.get("other_text_hits_per_file_and_value") or {}
        hits += [{"file": f, "number": int(v), "where": "text", "near_seed_words": False}
                 for f, vals in other.items() for v, n in vals.items() for _ in range(n)]
    am = amended_result(hits, old["seed_reductions"], old["planned"]["all_distinct"], rnd)
    out = {k: v for k, v in old.items() if k not in ("clean", "summary", "structured_hits", "seed_word_hits",
                                                      "other_text_hits_per_file_and_value", "judgement",
                                                      "wide_span_hits",
                                                      "dispositions", "dispositions_sha256", "rule")}
    out["search"] = {k: v for k, v in (old.get("search") or {}).items() if k != "hits"}
    out.update(am, reclassified=now(), method=str(old.get("method", "")) + " Reclassified under the amended "
               "rule from the stored hits, spans wider than the census limit dropped.")
    if write:
        _write_verification(rnd, out)
    return out


# ====================================================================== machine checks
def _ps_json(script: str) -> Any:
    """The parsed JSON a PowerShell query prints, or the marker QUERY_FAILED when it fails."""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=120,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return QUERY_FAILED
    if out.returncode != 0:
        return QUERY_FAILED
    t = out.stdout.strip()
    try:
        return json.loads(t) if t else []
    except ValueError:
        return QUERY_FAILED


QUERY_FAILED = object()


#: Review P2-B: the launchers a rounds job can run under.
PROCESS_NAMES = ("python.exe", "pythonw.exe", "py.exe", "wsl.exe")


def processes(names: tuple[str, ...] = PROCESS_NAMES) -> list[dict[str, Any]] | None:
    """The processes of these names, or None when the query failed (callers fail closed, P1-7)."""
    flt = " or ".join(f"Name='{n}'" for n in names)
    rows = _ps_json(f"Get-CimInstance Win32_Process -Filter \"{flt}\" | Select-Object ProcessId,ParentProcessId,Name,CommandLine,"
                    "@{n='Created';e={$_.CreationDate.ToString('o')}} | ConvertTo-Json -Compress")
    if rows is QUERY_FAILED:
        return None
    return [rows] if isinstance(rows, dict) else list(rows or [])


def mix_fleet_running(procs: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """The OpenFire first look fleet by identity (the rule of mixtest/auto_supervisor.py). None when
    the process list is unknown, which every caller treats as busy."""
    if procs is None:
        return None
    out = []
    for p in procs:
        cmd = str(p.get("CommandLine") or "")
        if "mix_fleet.py" in cmd and " run" in cmd and "--smoke-arm" not in cmd:
            out.append({"pid": p.get("ProcessId"), "created": p.get("Created")})
    return out


def wsl_holder(procs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """WSL session holders by identity (CLAUDE.md 14.16): wsl.exe holding Ubuntu with tail -f /dev/null."""
    return [{"pid": p.get("ProcessId"), "created": p.get("Created")} for p in procs or []
            if str(p.get("Name")).lower() == "wsl.exe" and "-d ubuntu" in str(p.get("CommandLine")).lower()
            and "tail -f /dev/null" in str(p.get("CommandLine"))]


_ROUND_ARG = re.compile(r"--round[ =](\d+)")
#: Review P2-B. A rounds job is matched by its module name or by its script path, and a driver command that only
#: reads (status lines, the dry run, the report) never blocks.
_JOB = re.compile(r"ufa[./\\]coach[./\\]rounds[./\\](driver|supervisor)(\.py)?\b(\s+(\S+))?", re.I)
READ_ONLY_DRIVER = frozenset({"smoke-status", "status", "dry-run", "report"})


def rounds_jobs(procs: list[dict[str, Any]], rnd: int, *, own_pids: set[int] | None = None,
                one_at_a_time: bool = False) -> list[str]:
    """Review P1-E: rounds supervisors and drivers that block a job of round ``rnd``. Any other round's supervisor or
    driver blocks; with ``one_at_a_time`` (an outing round) another driver of the same round blocks too. The job's own
    process and its ancestors are never counted."""
    skip = set(own_pids or ())
    out = []
    for p in procs:
        cmd = str(p.get("CommandLine") or "")
        pid = p.get("ProcessId")
        if pid in skip:
            continue
        j = _JOB.search(cmd)
        if not j:
            continue
        sup, drv = j.group(1).lower() == "supervisor", j.group(1).lower() == "driver"
        if drv and (j.group(4) or "").lower() in READ_ONLY_DRIVER:
            continue
        m = _ROUND_ARG.search(cmd)
        r = int(m.group(1)) if m else None             # no round number: busy, whatever it is
        if r != rnd or (drv and one_at_a_time):
            out.append(f"pid {pid} {'supervisor' if sup else 'driver'} of round {r}")
    return out


def _created(p: Mapping[str, Any] | None) -> Any:
    v = (p or {}).get("Created")
    try:
        return _dt.datetime.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def own_ancestry(procs: list[dict[str, Any]], pid: int | None = None) -> set[int]:
    """This process and its ancestors, from the process listing's parent ids (the launcher stub, slot_run).
    Review P2-E: a parent is accepted only if it was created before its child, so a reused pid of a dead parent
    cannot hide another job. A parent with no readable creation time is not accepted."""
    rows = {p.get("ProcessId"): p for p in procs}
    out, cur = set(), pid if pid is not None else os.getpid()
    while cur is not None and cur not in out:
        out.add(cur)
        child = rows.get(cur)
        par = (child or {}).get("ParentProcessId")
        if par is None or par not in rows:
            break
        tc, tp = _created(child), _created(rows[par])
        if tc is None or tp is None or not tp <= tc:
            break
        cur = par
    return out


def machine_problems(game: str, procs: list[dict[str, Any]] | None, rnd: int | None = None,
                     one_at_a_time: bool = False) -> list[str]:
    """Busy reasons for a game job. A failed process query is busy (fails closed). From Round 2 on, every hand run,
    smoke and name refuses while a supervisor or driver of any other round runs (review P1-E)."""
    if procs is None:
        return ["the process query failed, so the machine state is unknown and the job does not start"]
    bad = []
    if rnd is not None and rnd >= 2:
        others = rounds_jobs(procs, rnd, own_pids=own_ancestry(procs), one_at_a_time=one_at_a_time)
        if others:
            bad.append(f"a supervisor or driver of another round, or another game of this outing, is running: "
                       f"{others[:3]}")
    if mix_fleet_running(procs):
        bad.append("the OpenFire first look fleet is running, a round game may not run beside it")
    if GAMES[game].family == "WSL" and not wsl_holder(procs):
        bad.append("no WSL session holder is alive (CLAUDE.md 14.16), start one first")
    return bad


# ====================================================================== the environment
#: P1-4. The only UFA_* variables a launch may see. Any other one refuses the launch.
ALLOWED_UFA_ENV = frozenset({"UFA_ROUNDS_OUT"})


def interpreter_record() -> dict[str, Any]:
    """Section 35 item 3 (review P2-2 of the Round 0 naming review). The interpreter a smoke or a launch ran
    under, stored in its own record and not only in the job log."""
    return {"executable": sys.executable, "version": sys.version, "prefix": sys.prefix,
            "base_prefix": sys.base_prefix}


def review_gate_problems(reviews: Path | None = None) -> list[str]:
    """Section 35 item 7 (review P1-3). ``smoke``, ``name`` and ``run`` start only under a driver state that a
    recorded review cleared, listed in ``rounds/SMOKE-REVIEWS.json`` by the orchestrator."""
    d = driver_digest()
    if d in {r.get("driver_digest") for r in load_reviews(reviews)}:
        return []
    return [f"the driver state {d} has no cleared entry in {rel(reviews or SMOKE_REVIEWS)} (section 35 item 7), "
            "so no smoke, name or run starts under it"]


def interpreter_problems(plan: Mapping[str, Any]) -> list[str]:
    """Section 35 item 11 (review P2-5). A plan written from section 35 on names the interpreter it was written
    under, and every smoke and run of the round must use that interpreter. An older plan names none."""
    want = plan.get("interpreter")
    if not want:
        return []
    have = {"executable": sys.executable, "version": sys.version}
    if os.path.normcase(str(want.get("executable"))) != os.path.normcase(have["executable"]) \
            or want.get("version") != have["version"]:
        return [f"the plan names the interpreter {want}, this process runs {have} (section 35 item 11)"]
    return []


def cpu_times() -> tuple[float, float] | None:
    """Section 35 item 8. The machine's idle and busy time in seconds (GetSystemTimes), None where it cannot be
    read. A reported field only, never part of a row."""
    try:
        import ctypes
        from ctypes import wintypes
        idle, kern, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            return None
        f = lambda t: ((t.dwHighDateTime << 32) | t.dwLowDateTime) / 1e7      # noqa: E731
        return f(idle), f(kern) + f(user) - f(idle)
    except Exception:                                            # noqa: BLE001
        return None


def timing_summary(step_s: list[float], cpu0: Any, cpu1: Any, proc0: float, proc1: float) -> dict[str, Any]:
    """Section 35 item 8. Per episode, the wall time of each control step and the machine's CPU load over the
    episode. Reported beside the episode, never read by the evaluator and never a reason a cell fails."""
    xs = sorted(step_s)

    def q(f: float) -> float | None:
        return round(xs[min(len(xs) - 1, int(f * len(xs)))], 5) if xs else None
    load = None
    if cpu0 and cpu1:
        di, db = cpu1[0] - cpu0[0], cpu1[1] - cpu0[1]
        load = round(db / (di + db), 4) if di + db > 0 else None
    return {"steps": len(xs), "step_wall_s_mean": round(sum(xs) / len(xs), 5) if xs else None,
            "step_wall_s_p50": q(0.5), "step_wall_s_p95": q(0.95), "step_wall_s_max": round(xs[-1], 5) if xs else None,
            "machine_cpu_load": load, "driver_cpu_s": round(proc1 - proc0, 3),
            "note": "reported only, section 35 item 8"}


def screen_problems(game: str, allow_screen: bool) -> list[str]:
    """Section 35 item 4 (review P2-1). The free screen rule of 26.5 item 4 and 26.8 item 12, applied by the
    driver itself to a smoke and to a run alike, so that no runner can start a screen game without the flag
    that says the student confirmed a free screen."""
    if NEEDS_SCREEN.get(game) and not allow_screen:
        return [f"{game} needs a free screen ({NEEDS_SCREEN[game]}) and is started only with --allow-screen after "
                "the student has confirmed that the computer is free (sections 26.5 item 4 and 26.8 item 12). "
                "Not started for a machine reason"]
    return []


def env_record() -> dict[str, Any]:
    return {k: v for k, v in sorted(os.environ.items())
            if k.startswith("UFA_") or k in ("PYTHONPATH", "WSLENV", "PYTHONHASHSEED")}


def env_problems() -> list[str]:
    bad = sorted(k for k in os.environ if k.startswith("UFA_") and k not in ALLOWED_UFA_ENV)
    return [f"environment variable {k} is set, only {sorted(ALLOWED_UFA_ENV)} may be" for k in bad]


# ====================================================================== the recording layer
class OracleKeyInStream(Exception):
    pass


class StopGame(Exception):
    """A fault that stops the game at once, like an oracle key in the stream: the cell is set aside, never retried
    (change B, the auditor's condition 3: a hint presence or hint map mismatch)."""


class GameCrash(RuntimeError):
    """The adapter reported a crash or an abnormal end of the shipped game (P1-3)."""


class InstrumentFault(RuntimeError):
    """Section 25. A per game stream condition of the auditor's clearance did not hold."""


def _extra(obs: Any) -> Mapping[str, Any]:
    e = (obs or {}).get("extra") if isinstance(obs, dict) else None
    return e if isinstance(e, dict) else {}


def _check_openfire(obs: Any) -> list[str]:
    e = _extra(obs)
    bad = []
    if e.get("bugs_armed", None) != []:
        bad.append(f"extra.bugs_armed is {e.get('bugs_armed', 'absent')!r}, not an empty list")
    if e.get("bug_events") not in (None, []):
        bad.append(f"extra.bug_events is not empty ({len(e.get('bug_events') or [])} entries)")
    return bad


def _check_turf_war_taipei(obs: Any) -> list[str]:
    return ["extra.srv is present"] if "srv" in _extra(obs) else []


#: Section 25. Conditions of the auditor's clearance of 2026-11-14, checked on every observation.
STREAM_CHECKS: dict[str, Callable[[Any], list[str]]] = {
    "openfire": _check_openfire,
    "turf_war_taipei": _check_turf_war_taipei,
}

#: Section 25. Roots a game must not write during its smoke. A write there fails the smoke and the game
#: waits (the base data of Nazi Zombies Portable, which the hook only root reaches by a link).
SMOKE_NO_WRITE: dict[str, tuple[str, ...]] = {
    "nazi_zombies_portable": ("D:/fps-slr/adapters/work/N0305/game/nzp",),
}

#: Section 25. Printed beside the game's result by the report.
RESULT_NOTES: dict[str, str] = {
    "turf_war_taipei": "launched with the default hook on the hook only tree, so its observation differs from the "
                       "census run (ammo from the client, no own score, no fire_ready, no extra.srv)",
}


#: P1-3. Episode end reasons that report an abnormal end of the game, not an episode outcome.
#: Read from the 59 adapters at the registration commit: irr_chung ends an episode with
#: "game_crash" and an "error" event with source "game" when its process dies.
CRASH_REASONS = frozenset({"game_crash", "game_exit", "crash", "process_exit", "error"})


def oracle_key_hits(obj: Any, depth: int = 0) -> list[str]:
    """Field names of an observation that are oracle observation key names (section 7 rule 1). A
    secondary tripwire only. The guard is the launch config check (P1-11)."""
    if depth > 3 or not isinstance(obj, dict):
        return []
    out = [k for k in obj if k in ORACLE_KEYS]
    for k, v in obj.items():
        if isinstance(v, dict):
            out += [f"{k}.{x}" for x in oracle_key_hits(v, depth + 1)]
    return out


class StreamWriter:
    """One gzip JSON line file per episode. Line 1 is the metadata, then one row per step with the
    observation the body acted on, the action it chose, the action the layer applied and the
    events of the step, then the final observation."""

    def __init__(self, path: Path, meta: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.f = gzip.open(path, "wt", encoding="utf-8")
        self.f.write(json.dumps({"meta": dict(meta)}, default=str) + "\n")
        self.n = 0

    def row(self, obj: Mapping[str, Any]) -> None:
        self.f.write(json.dumps(obj, default=str) + "\n")
        self.n += 1

    def close(self) -> None:
        if self.f is not None:
            self.f.close()
            self.f = None


class RecordingLayer:
    """Delegates to the real layer and records the stream. ``acceptance.run_episode`` reads only
    ``reset``, ``step``, ``last_applied`` and ``counters``, all forwarded unchanged. It also keeps
    the error events of the game, which decide P1-3."""

    def __init__(self, layer: Any, writer: StreamWriter, beat: Callable[[int], None] | None = None,
                 check: Callable[[Any], list[str]] | None = None) -> None:
        self._check = check
        self._layer = layer
        self._w = writer
        self._prev: Any = None
        self._t = 0
        self.step_s: list[float] = []
        self.fire_by_weapon: dict[str, dict[str, int]] = {}
        self._beat = beat
        self.error_events: list[Any] = []
        #: Round 2 on (ruling on P1-A): the coach guard of the episode; a coach error ends the episode
        self.coach_guard: Any = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._layer, name)

    @property
    def last_applied(self) -> Any:
        return self._layer.last_applied

    @property
    def counters(self) -> Any:
        return getattr(self._layer, "counters", {})

    def _guard(self, obs: Any) -> None:
        hits = oracle_key_hits(obs)
        if hits:
            raise OracleKeyInStream(f"the observation carries oracle observation key names {hits}")
        if self._check is not None:
            bad = self._check(obs)
            if bad:
                raise InstrumentFault(f"step {self._t}: " + "; ".join(bad))

    def _errors(self, ev: Any) -> None:
        for e in ev or []:
            if isinstance(e, dict) and e.get("type") == "error":
                self.error_events.append({"tick": e.get("tick"), "source": e.get("source"),
                                          "detail": str(e.get("detail"))[:200]})

    def reset(self, seed: int) -> dict[str, Any]:
        obs = self._layer.reset(seed)
        self._guard(obs)
        self._errors((obs or {}).get("events"))
        self._w.row({"t": 0, "reset_seed": seed, "reset_obs": obs})
        # the map the game itself reports at reset (effective map amendment of 2026-11-17, condition 2)
        self.reported_map = ((obs or {}).get("extra") or {}).get("map") if isinstance(obs, Mapping) else None
        if getattr(self, "on_reset", None) is not None:      # change B: the hint's map gate hears the report
            self.on_reset(obs)
        self._prev, self._t = obs, 0
        return obs

    def step(self, action: Any) -> Any:
        t0 = time.perf_counter()
        nobs, ev = self._layer.step(action)
        self.step_s.append(time.perf_counter() - t0)               # section 35 item 8, reported only
        self._count_fire(action, ev)
        self._guard(nobs)
        self._errors(ev)
        applied = self._layer.last_applied
        self._t += 1
        self._w.row({"t": self._t, "obs": self._prev, "act": action.to_dict(),
                     "applied": applied.to_dict() if applied is not None else None, "events": ev})
        self._prev = nobs
        if self._beat and self._t % 50 == 0:
            self._beat(self._t)
        if self.coach_guard is not None and self.coach_guard.error is not None:
            nobs = dict(nobs)
            nobs["episode"] = dict(nobs.get("episode") or {}, done=True, reason="coach_error")
        return nobs, ev

    def _count_fire(self, action: Any, ev: Any) -> None:
        """Section 35 item 14, ruled 2026-11-15. Per weapon in hand on the step the body acted on, the steps, the
        steps whose applied action held the trigger, and the agent's own shot events. Reported only."""
        try:
            sv = (self._prev or {}).get("self") or {}
            w = str(sv.get("weapon")) if sv.get("weapon") is not None else "unknown"
            applied = self._layer.last_applied
            fire = bool(getattr(applied if applied is not None else action, "fire", 0))
            shots = sum(1 for e in ev or [] if isinstance(e, dict) and e.get("type") == "weapon_fired"
                        and e.get("source") in ("self", None))
            row = self.fire_by_weapon.setdefault(w, {"steps": 0, "trigger_steps": 0, "shots": 0})
            row["steps"] += 1
            row["trigger_steps"] += int(fire)
            row["shots"] += shots
        except Exception:                                        # noqa: BLE001, a print never stops an episode
            self.fire_by_weapon.setdefault("unreadable", {"steps": 0, "trigger_steps": 0, "shots": 0})["steps"] += 1

    def finish(self) -> None:
        self._w.row({"t": self._t, "final_obs": self._prev})


def crash_report(r: Mapping[str, Any], errors: list[Any], inner: Any) -> str | None:
    """Why an episode is an abnormal end of the game, told from what the adapter reports, never from
    the episode's numbers. None for a normal end. Section 26 (P1-1): an episode that answered every step
    it asked for and ended with a reason that is not a crash reason (the step cap gives None) is a normal
    end even when the game process is gone afterwards. ``process_exited_after_normal_end`` says so and the
    run starts a new launch for the next cell, which is not an attempt."""
    if str(r.get("done_reason") or "") in CRASH_REASONS:
        return f"the adapter ended the episode with reason {r.get('done_reason')!r}"
    game_err = [e for e in errors if str(e.get("source")) == "game"]
    if game_err:
        return f"the adapter reported {len(game_err)} error event(s) from the game, first {game_err[0]}"
    return None


def process_gone(inner: Any) -> Any:
    """The exit code of the first adapter process handle that has exited, else None."""
    for a in ("_proc", "_pop", "proc", "_process"):
        p = getattr(inner, a, None)
        poll = getattr(p, "poll", None)
        if callable(poll):
            try:
                rc = poll()
            except Exception:                                    # noqa: BLE001
                rc = None
            if rc is not None:
                return rc
    return None


def abnormal_death(e: BaseException) -> bool:
    """Section 28 item 4. An episode the game ended abnormally: a crash the adapter reported, a lost
    connection or a dead game, or a timeout. Told from the exception only."""
    if isinstance(e, (GameCrash,)):
        return True
    if isinstance(e, (InstrumentFault, OracleKeyInStream, MemoryRefusal, StateNotRestorable, Refused)):
        return False
    return failure_kind(e, "episode") in ("game", "timeout")


#: Section 26, P1-1, and section 27. Two episodes of one game classed as a crash hold the game for a ruling.
#: Every crash attempt counts, so one episode cannot be replayed through repeated crashes.
CRASH_HOLD = 2
#: Section 27, student decision of 2026-11-15 ("Up to three times", not the recommended option). A failed
#: episode is played again up to three times on the same seed, four attempts in all, then it is missing.
MAX_ATTEMPTS = 4


# ====================================================================== bodies
def make_body(ref: str, caps: Any, seed: int, *, coach: bool) -> Any:
    """``acceptance_v2.make_body_v2`` for the registered bodies, unchanged."""
    if (ref == COACH_V2_REF and coach) or (ref == RANDOM_REF and not coach):
        from ..acceptance_v2 import make_body_v2
        return make_body_v2("coach" if coach else "random", caps, seed)
    mod, cls = ref.split(":")
    C = getattr(importlib.import_module(mod), cls)
    return C(caps, seed=seed, keep_trace=True) if coach else C(caps, seed=seed)


def import_measuring_code(plan: Mapping[str, Any]) -> None:
    """P2-2. Import every module that measures before the provenance list is taken, so the list of
    the first launch is complete and equal between the bodies."""
    from .. import acceptance, acceptance_v2  # noqa: F401
    for b in plan.get("bodies") or []:
        importlib.import_module(str(b["ref"]).split(":")[0])
        if b.get("module"):                      # a body's coach module the wrapper imports lazily (S3 check)
            importlib.import_module(str(b["module"]))
    from . import evaluate3  # noqa: F401
    if plan.get("round", 0) >= 2:
        from .. import acceptance_v4, handicap_conditions, held_fixes, meter_v4  # noqa: F401
        from . import round2  # noqa: F401


def check_bugs_modules() -> list[str]:
    """ufa.bugs modules loaded beyond the fixed set the pinned acceptance module pulls in."""
    return sorted(m for m in sys.modules if (m == "ufa.bugs" or m.startswith("ufa.bugs."))
                  and m not in BUGS_MODULES_VIA_ACCEPTANCE)


ADAPTER_REPORT_ATTRS = ("_manifest", "build_info", "progs_sha256", "_game", "_work", "game_dir", "_site", "armed",
                        "_bugs")


def adapter_report(inner: Any) -> dict[str, Any]:
    out = {}
    for a in ADAPTER_REPORT_ATTRS:
        if hasattr(inner, a):
            v = getattr(inner, a)
            try:
                json.dumps(v, default=str)
                out[a] = v if isinstance(v, (dict, list, int, float, bool, type(None))) else str(v)
            except Exception:                                    # noqa: BLE001
                out[a] = repr(v)[:200]
    return out


def _fold(p: str) -> str:
    """Review P2-1. Windows drive paths compare without case, guest paths are case sensitive."""
    c = H.canon(p)
    return c if H.is_guest(c) else c.lower()


def _inside_roots(c: str, trees: list[str]) -> bool:
    roots = [_fold(t) for t in trees]
    c = _fold(c)
    return any(c == r or c.startswith(r + "/") for r in roots)


def real_path_below(cover: str, target: str) -> bool:
    """Review P1-2 of 2026-11-15. A cover by path is a cover by content only when the tree hash of the cover reads
    the target's content. The tree hash records a link by its text and never follows it, so every part of the way
    from the cover down to the target, the cover and the target included, must be a real folder (the target may
    also be a plain file), with no symbolic link, junction or other reparse point. Guest paths are not read from the
    host, so they are never counted as covered, which fails closed (the target then needs its own hash pin)."""
    import stat as _stat
    cov, tc = H.canon(cover), H.canon(target)
    if H.is_guest(cov) or H.is_guest(tc):
        return False
    if not (tc.lower() == cov.lower() or tc.lower().startswith(cov.lower() + "/")):
        return False
    rest = [x for x in tc[len(cov):].split("/") if x]
    if any(x in (".", "..") for x in rest):
        return False
    way = [cov]
    for x in rest:
        way.append(way[-1] + "/" + x)
    for i, q in enumerate(way):
        try:
            st = os.lstat(q)
        except OSError:
            return False
        if _stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
            return False
        if os.path.isjunction(q) if hasattr(os.path, "isjunction") else False:
            return False
        last = i == len(way) - 1
        if not (_stat.S_ISDIR(st.st_mode) or (last and _stat.S_ISREG(st.st_mode))):
            return False
    return True


def report_problems(report: Mapping[str, Any], trees: list[str]) -> list[str]:
    """Section 17.4 step 7, where the adapter exposes a build identity. A path the adapter reports as the
    build it runs (``_game``, ``_work``, ``game_dir``, ``_site``) must equal a named hook only root or lie
    inside one (a parent of a root is refused, P1-2). Nothing may be armed. Section 31: a path of the
    adapter's own hook manifest (``_manifest``) outside the named roots is not refused here, it goes to
    ``manifest_paths_outside`` and the content proof of ``outside_tree_row``. An adapter that exposes
    nothing passes here, and the tree hashes are the real guard."""
    bad = []
    for k in ("_game", "_work", "game_dir", "_site"):
        v = report.get(k)
        if isinstance(v, str) and ("/" in v or "\\" in v):
            if trees and not _inside_roots(v, trees):
                bad.append(f"the adapter reports {k} {v}, outside the named hook only trees")
    for k in ("armed", "_bugs"):
        if report.get(k):
            bad.append(f"the adapter reports {k} {report[k]}")
    return bad


def manifest_paths_outside(report: Mapping[str, Any], trees: list[str]) -> list[str]:
    """Section 31 item 1. The paths of the adapter's own hook manifest that lie outside every named hook only
    root, in canonical form: the shipped clone a hook copy is made from, or the adapter's default hook copy."""
    out: list[str] = []
    m = report.get("_manifest")
    if isinstance(m, dict) and trees:
        for v in m.values():
            if isinstance(v, str) and ("/" in v or "\\" in v) and not _inside_roots(v, trees):
                c = H.canon(v)
                if c not in out:
                    out.append(c)
    return out


def tree_record_ok(t: Mapping[str, Any], sha: str | None) -> bool:
    """A hook only root hashes as its record (the rule of ``launch_check``, LF ends of a repository file
    included)."""
    rec = t.get("recorded_sha256")
    if not rec or not sha:
        return False
    return sha == rec or (sha == t.get("recorded_lf_sha256") and str(t["path"]).startswith(REPO_TOKEN))


def outside_tree_row(path: str, gp: Mapping[str, Any], *, hasher=H.hash_any, scanner=H.scan_any,
                     gitter=None) -> tuple[dict[str, Any], list[str]]:
    """Section 31 item 1. A path of the adapter's hook manifest outside the named roots is accepted only by
    its content, by the registered tree rule. (i) Its tree hash equals the record of a named hook only root
    of the game, so it is a copy of the hook only build. Or (ii) a marker scan of every file finds none of
    the markers ``UFA-BUG``, ``UFA-SAB`` and ``UFA_BUGS``, no file was too big to scan, and its hash is then
    pinned: equal across the smoke's launches, recorded in the pin sheet at ``name``, and equal to that pin
    at every launch of the round. Returns the row and the reasons it is refused."""
    hv = hasher(path)
    sha = (hv or {}).get("sha256")
    row: dict[str, Any] = {"path": path, "kind": (hv or {}).get("kind"), "sha256": sha,
                           "files": (hv or {}).get("files")}
    if sha is None:
        return row, [f"the adapter reports {path}, which is missing or cannot be hashed"]
    same = [t["path"] for t in gp.get("hook_only_trees") or [] if tree_record_ok(t, sha)]
    if same:
        row["accepted_by"] = f"same content as the named hook only root {same[0]} (section 31 item 1 (i))"
        return row, []
    scan = scanner(path, OUTSIDE_MARKERS, None) if scanner is H.scan_any else scanner(path, OUTSIDE_MARKERS)
    if scan is None:
        return row, [f"the marker scan of {path}, which the adapter reports, could not run"]
    hits = {k: v[:5] for k, v in (scan.get("hits") or {}).items() if v}
    row.update(marker_hits=hits, files_scanned=scan.get("files_scanned"), files_too_big=scan.get("files_too_big"),
               files_unreadable=scan.get("files_unreadable"))
    if hits:
        return row, [f"the adapter reports {path}, outside the named roots, and it holds markers {hits}"]
    if scan.get("files_too_big"):
        return row, [f"the adapter reports {path}, outside the named roots, and {scan['files_too_big']} of its "
                     "files are too big for the marker scan"]
    if scan.get("files_unreadable") or "files_unreadable" not in scan:
        return row, [f"the adapter reports {path}, outside the named roots, and {scan.get('files_unreadable')} of "
                     "its files could not be read by the marker scan (section 32 item 5)"]
    facts = (gitter or git_facts)(path, hasher)
    row["git"] = facts
    if facts.get("work_tree") and not facts.get("tracked_clean"):
        return row, [f"the adapter reports {path}, a git checkout whose tracked files differ from its HEAD "
                     f"{facts.get('head')}: {facts.get('tracked_changes', [])[:5]} (section 32 item 5)"]
    if facts.get("work_tree"):
        row["accepted_by"] = (f"(ii) git checkout at HEAD {facts.get('head')} with every tracked file as committed, "
                              f"{len(facts.get('local_entries') or [])} ignored or untracked entries built or "
                              "installed locally and not proven against upstream, no marker in any file, every file "
                              "read, hash pinned (section 32 item 5)")
    else:
        row["accepted_by"] = ("(ii) not a git checkout, not proven against upstream, no marker in any file, every file "
                              "read, hash pinned (section 32 item 5)")
    return row, []


def git_facts(path: str, hasher=H.hash_any) -> dict[str, Any]:
    """Section 32 item 5. What git can prove about a host tree outside the named roots: whether it lies in a git
    work tree, its HEAD, whether every tracked file under it equals HEAD, and the entries under it that git
    ignores or does not track, each hashed by the tree rule and labelled as not proven against upstream. Every git
    call carries ``--no-optional-locks`` (section 33), so git never rewrites the shipped clone's index."""
    c = H.canon(path)
    if H.is_guest(c):
        return {"work_tree": False, "note": "a guest path, git facts not read"}
    base = c if Path(c).is_dir() else str(Path(c).parent)
    if not Path(base).is_dir():
        return {"work_tree": False}
    top = git("--no-optional-locks", "rev-parse", "--show-toplevel", cwd=Path(base))
    if top.returncode != 0:
        return {"work_tree": False}
    head = git("--no-optional-locks", "rev-parse", "HEAD", cwd=Path(base)).stdout.strip()
    st = git("--no-optional-locks", "status", "--porcelain=v1", "--untracked-files=normal", "--ignored=traditional", "--", ".",
             cwd=Path(base))
    if st.returncode != 0:
        return {"work_tree": True, "head": head, "tracked_clean": False, "tracked_changes": ["git status failed"]}
    tracked, local = [], []
    topdir = H.canon(top.stdout.strip())
    for line in st.stdout.splitlines():
        code, rp = line[:2], line[3:].strip().strip('"')
        if code in ("!!", "??"):
            local.append({"path": f"{topdir}/{rp}".rstrip("/"), "kind": "ignored" if code == "!!" else "untracked"})
        else:
            tracked.append(line)
    for e in local:
        e["sha256"] = (hasher(e["path"]) or {}).get("sha256")
        e["note"] = "built or installed locally, not proven against upstream"
    return {"work_tree": True, "toplevel": topdir, "head": head, "tracked_clean": not tracked,
            "tracked_changes": tracked[:50], "local_entries": local}


# ====================================================================== failure kinds
def failure_kind(exc: BaseException, phase: str) -> str:
    """Told from the exception and the phase only, never from an episode's numbers."""
    if isinstance(exc, MemoryRefusal):
        return "memory"
    if isinstance(exc, GameCrash):
        return "game"
    if isinstance(exc, InstrumentFault):
        return "instrument"
    t = (type(exc).__name__ + " " + str(exc)).lower()
    if isinstance(exc, (TimeoutError, socket.timeout)) or "timed out" in t or "timeout" in t:
        return "timeout"
    if phase == "launch":
        return "launch"
    if isinstance(exc, (ConnectionError, EOFError, BrokenPipeError)) or any(
            w in t for w in ("exited", "died", "not running", "connection", "closed", "no reply", "eof",
                             "crash", "game error", "process")):
        return "game"
    return "driver"


# ====================================================================== state folder manifests (P1-10)
#: Config keys whose folders the adapter hands to the game (homes, prefixes). A change there between
#: launches can carry state from one body to the other, so it makes the game VOID.
STATE_KEYS_VOID = ("home", "home_dir", "wine_prefix")
#: Config keys that name logs. A change is reported and does not void.
STATE_KEYS_REPORT = ("logs", "log_path", "log_dir")


def state_folders(gp: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The folders a game gets only a manifest for (path, size and modified time, hashed). Each hook
    only root again in full, so that the folders the tree rule skips (.cache, .godot, xdg,
    app_userdata and the like) are covered, and every home, prefix and log folder its config names."""
    out = []
    for t in gp.get("hook_only_trees") or []:
        out.append({"path": resolve(t["path"]), "why": "hook only root, the folders the tree hash skips included",
                    "on_change": "void"})
    cfg = gp.get("launch_config") or {}
    for k in STATE_KEYS_VOID + STATE_KEYS_REPORT:
        v = cfg.get(k)
        if isinstance(v, str) and ("/" in v or "\\" in v):
            p = H.canon(v)
            if k == "log_path":
                p = p.rsplit("/", 1)[0]
            out.append({"path": p, "why": f"config key {k}", "on_change": "void" if k in STATE_KEYS_VOID else
                        "report"})
    return out


#: Section 26, P0-1. Where the snapshot of a game's writable state lives, per round, on each side.
STATE_HOST_ROOT = OUT_ROOT / "state-snapshots"
STATE_GUEST_ROOT = "/root/ufa-coach-v3-state"
#: Section 31 item 2. Snapshots under the rule of section 31 (a hook only root copied whole) live in their
#: own generation folder. The snapshots written under sections 26 to 30 stay where they are, unedited.
STATE_GENERATION = "s31"


class RetryRefused(Refused):
    """Section 26.5 read after the restore of section 32 item 1. Raised out of the smoke, no record is written."""


class StateNotRestorable(RuntimeError):
    """Section 26. The game's written state could not be put back to its snapshot."""


def state_sides(rnd: int, game: str, folders: list[dict[str, Any]],
                host_root: Path | None = None) -> dict[str, tuple[str, list[list[str]]]]:
    """The VOID kind state folders of a game, by side, each with its snapshot root and its mode. Section 31:
    a hook only root is copied whole ("hook"), so a pinned file the launch rewrites is put back, and a home
    or a prefix is copied whole ("all")."""
    out: dict[str, tuple[str, list[list[str]]]] = {}
    for f in folders:
        if f["on_change"] != "void":
            continue
        side = "guest" if H.is_guest(f["path"]) else "host"
        root = (f"{STATE_GUEST_ROOT}/{STATE_GENERATION}/round{rnd}/{game}" if side == "guest"
                else str((host_root or STATE_HOST_ROOT) / STATE_GENERATION / f"round{rnd}" / game))
        mode = "hook" if str(f.get("why", "")).startswith("hook only root") else "all"
        out.setdefault(side, (root, []))[1].append([f["path"], mode])
    return out


def state_call(rnd: int, game: str, folders: list[dict[str, Any]], op: str, state_any=None,
               host_root: Path | None = None) -> dict[str, Any]:
    """Run one state operation on every side. ``ok`` only when every side says ok."""
    fn = state_any or H.state_any
    sides = {}
    for side, (root, fl) in state_sides(rnd, game, folders, host_root).items():
        r = fn(op, fl, root)
        sides[side] = r if r is not None else {"ok": False, "why": f"the {side} state operation did not answer"}
    return {"op": op, "at": now(), "ok": all(v.get("ok") for v in sides.values()), "sides": sides}


def snapshot_exists(rnd: int, game: str, folders: list[dict[str, Any]], state_any=None,
                    host_root: Path | None = None) -> bool:
    fn = state_any or H.state_any
    return all((fn("diff", fl, root) or {}).get("why") != "no snapshot"
               for root, fl in state_sides(rnd, game, folders, host_root).values())


def manifests(folders: list[dict[str, Any]], skip_dirs: tuple[str, ...] = ("logs", "log")) -> dict[str, Any]:
    """A manifest per folder, path, size and modified time of every file. Log folders inside a hook root
    are left out, a game writes them on every run."""
    out = {}
    for f in folders:
        sd = skip_dirs if f["on_change"] == "void" else ()
        out[f["path"]] = H.manifest_any(f["path"], sd)
    return out


def manifest_changes(before: Mapping[str, Any], after: Mapping[str, Any],
                     folders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per folder, the paths changed, added and removed (closure N1). No file content is read."""
    kind = {f["path"]: f["on_change"] for f in folders}
    out = []
    for p, b in before.items():
        a = after.get(p)
        if (b or {}).get("sha256") == (a or {}).get("sha256"):
            continue
        d = H.manifest_diff(b, a)
        out.append({"path": p, "on_change": kind.get(p, "report"), **d})
    return out


def volatile_from_smoke(changes: list[dict[str, Any]]) -> dict[str, Any]:
    """Closure N1. The files and folders a game itself wrote or changed during its no op smoke, per
    folder. A folder counts as written by the game when a file directly in it was written, the root
    itself excepted, so that a file at the top of a root covers only itself."""
    out: dict[str, Any] = {}
    for c in changes or []:
        paths = list(c.get("changed") or []) + list(c.get("added") or []) + list(c.get("removed") or [])
        dirs = sorted({x.rsplit("/", 1)[0] for x in paths if "/" in x})
        out[c["path"]] = {"files": sorted(paths), "dirs": dirs}
    return out


_DIGITS = re.compile(r"[0-9]+")


def normalised_written_set(paths: list[str]) -> list[str]:
    """Section 31 item 4. The written set of a smoke launch for the comparison of section 26.1 item 3. In
    each written path, after the folder part ``<folder>::``, every maximal run of digits becomes ``#``, and
    the result is taken as a set. So a name that carries a time, a date, a process id or a running count
    compares equal across launches, and a launch of two episodes that writes one more numbered file than a
    launch of one episode compares equal too. The rule is the same for every game."""
    out = set()
    for p in paths:
        head, sep, tail = p.partition("::")
        out.add(head + sep + _DIGITS.sub("#", tail) if sep else _DIGITS.sub("#", p))
    return sorted(out)


def _split_written(p: str) -> tuple[str, str]:
    head, sep, tail = p.partition("::")
    return (head + sep, tail) if sep else ("", p)


def written_sets_agree(w1: list[str], w2: list[str]) -> tuple[bool, dict[str, Any]]:
    """Section 32 item 7, replaces the digit rule of 31.1 item 4. A path's template is the path with every run of
    digits read as ``#``. The written sets of the two smoke launches agree when (1) their sets of templates are
    equal, (2) for each template launch 2 wrote no more names than launch 1, and (3) every name of launch 2 that
    launch 1 did not write differs from every launch 1 name of its template first in a run of digits at least
    6 digits long (a date, a time or an epoch). A short counter that moved is caught."""
    def tpl(p: str) -> str:
        h, t = _split_written(p)
        return h + _DIGITS.sub("#", t)
    t1: dict[str, set] = {}
    t2: dict[str, set] = {}
    for p in w1:
        t1.setdefault(tpl(p), set()).add(p)
    for p in w2:
        t2.setdefault(tpl(p), set()).add(p)
    info: dict[str, Any] = {"templates_only_in_1": sorted(set(t1) - set(t2))[:20],
                            "templates_only_in_2": sorted(set(t2) - set(t1))[:20], "more_names_in_2": [],
                            "renamed_accepted": [], "renamed_refused": []}
    ok = set(t1) == set(t2)
    for k in sorted(set(t1) & set(t2)):
        if len(t2[k]) > len(t1[k]):
            ok = False
            info["more_names_in_2"].append(k)
        for n2 in sorted(t2[k] - t1[k]):
            r2 = _DIGITS.findall(_split_written(n2)[1])
            good = True
            for n1 in t1[k]:
                r1 = _DIGITS.findall(_split_written(n1)[1])
                first = next((i for i, (a, b) in enumerate(zip(r1, r2)) if a != b), None)
                if first is None or len(r2[first]) < 6:
                    good = False
                    break
            (info["renamed_accepted"] if good else info["renamed_refused"]).append(n2)
            ok = ok and good
    return ok, info


def is_volatile(path: str, vol: Mapping[str, Any] | None) -> bool:
    if not vol:
        return False
    if path in (vol.get("files") or []):
        return True
    return any(path == d or path.startswith(d + "/") for d in vol.get("dirs") or [])


# ====================================================================== the game run
class GameRun:
    """Everything one ``run --round N --game G`` does. Resumable at cell granularity. A cell is one
    body, group and episode (section 9; the pair rule of 23.4 is withdrawn in 24.3)."""

    def __init__(self, rnd: int, game: str, plan: Mapping[str, Any], sheet: Mapping[str, Any] | None, *,
                 out_root: Path | None = None, adapter_factory: Callable[[], Any] | None = None,
                 memory: Callable[..., dict[str, Any]] | None = None, log: Callable[[str], None] | None = None,
                 check_machine: bool = True, hasher=H.hash_any, max_steps: int | None = None,
                 bugs_guard: bool = True, manifester=None, state_any=None, scanner=H.scan_any,
                 hook_eol_check: bool = True, linker=None, many=None, real_below=None,
                 screen_free: bool = False, started_by: str = "person",
                 screen_confirmation: str | None = None) -> None:
        self.screen_free = bool(screen_free)
        self.screen_confirmation = screen_confirmation
        self.started_by = started_by
        self.linker = linker or H.links_any
        self.state_any = state_any
        self.scanner = scanner
        self.outside_seen: dict[str, dict[str, Any]] = {}
        #: the reported outside trees whose pin check passed in the current launch (run mode), read and cleared
        #: by link_identity, which the launch calls after every outside_identity
        self.outside_pinned_now: set[str] = set()
        #: review P1-2, the check that the way from a cover down to a link target holds real folders only
        self.real_below = real_below or real_path_below
        self.links_seen: dict[str, Any] | None = None
        self.link_targets_seen: dict[str, Any] = {}
        self.link_rows: list[dict[str, Any]] | None = None
        self.many = many or H.many_any
        self.hook_eol_check = hook_eol_check
        self.state_host_root = (out_root or OUT_ROOT) / "state-snapshots"
        self.out_root = out_root or OUT_ROOT
        if game not in plan["games"]:
            raise Refused(f"{game} is not in the round {rnd} plan")
        self.rnd, self.game, self.plan, self.sheet = rnd, game, plan, sheet
        self.gp = plan["games"][game]
        if self.gp.get("waits"):
            raise Refused(f"{game} waits and is not run: {self.gp['waits']}")
        if sheet is not None and game in (sheet.get("waiting") or {}):
            raise Refused(f"{game} waits in the pin sheet and is not run: {sheet['waiting'][game].get('waits')}")
        if plan.get("kind") == "development":
            # Round 2: the held out group is released (student, 2026-11-15), only parked games are refused
            why = development_refusal(game) if rnd < 2 else _round2().development_refusal_r2(game)
            if why and rnd >= 2:
                from . import outing as O               # section 19.5 lifted for readings only practice (H103 ruling)
                if O.parked_practice_allowed(plan, game):
                    why = None
            if why:
                raise Refused(why)
        # change B: a game may skip a body of the plan (the no hint copy runs in the hint games only)
        skip = set((((plan.get("games") or {}).get(game)) or {}).get("skip_bodies") or ())
        if skip:                                    # review section 29, P2-BV: only a check round with route hints
            from . import outing as O
            if not (plan.get("outing") and O.is_check(rnd) and O.check_cfg(rnd).get("hints")):
                raise Refused(f"{game}: skip_bodies is a key of the practice round with route hints only")
        self.bodies = [b for b in plan["bodies"] if b["name"] not in skip]
        self.dir = out_dir(rnd, game, out_root)
        self.round_dir = out_dir(rnd, None, out_root)
        self.adapter_factory = adapter_factory
        self.memory = memory
        self.log = log or (lambda m: print(time.strftime("%H:%M:%S"), f"[r{rnd}/{game}]", m, flush=True))
        self.check_machine = check_machine
        self.bugs_guard = bugs_guard          # off only in tests that share a process with ufa.bugs tests
        self.hasher = hasher
        self.manifester = manifester or manifests
        self.max_steps = max_steps or plan["step_cap"]
        self.ep_path = self.dir / "episodes.json"
        self.att_path = self.dir / "attempts.jsonl"
        self.sheet_sha = sheet.get("_sha256") if isinstance(sheet, dict) else None
        self.folders = state_folders(self.gp)

    # ---------------------------------------------------------------- files
    def load(self) -> dict[str, Any]:
        if self.ep_path.exists():
            return json.loads(self.ep_path.read_text(encoding="utf-8"))
        return {"game": self.game, "round": self.rnd,
                "plan_lf_sha256": (text_hashes(plan_path(self.rnd)) or {}).get("lf"),
                "pinsheet_sha256": self.sheet_sha,
                "rules_sha256": norm_sha("ufa/coach/acceptance_rules.json"),
                "rules3_sha256": norm_sha("ufa/coach/acceptance_rules_v3.json"),
                "coach": self.plan["coach"], "random": self.plan["random"], "bodies": self.bodies,
                "coach_sha256": self.plan["coach"]["sha256"], "coach_version": None,
                "humanlike_layer": self.plan["humanlike_layer"], "groups": self.gp["groups"],
                "launch_mode": self.gp["launch_mode"], "launch_config": self.gp["launch_config"],
                "state_folders": self.folders,
                "episodes": [], "superseded": [], "launches": [], "missing": [], "playability_failures": [],
                **({"meter": self.plan.get("meter"), "rules4_sha256": norm_sha("ufa/coach/acceptance_rules_v4.json"),
                    "episodes_per_group": int(self.plan.get("episodes_per_group") or EPISODES),
                    **({"outing": True, "outing_note": "a diagnostic record, never a round result"}
                       if self.plan.get("outing") else {})}
                   if self.rnd >= 2 else {}),
                "state_changes": []}

    def save(self, rec: Mapping[str, Any]) -> None:
        write_json_atomic(self.ep_path, rec)

    def attempts(self) -> list[dict[str, Any]]:
        if not self.att_path.exists():
            return []
        return [json.loads(l) for l in self.att_path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def add_attempt(self, row: Mapping[str, Any]) -> None:
        self.att_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.att_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(row), default=str) + "\n")

    def ledger(self, row: Mapping[str, Any]) -> None:
        """P2-8. A round level line for every launch, outside the game folder."""
        self.round_dir.mkdir(parents=True, exist_ok=True)
        with open(self.round_dir / "LAUNCH-LEDGER.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"game": self.game, **dict(row)}, default=str) + "\n")

    def ledger_rows(self) -> list[dict[str, Any]]:
        p = self.round_dir / "LAUNCH-LEDGER.jsonl"
        if not p.exists():
            return []
        return [r for r in (json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip())
                if r.get("game") == self.game]

    def beat(self, **kw: Any) -> None:
        write_json_atomic(self.dir / "heartbeat.json", {"at": now(), "t": time.time(), "pid": os.getpid(), **kw})

    def stop_requested(self, body_boundary: bool) -> str | None:
        """STOP ends the run at the next cell. STOP-AT-BODY, which turn taking uses, ends it only where
        one body's run of cells ends, so turn taking never splits a body's launch (P1-5)."""
        if (self.round_dir / "STOP").exists() or (self.dir / "STOP").exists():
            return "STOP file"
        if body_boundary and (self.round_dir / "STOP-AT-BODY").exists():
            return "STOP-AT-BODY file at a body boundary"
        return None

    # ---------------------------------------------------------------- cells
    def cells(self) -> list[tuple[str, int, int]]:
        n = int(self.plan.get("episodes_per_group") or EPISODES)
        return [(b["name"], g, k) for b in self.bodies for g in self.gp["groups"] for k in range(n)]

    def body_spec(self, name: str) -> Mapping[str, Any]:
        return next(b for b in self.bodies if b["name"] == name)

    @staticmethod
    def cell_id(c: tuple[str, int, int]) -> str:
        return f"{c[0]}_g{c[1]}_e{c[2]}"

    @staticmethod
    def ep_seed(c: tuple[str, int, int]) -> int:
        return S.episode_seed(c[1], c[2])

    def launch_seed(self, c: tuple[str, int, int]) -> int:
        if self.gp["launch_mode"] == "episode":
            return S.launch_seed_episode(self.ep_seed(c))
        return S.launch_seed_body(self.gp["groups"][0])

    def failures(self, c: tuple[str, int, int]) -> list[dict[str, Any]]:
        """Failed attempts of this cell, one body, group and episode (section 9, closure N3)."""
        cid = self.cell_id(c)
        return [a for a in self.attempts() if a.get("cell") == cid and a.get("result") == "failed"]

    def recover_inflight(self, rec: dict[str, Any]) -> None:
        """A cell in flight when the process died is a failed attempt (machine fault)."""
        p = self.dir / "inflight.json"
        if not p.exists():
            return
        inf = json.loads(p.read_text(encoding="utf-8"))
        done = {(e["arm"], e["group"], e["episode"]) for e in rec["episodes"]}
        c = (inf["body"], inf["group"], inf["episode"])
        if c not in done:
            self.add_attempt({"cell": self.cell_id(c), "attempt": inf.get("attempt"), "result": "failed",
                              "kind": "interrupted", "error": "the process ended while the cell was in flight",
                              "at": now(), "launch_id": inf.get("launch_id")})
            self.set_aside(c, inf.get("attempt"))
        p.unlink(missing_ok=True)

    def set_aside(self, c: tuple[str, int, int], attempt: Any) -> None:
        """A failed attempt's files move to attempts/ and are never deleted."""
        cid = self.cell_id(c)
        dest = self.dir / "attempts" / f"{cid}-a{attempt}"
        for sub in ("streams", "traces"):
            d = self.dir / sub
            for f in (d.glob(f"{cid}.*") if d.exists() else []):
                dest.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(dest / f.name))

    def pending(self, rec: Mapping[str, Any]) -> list[tuple[str, int, int]]:
        done = {(e["arm"], e["group"], e["episode"]) for e in rec["episodes"]}
        missing = {tuple(m["cell_t"]) for m in rec.get("missing", [])}
        return [c for c in self.cells() if c not in done and c not in missing]

    def mark_missing_if_spent(self, rec: dict[str, Any], c: tuple[str, int, int]) -> bool:
        """``MAX_ATTEMPTS`` failed attempts make the cell missing (section 9 as changed by section 27). The
        other body's cell stands. A plan may lower the count with ``max_attempts`` (the checks: 2).

        Review P2-M, in the record's words: one repeat per game, then hold. The crash hold of sections 26 and 28
        (CRASH_HOLD abnormal game deaths) counts every crash of the GAME, so a later cell's first crash holds the
        game without a repeat of its own."""
        fails = self.failures(c)
        if len(fails) < int(self.plan.get("max_attempts") or MAX_ATTEMPTS):   # the S3 check: one repeat
            return False
        if any(tuple(m["cell_t"]) == tuple(c) for m in rec.get("missing", [])):
            return True
        kinds = [f.get("kind") for f in fails]
        row = {"cell": self.cell_id(c), "cell_t": list(c), "failures": kinds, "at": now()}
        if all(k == "game" for k in kinds):
            row["playability_failure"] = True
            rec.setdefault("playability_failures", []).append(row["cell"])
        rec.setdefault("missing", []).append(row)
        self.save(rec)
        self.log(f"{row['cell']} missing after {len(kinds)} failed attempts {kinds}")
        return True

    # ---------------------------------------------------------------- one launch
    def _adapter(self) -> Any:
        if self.adapter_factory is not None:
            return self.adapter_factory()
        from ...registry import load_adapter_class
        return load_adapter_class(str(ADAPTERS / self.game / "adapter.py"))()

    def _memory(self) -> dict[str, Any]:
        if self.memory is not None:
            return self.memory()
        from ...pilot.memcheck import wait_for_memory
        return wait_for_memory(log=self.log)

    def preflight(self) -> dict[str, Any]:
        """Everything that is checked before a game process exists. A refusal here starts no process,
        so it is never an attempt of a cell (section 23, P1-14)."""
        bad = env_problems()
        if bad:
            raise Refused("launch refused: " + "; ".join(bad))
        cfg = dict(self.gp["launch_config"])
        bad = config_problems(cfg, self.gp.get("key_kinds"))
        if bad:
            raise Refused(f"launch config refused: {bad}")
        mem = self._memory()
        self.log(f"memory gate {mem}")
        if not mem.get("passed"):
            raise MemoryRefusal(f"memory gate refused before any game process: {mem}")
        return mem

    def launch(self, rec: dict[str, Any], launch_seed: int, launch_id: str,
               mem: Mapping[str, Any] | None = None) -> tuple[Any, Any, Any, float]:
        from ...aim import AimMacro
        from ...humanlike_v1_1 import LAYERS, make_layer
        if mem is None:
            mem = self.preflight()
        cfg = dict(self.gp["launch_config"])
        version = self.plan["humanlike_layer"]
        r2 = self.rnd >= 2
        if r2:
            # Round 2: the effective fix groups (plan groups less the auditor's held groups) and the cleared keys
            held = _round2_held(self.plan)
            cfg = _round2().launch_config(self.game, self.gp, held)
        if self.hook_eol_check:
            eol_bad = hook_eol_problems(self.game)
            if eol_bad:
                raise Refused(f"hook line ends refused (section 32 item 4): {eol_bad}", EXIT_PIN)
        import_measuring_code(self.plan)
        adapter = self._adapter()
        layer = make_layer(adapter, {"humanlike_layer": version}, aim_seed=launch_seed)
        if type(layer) is not LAYERS[version]:
            raise Refused(f"make_layer gave {type(layer).__name__}, not exactly LAYERS[{version!r}]")
        t0 = time.time()
        try:
            layer.launch(launch_seed, cfg)
            caps = layer.capabilities()
            if "adapter_fixes" in caps and not r2:
                raise Refused(f"the capabilities carry an adapter_fixes mark {caps['adapter_fixes']}")
            hl = caps.get("humanlike_layer") or {}
            if version == "1.1" and hl.get("version") != "1.1":
                raise Refused(f"layer version 1.1 asked, the capabilities report {hl.get('version')!r}")
            if version == "1.0" and "version" in hl:
                raise Refused(f"layer version 1.0 asked, the capabilities report version {hl.get('version')!r}")
            upm = caps.get("units_per_m")
            upm = float(upm) if isinstance(upm, (int, float)) and upm > 0 else 1.0
            geo = AimMacro().configure(caps)
            rep = adapter_report(adapter)
            named = [resolve(t["path"]) for t in self.gp.get("hook_only_trees") or []]
            bad = report_problems(rep, named)
            outside_rows = []
            for opath in manifest_paths_outside(rep, named):
                orow, owhy = self.outside_identity(opath)
                outside_rows.append(orow)
                bad += owhy
            root_links, lbad = self.link_identity()
            bad += lbad
            if not lbad and self.sheet is None and self.link_rows is None:
                self.link_rows = root_links["outside"]
            if bad:
                raise Refused(f"build identity refused: {bad}")
            extra_bugs = check_bugs_modules() if self.bugs_guard else []
            if extra_bugs:
                raise Refused(f"ufa.bugs modules loaded beyond the fixed set: {extra_bugs}")
            inner_caps = adapter.capabilities() if hasattr(adapter, "capabilities") else None
            rec_cfg = cfg
            if r2:
                # relay section 4: check the groups, seal the full capabilities, keep only the redacted form
                from .. import held_fixes as HF
                bodies = [b["name"] for b in self.plan.get("bodies") or []]
                hashes = _round2().condition_hashes(self.game, gp=self.gp, hasher=self.hasher)
                # review P2-1: once per launch, the conditions checked for every body the plan names
                caps_red = _round2().after_launch(self.game, self.gp, held, caps, launch_id=launch_id, arms=bodies,
                                                  hashes=hashes)
                if inner_caps is not None:
                    inner_caps = HF.redact_caps(self.game, inner_caps, self.gp["adapter_fix_groups"], held)
                caps = caps_red
                rec_cfg = _round2().recorded_config(self.game, self.gp, held, cfg)
            code = H.imported_code()
            lr = {"launch_id": launch_id, "at": now(), "launch_seed": launch_seed, "config": rec_cfg,
                  "wall_s": round(time.time() - t0, 1), "memory": dict(mem), "layer_class": type(layer).__name__,
                  "layer_version": version, "capabilities": caps, "inner_capabilities": inner_caps,
                  "units_per_m": upm, "units_per_m_declared": caps.get("units_per_m"),
                  "humanlike_active": getattr(layer, "supported", None),
                  "humanlike_reason": getattr(layer, "reason", None), "adapter_report": rep,
                  "build_identity_exposed": bool(rep), "reported_outside_trees": outside_rows,
                  "root_links": root_links,
                  "build_pin": ((self.sheet or {}).get("games") or {}).get(self.game),
                  "pinsheet_sha256": self.sheet_sha, "environment": env_record(),
                  "pinsheet_addendum": (self.sheet or {}).get("_addendum"),
                  "driver_state": driver_digest(),
                  "reported_differences": reported_differences(self.sheet, self.rnd),
                  "reported_code": {f: (text_hashes(REPO / f) or {}).get("lf") for f in REPORTED_CODE},
                  "imported_code": code, "imported_code_sha256": H.provenance_digest(code),
                  "ufa_bugs_modules_loaded": sorted(m for m in sys.modules if m.startswith("ufa.bugs")),
                  "python": sys.version.split()[0], "interpreter": interpreter_record(),
                  "screen_free_confirmed": self.screen_free, "pid": os.getpid(), "commit": head_commit()}
            write_json_atomic(self.dir / "launches" / f"{launch_id}.json", lr)
            rec["launches"].append({k: lr[k] for k in ("launch_id", "at", "launch_seed", "wall_s", "layer_class",
                                                       "layer_version", "units_per_m", "humanlike_active",
                                                       "imported_code_sha256", "build_identity_exposed")})
            return layer, caps, geo, upm
        except BaseException:
            try:
                layer.close()
            except Exception:                                    # noqa: BLE001
                pass
            raise

    def link_identity(self) -> tuple[dict[str, Any], list[str]]:
        """See ``_link_identity``. The covers passed in this launch are cleared on every way out (review P2-2)."""
        try:
            return self._link_identity()
        finally:
            self.outside_pinned_now = set()

    def _link_identity(self) -> tuple[dict[str, Any], list[str]]:
        """Section 32 item 6. Every link in the named hook only roots, read without following it (a WSL link on
        NTFS is read in the guest). A link whose target lies outside every named root is proven and pinned like a
        manifest path outside the roots (item 1), unless an outside path already proven covers it. The map of
        link texts must equal the first launch's (smoke) or the pin sheet's (run). Returns the map and refusals."""
        named = [resolve(t["path"]) for t in self.gp.get("hook_only_trees") or []]
        links: dict[str, Any] = {}
        bad: list[str] = []
        for r in named:
            if H.path_kind(r) != "tree":
                continue
            got = self.linker(r)
            if got is None:
                bad.append(f"the links of {r} could not be listed (section 32 item 6)")
                continue
            for rl, tgt in sorted(got.items()):
                if tgt is None:
                    bad.append(f"the link {r}/{rl} cannot be read, not even in the guest (section 32 item 6)")
                links[f"{H.canon(r)}::{rl}"] = tgt
        out: dict[str, Any] = {"links": links, "outside": []}
        for key, tgt in links.items():
            if tgt is None:
                continue
            base, rl = key.split("::", 1)
            t = str(tgt)
            for pre in ("\\\\?\\", "\\??\\"):
                if t.startswith(pre):
                    t = t[len(pre):]
            tc = H.canon(t)
            if not (tc.startswith("/") or re.match(r"^[A-Z]:/", tc)):
                parent = (base + "/" + rl).rsplit("/", 1)[0]
                tc = H.canon(os.path.normpath(parent + "/" + tc.replace("\\", "/")).replace("\\", "/"))
            else:
                # review P1-2: an absolute target is normalised too, so a "<cover>/../elsewhere" is not inside
                import posixpath as _pp
                tc = H.canon(_pp.normpath(tc))
            if _inside_roots(tc, named):
                continue
            covered = [q for q in self.outside_seen if _inside_roots(tc, [q])]
            if self.sheet is not None:
                # run mode: covered only by a reported outside tree the pin sheet names that passed its own pin
                # check in this launch, so the target carries no hash pin of its own in the sheet
                sheet_trees = [r.get("path") for r in ((((self.sheet.get("games") or {}).get(self.game) or {})
                                                        .get("reported_outside_trees")) or []) if r.get("path")]
                covered = [q for q in sheet_trees if q in self.outside_pinned_now and _inside_roots(tc, [q])]
                # review P2-6: and the sheet's own row for this target names that same cover
                rows = (((((self.sheet.get("games") or {}).get(self.game) or {}).get("root_links")) or {})
                        .get("outside")) or []
                named_cover = {r.get("target"): r.get("covered_by") for r in rows if "covered_by" in r}
                covered = [q for q in covered if named_cover.get(tc) == q]
            # review P1-2, in the smoke and in the run: a cover by path counts only over real folders
            covered = [q for q in covered if self.real_below(q, tc)]
            if covered:
                out["outside"].append({"link": key, "target": tc, "covered_by": covered[0]})
                continue
            out["outside"].append({"link": key, "target": tc})
        todo = sorted({r["target"] for r in out["outside"] if "covered_by" not in r})
        first = self.sheet is None and self.links_seen is None
        got = self.many(todo, OUTSIDE_MARKERS if first else None) if todo else {}
        pinned = {}
        if self.sheet is not None:
            pl = (((self.sheet.get("games") or {}).get(self.game) or {}).get("root_links")) or {}
            pinned = {r["target"]: r.get("sha256") for r in pl.get("outside") or [] if "covered_by" not in r}
            if pl.get("links") is not None and pl.get("links") != links:
                bad.append("the links in the named roots differ from the pin sheet (section 32 item 6)")
        elif self.links_seen is not None and self.links_seen != links:
            bad.append("the links in the named roots changed between two launches of this game (section 32 item 6)")
        for r in out["outside"]:
            if "covered_by" in r:
                continue
            g = got.get(r["target"]) or {}
            r["kind"], r["sha256"] = g.get("kind"), g.get("sha256")
            if r["sha256"] is None:
                bad.append(f"the link {r['link']} points to {r['target']}, which is missing or cannot be read")
                continue
            if self.sheet is not None:
                if pinned.get(r["target"]) != r["sha256"]:
                    bad.append(f"the link target {r['target']} hashes {r['sha256']} against its pin "
                               f"{pinned.get(r['target'])} (section 32 item 6)")
                continue
            if not first:
                was = self.link_targets_seen.get(r["target"])
                if was != r["sha256"]:
                    bad.append(f"the link target {r['target']} changed between two launches ({was} then {r['sha256']})")
                continue
            sc = g.get("scan") or {}
            hits = {k: v[:5] for k, v in (sc.get("hits") or {}).items() if v}
            r.update(marker_hits=hits, files_scanned=sc.get("files_scanned"), files_unreadable=sc.get("files_unreadable"))
            if not sc or hits or sc.get("files_unreadable") or sc.get("files_too_big"):
                bad.append(f"the link {r['link']} points outside the named roots to {r['target']}, whose marker scan "
                           f"found {hits or 'an unreadable file' if sc else 'nothing it could read'} (section 32 item 6)")
                continue
            r["accepted_by"] = ("(ii) link target outside the named roots, no marker in any byte, every file read, "
                                "hash pinned, not proven against upstream (section 32 item 6)")
        if not bad:
            self.links_seen = links
            if first:
                self.link_targets_seen = {r["target"]: r.get("sha256") for r in out["outside"] if "covered_by" not in r}
        return out, bad

    def outside_identity(self, path: str) -> tuple[dict[str, Any], list[str]]:
        """Section 31 item 1, for one launch. With a pin sheet the path must be pinned there and hash equal to
        its pin. Without one (the smoke) the content proof of ``outside_tree_row`` runs once per game run, and
        every later launch must hash equal to the first."""
        if self.sheet is not None:
            pins = {r.get("path"): r for r in ((((self.sheet.get("games") or {}).get(self.game) or {})
                                                .get("reported_outside_trees")) or [])}
            sha = (self.hasher(path) or {}).get("sha256")
            pin = pins.get(path)
            if pin is None:
                return {"path": path, "sha256": sha}, [f"the adapter reports {path}, outside the named roots, and "
                                                       "the pin sheet holds no pin for it (section 31)"]
            if sha != pin.get("sha256"):
                return dict(pin, sha256_now=sha), [f"the adapter reports {path}, which hashes {sha} against its "
                                                   f"pin {pin.get('sha256')} (section 31)"]
            self.outside_pinned_now.add(path)
            return dict(pin), []
        seen = self.outside_seen.get(path)
        if seen is not None:
            sha = (self.hasher(path) or {}).get("sha256")
            if sha != seen.get("sha256"):
                return dict(seen, sha256_now=sha), [f"the adapter reports {path}, which changed between two "
                                                    f"launches of this game ({seen.get('sha256')} then {sha}, "
                                                    "section 31)"]
            return dict(seen), []
        row, why = outside_tree_row(path, self.gp, hasher=self.hasher, scanner=self.scanner)
        if not why:
            self.outside_seen[path] = row
        return row, why

    # ---------------------------------------------------------------- one episode
    def play(self, rec: dict[str, Any], layer: Any, caps: Any, geo: Any, upm: float,
             c: tuple[str, int, int], launch_id: str, launch_seed: int, attempt: int,
             position: int, stream_name: str | None = None) -> dict[str, Any]:
        if self.plan.get("outing"):
            from . import outing as O
            return O.play_and_record(self, self._play, rec, layer, caps, geo, upm, c, launch_id, launch_seed,
                                     attempt, position, stream_name=stream_name)
        return self._play(rec, layer, caps, geo, upm, c, launch_id, launch_seed, attempt, position,
                          stream_name=stream_name)

    def _play(self, rec: dict[str, Any], layer: Any, caps: Any, geo: Any, upm: float,
              c: tuple[str, int, int], launch_id: str, launch_seed: int, attempt: int,
              position: int, stream_name: str | None = None) -> dict[str, Any]:
        from .. import acceptance as A
        body_name, g, k = c
        cid = stream_name or self.cell_id(c)
        ep_seed = self.ep_seed(c)
        spec = self.body_spec(body_name)
        coach = bool(spec["coach"])
        body = make_body(spec["ref"], caps, ep_seed, coach=coach)
        guard = None
        if coach and self.rnd >= 2:
            guard = body = _round2().CoachGuard(body)
        if coach and self.rnd >= 2:                          # review P2-L: the version of every coach body
            rec.setdefault("coach_versions", {}).setdefault(body_name, _round2().coach_version_of(body))
            if self.plan.get("outing"):                      # review P2-R: the counting wrapper's own version
                from . import outing as O
                wv = O.wrapper_versions(body)
                if wv:
                    rec.setdefault("wrapper_versions", {}).setdefault(body_name, wv)
        if coach and rec.get("coach_version") is None:
            rec["coach_version"] = (_round2().coach_version_of(body) if self.rnd >= 2 else
                                    getattr(sys.modules.get(type(body).__module__), "COACH_VERSION", None))
        sp = self.dir / "streams" / f"{cid}.jsonl.gz"
        tp = self.dir / "traces" / f"{cid}.jsonl.gz" if coach else None
        if tp is not None:
            tp.parent.mkdir(parents=True, exist_ok=True)
        w = StreamWriter(sp, {"game": self.game, "round": self.rnd, "body": body_name, "group": g, "episode": k,
                              "ep_seed": ep_seed, "launch_seed": launch_seed, "launch_id": launch_id,
                              "attempt": attempt, "layer_version": self.plan["humanlike_layer"],
                              "units_per_m": upm, "step_cap": self.max_steps, "pinsheet_sha256": self.sheet_sha})
        if self.rnd >= 2:
            _round2().install_meter(self.plan)
        chk = _round2().step_check(self.game, self.gp) if self.rnd >= 2 else STREAM_CHECKS.get(self.game)
        proxy = RecordingLayer(layer, w, beat=lambda t: self.beat(cell=cid, step=t, attempt=attempt), check=chk)
        proxy.coach_guard = guard
        if self.plan.get("outing"):
            from . import outing as O
            proxy.on_reset = O.note_reset
        cpu0, proc0 = cpu_times(), time.process_time()
        try:
            r = A.run_episode(proxy, body, ep_seed, self.max_steps, geo, upm, tp)
            proxy.finish()
        finally:
            w.close()
            if self.plan.get("outing"):
                from . import outing as O
                O.note_final(proxy._prev)            # the episode's last observation, for the counters

        timing = timing_summary(proxy.step_s, cpu0, cpu_times(), proc0, time.process_time())
        if guard is not None and guard.error is not None:
            r.update(_round2().coach_error_fields(guard, self.game, c))
        why = crash_report(r, proxy.error_events, getattr(layer, "inner", None))
        if why:
            raise GameCrash(why)
        gone = process_gone(getattr(layer, "inner", None))
        if gone is not None:
            r["process_exited_after_normal_end"] = gone
        r.update(arm=body_name, body=body_name, group=g, episode=k, launch_seed=launch_seed, launch_id=launch_id,
                 attempt=attempt, position_in_launch=position, pinsheet_sha256=self.sheet_sha,
                 error_events=proxy.error_events, stream=sp.relative_to(self.dir).as_posix(), stream_rows=w.n,
                 stream_sha256=H.sha256_file(sp), trace=(tp.relative_to(self.dir).as_posix() if tp else None),
                 trace_sha256=(H.sha256_file(tp) if tp and tp.exists() else None), timing=timing,
                 timing_class=self.gp.get("timing_class", "not in the plan"), fire_by_weapon=proxy.fire_by_weapon,
                 pinsheet_addendum_sha256=((self.sheet or {}).get("_addendum") or {}).get("sha256"),
                 reported_map=getattr(proxy, "reported_map", None))
        if self.rnd >= 2:                                    # the effective map record (amendment of 2026-11-17)
            from .. import denominators_r2 as DR
            r["map_check"] = DR.map_check(self.game, self.gp.get("map"), [r["reported_map"]])
        return r

    # ---------------------------------------------------------------- the game
    def run(self) -> dict[str, Any]:
        self.dir.mkdir(parents=True, exist_ok=True)
        lock = self.dir / "run.lock.json"
        if lock.exists():
            try:
                lk = json.loads(lock.read_text(encoding="utf-8"))
            except ValueError:
                lk = {}
            if lk.get("pid") and lk["pid"] != os.getpid() and _pid_alive(int(lk["pid"])):
                raise Refused(f"another run of this game is alive, pid {lk['pid']}", EXIT_BUSY)
        write_json_atomic(lock, {"pid": os.getpid(), "at": now()})
        try:
            with GameLock(self.game, f"run round {self.rnd}", self.out_root):
                return self._run()
        finally:
            lock.unlink(missing_ok=True)

    def _fail(self, rec: dict[str, Any], c: tuple[str, int, int], attempt: int, e: BaseException, phase: str,
              launch_id: Any) -> str:
        kind = failure_kind(e, phase)
        self.add_attempt({"cell": self.cell_id(c), "attempt": attempt, "result": "failed",
                          "kind": kind, "phase": phase, "error": f"{type(e).__name__}: {e}",
                          "trace": traceback.format_exc()[-2000:], "at": now(), "launch_id": launch_id})
        self.log(f"{self.cell_id(c)} {phase} failed ({kind}): {type(e).__name__}: {e}")
        return kind

    def _void(self, rec: dict[str, Any], why: str) -> None:
        """P1-8. Sticky. A game with at least one recorded cell and a changed pin is VOID for good."""
        if rec["episodes"] or rec.get("superseded"):
            if not rec.get("void"):
                rec["void"] = why

    def _pins(self, rec: dict[str, Any], where: str) -> None:
        if self.sheet is None:
            return
        bad = check_pins(self.sheet, self.plan, self.rnd, self.game, self.hasher)
        if bad:
            rec.setdefault("pin_failures", []).append({"at": now(), "where": where, "mismatches": bad})
            self._void(rec, f"a pin differed {where} a run (section 6, VOID): {bad[:3]}")
            if where == "after":
                rec["pins_after_ok"] = False
            self.save(rec)
            raise Refused(f"pins differ {where} the game: " + "; ".join(bad), EXIT_PIN)

    def _state(self, rec: dict[str, Any], where: str) -> None:
        """P1-10 and closure N1. Manifests of the state folders, compared with the last reading, per path.
        A path the game itself wrote during its smoke (``written_by_game`` in the pin sheet) is recorded
        and reported. Any other change in a hook root, home or prefix makes the game VOID. A log folder
        change is reported."""
        now_m = self.manifester(self.folders)
        last_p = self.dir / "state-manifest-last.json"
        last = json.loads(last_p.read_text(encoding="utf-8")) if last_p.exists() else None
        vol = (((self.sheet or {}).get("games") or {}).get(self.game) or {}).get("written_by_game") or {}
        if last is not None:
            for ch in manifest_changes(last, now_m, self.folders):
                paths = ch.get("changed", []) + ch.get("added", []) + ch.get("removed", [])
                own = [x for x in paths if is_volatile(x, vol.get(ch["path"]))]
                other = [x for x in paths if x not in own]
                rec.setdefault("state_changes", []).append(
                    {"at": now(), "where": where, "folder": ch["path"], "on_change": ch["on_change"],
                     "written_by_game_itself": own, "other": other})
                if other and ch["on_change"] == "void":
                    self._void(rec, f"files in {ch['path']} the game did not write in its smoke changed {where} "
                                    f"(closure N1): {other[:5]}")
        write_json_atomic(last_p, now_m)

    def repeat_cell(self) -> tuple[str, int, int]:
        """Section 27. The first confirmation cell of the coach: of the FIRST coach body when a plan has several.

        Review P2-L (recorded reason, 2026-11-17): the repeat asks whether the game replays the same from the same
        seed, a property of the game, its adapter and its seed path, not of the body, so one body answers it. A second
        body's repeat would only add a launch per game. Whether two runs of one body agree on the same seeds is measured
        directly where it matters, by the noise copy B0b of round 34, recorded per game and episode."""
        coach = next(b["name"] for b in self.bodies if b["coach"])
        return (coach, int(self.gp["groups"][0]), 0)

    def _repeat(self, rec: dict[str, Any]) -> str:
        """Section 27, P1-4. The determinism repeat. Played once, after the game's last scored cell, behind
        its own restore and its own launch, on the seeds of the coach's first confirmation cell. It is kept
        under ``rec["repeat"]``, never in ``rec["episodes"]``, so no evaluation reads it. A failed repeat is
        recorded and never retried, and it never counts as an attempt of any scored cell."""
        if rec.get("repeat") is not None:
            return "done"
        c = self.repeat_cell()
        cid = "repeat-" + self.cell_id(c)
        ls = self.launch_seed(c)
        launch_id = f"{cid}-{ls}-{time.strftime('%Y%m%dT%H%M%S')}"
        self.beat(phase="repeat", cell=cid)
        try:
            mem = self.preflight()
        except MemoryRefusal as e:
            rec["stopped"] = {"at": now(), "why": f"memory guard refusal before the repeat launch: {e}"}
            self.save(rec)
            return "stopped"
        layer = None
        row: dict[str, Any] = {"cell": cid, "of": self.cell_id(c), "launch_id": launch_id, "launch_seed": ls,
                               "ep_seed": self.ep_seed(c), "repeat": True, "scored": False, "at": now()}
        try:
            self._state(rec, "before the repeat launch")
            if not self._restore(rec, launch_id, for_repeat=True):
                row.update(result="not done", kind="restore refused before the repeat",
                           error=str((rec.get("restores") or [{}])[-1].get("why") or "the restore did not reach the snapshot"))
                rec["repeat"] = row
                self.add_attempt({"cell": cid, "result": "repeat_not_done", "at": now(), "launch_id": launch_id})
                self.save(rec)
                return "done"
            self.ledger({"launch_id": launch_id, "at": now(), "body": c[0], "launch_seed": ls, "repeat": True,
                         "pinsheet_sha256": self.sheet_sha})
            layer, caps, geo, upm = self.launch(rec, ls, launch_id, mem=mem)
            r = self.play(rec, layer, caps, geo, upm, c, launch_id, ls, 0, 1, stream_name=cid)
            row.update(result="recorded", episode=r)
        except KeyboardInterrupt:
            raise
        except Refused as e:
            # section 28 item 6: a refusal inside the repeat never takes the scored cells away
            row.update(result="not done", kind="refused", error=str(e)[:400])
        except BaseException as e:                               # noqa: BLE001
            row.update(result="failed", kind=failure_kind(e, "episode"), error=f"{type(e).__name__}: {e}"[:400])
        finally:
            if layer is not None:
                self._close(layer)
        rec["repeat"] = row
        self.add_attempt({"cell": cid, "result": "repeat_" + row["result"], "at": now(), "launch_id": launch_id})
        self.save(rec)
        self.log(f"{cid} {row['result']} (a repeat, never scored)")
        return "done"

    def snapshot_pinned(self) -> bool:
        """Whether the pin sheet names a state snapshot for this game (section 26)."""
        return bool((((self.sheet or {}).get("games") or {}).get(self.game) or {}).get("state_snapshot"))

    def _restore(self, rec: dict[str, Any], launch_id: str, for_repeat: bool = False) -> bool:
        """Section 26, P0-1. Every launch, of either body, starts from the game's snapshot. A restore that
        does not reach the snapshot stops the game, which waits as state not restorable."""
        if self.sheet is None:
            return True                # no pin sheet, no pinned snapshot (the dummy tests); run needs a sheet
        want = (((self.sheet or {}).get("games") or {}).get(self.game) or {}).get("state_snapshot")
        if not want and state_sides(self.rnd, self.game, self.folders):
            raise Refused(f"{self.game}: the pin sheet holds no state snapshot (section 26)", EXIT_PIN)
        r = state_call(self.rnd, self.game, self.folders, "restore", self.state_any, self.state_host_root)
        got = {k: v.get("sha256") for k, v in r["sides"].items()}
        row = {"launch_id": launch_id, "at": r["at"], "ok": r["ok"], "snapshot": got,
               "restored": {k: v.get("restored_count") for k, v in r["sides"].items()},
               "removed": {k: v.get("removed_count") for k, v in r["sides"].items()},
               # section 32 item 2: the paths themselves (the first 200 per side, as state_op returns them)
               "restored_paths": {k: v.get("restored") or [] for k, v in r["sides"].items()},
               "removed_paths": {k: v.get("removed") or [] for k, v in r["sides"].items()},
               "restored_pinned_paths": {k: v.get("restored_pinned") or [] for k, v in r["sides"].items()}}
        rec.setdefault("restores", []).append(row)
        if want and got != want:
            row["ok"] = False
            row["why"] = f"snapshot hashes {got}, the pin sheet says {want}"
        if not row["ok"] and for_repeat:
            row["why"] = row.get("why") or str(r["sides"])[:400]
            self.save(rec)
            return False
        if not row["ok"]:
            rec["state_not_restorable"] = row
            self.save(rec)
            raise Refused(f"{self.game}: the written state could not be restored before launch {launch_id} "
                          f"(section 26, no verdict, state not restorable): {row.get('why') or r['sides']}",
                          EXIT_DEFECT)
        write_json_atomic(self.dir / "state-manifest-last.json", self.manifester(self.folders))
        self.save(rec)
        return True

    def _run(self) -> dict[str, Any]:
        rec = self.load()
        if rec.get("void"):
            raise Refused(f"{self.game} is VOID for this coach version and is not run again: {rec['void']}", EXIT_PIN)
        if rec.get("held") and not rec.get("held_ruling"):
            # section 28 item 4: the hold survives a restart of the supervisor, of the machine or a manual run
            raise Refused(f"{self.game} is held for a ruling and is not run again until one is recorded: "
                          f"{rec['held']['why']}", EXIT_DEFECT)
        if not self.ep_path.exists() and self.ledger_rows():
            raise Refused("the launch ledger names launches of this game but its folder holds no record (P2-8)",
                          EXIT_PIN)
        scr = screen_problems(self.game, self.screen_free)
        if scr:
            # review P2-3: the rule is enforced in the run itself and not only in the command line
            raise Refused("; ".join(scr), EXIT_REFUSED)
        if NEEDS_SCREEN.get(self.game):
            rec.setdefault("screen_confirmations", []).append({"at": now(), "confirmation": self.screen_confirmation})
        if (self.sheet or {}).get("_addendum"):
            # section 34.8 item 3.2, orchestrator ruling of 2026-11-15 on review 2 P2-A: one run. A resume of the SAME
            # run under the same addendum and driver state is allowed, with the replay rules of 9 and 27.2. Refused
            # are any start after the record is complete, any start under another driver state, and a second addendum
            add = self.sheet["_addendum"]
            sha, state = add.get("sha256"), add.get("driver_state_new")
            if rec.get("finished"):
                raise Refused(f"the pin sheet addendum {sha} is spent: the game record is complete since "
                              f"{rec['finished']}, and it allows one run only (section 34.8 item 3.2)", EXIT_REFUSED)
            other = sorted({e.get("pinsheet_addendum_sha256") for e in rec.get("episodes") or []} - {sha})
            if other:
                raise Refused(f"the record holds episodes not recorded under this addendum ({other}), so this start "
                              "would join another run or a second addendum (section 34.8 item 3.2)", EXIT_REFUSED)
            states = sorted({x.get("driver_state_new") for x in rec.get("pinsheet_addendum") or []} - {state})
            shas = sorted({x.get("sha256") for x in rec.get("pinsheet_addendum") or []} - {sha})
            if states or shas:
                raise Refused(f"an earlier start of this run used another driver state {states} or addendum {shas} "
                              "(section 34.8 item 3.2)", EXIT_REFUSED)
            # section 34.8 item 3.4: the record says which driver state and which addendum this run used
            rec.setdefault("pinsheet_addendum", []).append(dict(self.sheet["_addendum"], at=now()))
        # section 35 item 3 (orchestrator answer of 2026-11-15): every start of a run is recorded with who started
        # it and whether it resumes an existing record. A resume is never blocked and needs no reason
        rec.setdefault("starts", []).append({"at": now(), "started_by": self.started_by,
                                             "resume": self.ep_path.exists(), "pid": os.getpid(),
                                             "interpreter": interpreter_record()})
        cur_plan = (text_hashes(plan_path(self.rnd)) or {}).get("lf")
        if rec.get("plan_lf_sha256") and cur_plan and rec["plan_lf_sha256"] != cur_plan:
            raise Refused("the plan changed since this game's record began", EXIT_PIN)
        if rec.get("pinsheet_sha256") and self.sheet_sha and rec["pinsheet_sha256"] != self.sheet_sha:
            self._void(rec, "the pin sheet changed since this game's record began (P1-1)")
            self.save(rec)
            raise Refused("the pin sheet changed since this game's record began", EXIT_PIN)
        # section 31 item 3: a launch rewrites pinned files that the restore puts back, so the state is read,
        # restored and only then compared with the pins, also when a run resumes after a stop
        if self.snapshot_pinned():
            # section 32 item 2: on a first start there is no last reading to compare with, so the pins are
            # checked BEFORE the restore, and a change made after name refuses the run. On a resume the state
            # reading compares with the last reading first. Every restored and removed path is recorded.
            if not (self.dir / "state-manifest-last.json").exists():
                self._pins(rec, "before")
            self._state(rec, "before the run")
            self._restore(rec, "before-the-run")
        self._pins(rec, "before")
        if self.check_machine:
            bad = machine_problems(self.game, processes(), self.rnd, one_at_a_time=bool(self.plan.get("outing")))
            if bad:
                raise Refused("; ".join(bad), EXIT_BUSY)
        self.recover_inflight(rec)
        self.save(rec)
        for c in list(self.pending(rec)):
            self.mark_missing_if_spent(rec, c)
        todo = self.pending(rec)
        layer = caps = geo = None
        upm = 1.0
        cur_key: Any = None
        cur_launch: Any = None
        position = 0
        last_body: Any = None
        try:
            while todo:
                c = todo[0]
                stop = self.stop_requested(body_boundary=(c[0] != last_body))
                if stop:
                    raise StopRequested(stop)
                ls = self.launch_seed(c)
                key = (c[0], ls) if self.gp["launch_mode"] == "body" else (self.cell_id(c), ls)
                attempt = len(self.failures(c)) + 1
                if layer is None or key != cur_key:
                    if layer is not None:
                        self._close(layer)
                        layer = None
                    launch_id = f"{c[0]}-{ls}-{time.strftime('%Y%m%dT%H%M%S')}"
                    self.beat(phase="launch", cell=self.cell_id(c))
                    try:
                        mem = self.preflight()
                    except MemoryRefusal as e:
                        # no game process exists, so this is not an attempt (section 23, P1-14)
                        self.add_attempt({"cell": self.cell_id(c), "result": "not_an_attempt",
                                          "kind": "memory_before_launch", "error": str(e), "at": now()})
                        rec["stopped"] = {"at": now(), "why": "memory guard refusal before launch"}
                        self.save(rec)
                        return rec
                    self._state(rec, "before a launch")
                    self._restore(rec, launch_id)
                    self.add_attempt({"cell": self.cell_id(c), "attempt": attempt,
                                      "result": "launch_started", "launch_id": launch_id, "at": now()})
                    self.ledger({"launch_id": launch_id, "at": now(), "body": c[0], "launch_seed": ls,
                                 "pinsheet_sha256": self.sheet_sha})
                    try:
                        layer, caps, geo, upm = self.launch(rec, ls, launch_id, mem=mem)
                        cur_key, cur_launch, position = key, launch_id, 0
                    except (Refused, KeyboardInterrupt):
                        raise
                    except BaseException as e:                   # noqa: BLE001
                        kind = self._fail(rec, c, attempt, e, "launch", launch_id)
                        layer = None
                        self.mark_missing_if_spent(rec, c)
                        self.save(rec)
                        if kind == "launch" and not rec["episodes"]:
                            # the breaker of section 24: a game that has never answered a step stops after one
                            # failed launch, so the supervisor can trip before a second attempt elsewhere
                            rec["stopped"] = {"at": now(), "why": "launch failure before any recorded cell"}
                            self.save(rec)
                            return rec
                        todo = self.pending(rec)
                        continue
                write_json_atomic(self.dir / "inflight.json", {"body": c[0], "group": c[1], "episode": c[2],
                                                               "attempt": attempt, "launch_id": cur_launch,
                                                               "at": now()})
                self.beat(phase="episode", cell=self.cell_id(c), attempt=attempt)
                position += 1
                try:
                    r = self.play(rec, layer, caps, geo, upm, c, cur_launch, ls, attempt, position)
                except (OracleKeyInStream, StopGame) as e:
                    (self.dir / "inflight.json").unlink(missing_ok=True)
                    self.set_aside(c, attempt)
                    # review section 30, P1-BX: the stop survives a rerun. The attempt is recorded as failed and the
                    # game is held for a ruling, so no later run replays the cell over the set aside attempt
                    why = f"{self.cell_id(c)}: {e}; the game is stopped"
                    self.add_attempt({"cell": self.cell_id(c), "attempt": attempt, "result": "failed",
                                      "kind": "stopped", "phase": "episode", "error": f"{type(e).__name__}: {e}"[:600],
                                      "at": now(), "launch_id": cur_launch})
                    rec["held"] = {"at": now(), "why": why[:600], "kind": type(e).__name__}
                    self.save(rec)
                    raise Refused(why, EXIT_DEFECT) from e
                except KeyboardInterrupt:
                    raise
                except BaseException as e:                       # noqa: BLE001
                    self._fail(rec, c, attempt, e, "episode", cur_launch)
                    (self.dir / "inflight.json").unlink(missing_ok=True)
                    self.set_aside(c, attempt)
                    self._close(layer)
                    layer, cur_key = None, None
                    self.mark_missing_if_spent(rec, c)
                    if abnormal_death(e):
                        cc = rec.setdefault("crash_cells", [])
                        cc.append(f"{self.cell_id(c)} attempt {attempt} ({failure_kind(e, 'episode')})")
                        if len(cc) >= CRASH_HOLD:
                            rec["held"] = {"at": now(), "why": f"{len(cc)} abnormal game deaths {cc}, held for "
                                                               "a ruling before any further rerun (sections 26 and 28)"}
                            self.save(rec)
                            raise Refused(rec["held"]["why"], EXIT_DEFECT) from e
                    if isinstance(e, StateNotRestorable):
                        raise Refused(f"{self.game}: {e}", EXIT_DEFECT) from e
                    self.save(rec)
                    todo = self.pending(rec)
                    continue
                rec["episodes"].append(r)
                last_body = c[0]
                self.save(rec)
                (self.dir / "inflight.json").unlink(missing_ok=True)
                self.add_attempt({"cell": self.cell_id(c), "attempt": attempt,
                                  "result": "recorded", "at": now(), "launch_id": cur_launch})
                self.log(f"{self.cell_id(c)} recorded, {r['steps']} steps, done {r['done_reason']}, {r['wall_s']} s")
                if self.gp["launch_mode"] == "episode":
                    self._close(layer)
                    layer, cur_key = None, None
                elif r.get("process_exited_after_normal_end") is not None:
                    # section 26, P1-1: the game ended its process at a normal end, the next cell relaunches
                    rec.setdefault("process_exits_after_normal_end", []).append(
                        {"cell": self.cell_id(c), "code": r["process_exited_after_normal_end"], "at": now()})
                    self._close(layer)
                    layer, cur_key = None, None
                todo = self.pending(rec)
            if layer is not None:
                self._close(layer)
                layer = None
            if self._repeat(rec) == "stopped":
                return rec
        except StopRequested as e:
            rec["stopped"] = {"at": now(), "why": str(e)}
            self.save(rec)
            self.log(f"stopped by the {e}")
            return rec
        finally:
            if layer is not None:
                self._close(layer)
        rec.pop("stopped", None)
        self._state(rec, "after the game")
        self.save(rec)
        if self.snapshot_pinned():
            # section 31 item 3: every scored launch restored already, so a failed restore here is recorded and
            # does not make the game not restorable; the pins after decide what a changed tree means
            if not self._restore(rec, "after-the-game", for_repeat=True):
                # section 32 item 10: tried once more. If it still fails, the pins after decide and a changed
                # pinned tree is VOID, as intended
                self._restore(rec, "after-the-game-again", for_repeat=True)
        self._pins(rec, "after")
        rec["pins_after_ok"] = True
        rec["evaluation"] = evaluate_game(rec)
        rec["finished"] = now()
        self.save(rec)
        self.beat(phase="done")
        return rec

    def _close(self, layer: Any) -> None:
        try:
            layer.close()
        except Exception as e:                                    # noqa: BLE001
            self.log(f"close error {e!r}")


# ====================================================================== smoke (P0-1, closure N2 and N5)
SMOKE_STEPS = 10          # per episode, two episodes in one launch


class NoOpBody:
    """The smoke body. ``acceptance.run_episode`` calls ``reset`` and the body itself, nothing else."""

    def __init__(self) -> None:
        from ...contract import Action
        self._a = Action
        self.drops: dict[str, int] = {}

    def reset(self, seed: int) -> None:
        return None

    def __call__(self, obs: Any) -> Any:
        return self._a()


#: Ruling [O-1] condition (orchestrator 2026-11-16, owed item built 2026-11-17): OpenFire's smoke must show its smooth
#: look working, "look_audit mismatch 0 with checked above 0". A no op body commands no look, so for these games the
#: smoke's first episode is played by LookScriptBody instead: a fixed script of looks only, no fire, no move, no coach.
SMOKE_LOOK_AUDIT = frozenset({"openfire"})


class LookScriptBody(NoOpBody):
    """A smoke body for SMOKE_LOOK_AUDIT games: a fixed, repeating script of look commands (the look_probe's own
    looks, no fire and no move), so the adapter's look audit has steps to check. It reads nothing in the observation."""

    SCRIPT = ((0.0, 0.0),) * 2 + ((4.0, 0.0),) * 5 + ((-1.3, 0.7),) * 5 + ((0.0, 0.0),) * 3 + ((2.5, 2.5),) * 5         + ((0.0, -6.0),) * 4

    def __init__(self) -> None:
        super().__init__()
        self._t = 0

    def reset(self, seed: int) -> None:
        self._t = 0

    def __call__(self, obs: Any) -> Any:
        yaw, pitch = self.SCRIPT[self._t % len(self.SCRIPT)]
        self._t += 1
        return self._a(look=(yaw, pitch)) if (yaw or pitch) else self._a()


def look_audit_problems(audit: Any) -> list[str]:
    """The [O-1] smoke condition on the launch tally the adapter publishes as ``extra.look_audit.launch``."""
    if not isinstance(audit, Mapping):
        return ["no look_audit in the smoke's last observation"]
    bad = []
    if audit.get("mismatch") != 0:
        bad.append(f"look_audit mismatch {audit.get('mismatch')!r}, want 0")
    if not isinstance(audit.get("checked"), int) or audit["checked"] <= 0:
        bad.append(f"look_audit checked {audit.get('checked')!r}, want above 0")
    return bad


def smoke_dir(rnd: int, game: str, root: Path | None = None) -> Path:
    return (root or OUT_ROOT) / "smoke" / f"round{rnd}" / game


def smoke_history(rnd: int, game: str, root: Path | None = None) -> list[dict[str, Any]]:
    p = smoke_dir(rnd, game, root) / "smoke-history.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def latest_smoke(rnd: int, game: str, root: Path | None = None) -> dict[str, Any] | None:
    """Closure N5. The newest smoke of a game, read from its append only history."""
    h = smoke_history(rnd, game, root)
    if not h:
        return None
    f = smoke_dir(rnd, game, root) / h[-1]["record"]
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def smoke_digest(rnd: int, game: str, h: Mapping[str, Any], root: Path | None = None) -> str | None:
    """The driver state of one smoke history line. Lines from section 35 on carry it, earlier ones are read
    from their record."""
    if h.get("driver_digest"):
        return h["driver_digest"]
    f = smoke_dir(rnd, game, root) / str(h.get("record") or "")
    if not h.get("record") or not f.exists():
        return None
    try:
        return (json.loads(f.read_text(encoding="utf-8")) or {}).get("driver_digest")
    except ValueError:
        return None


def same_state_smokes(rnd: int, game: str, digest: str, root: Path | None = None) -> list[dict[str, Any]]:
    """Section 35 item 3. The smoke history lines of a game made under the driver state ``digest``."""
    return [h for h in smoke_history(rnd, game, root) if smoke_digest(rnd, game, h, root) == digest]


def append_smoke_ledger(rnd: int, game: str, res: Mapping[str, Any], path: Path = SEED_LEDGER) -> None:
    """Closure N5. One line per smoke, appended. The smoke uses a development group only."""
    head = []
    if not path.exists():
        head = ["# Seed ledger of the coach v3 rounds", ""]
    seeds = ", ".join(str(x) for x in res.get("ep_seeds") or [])
    line = (f"- smoke of {game}, round {rnd}, attempt {res['attempt']}, {res['at']}, development group "
            f"{res['dev_group']}, episode seeds {seeds}, launch seed {res['launch_seed']}, "
            f"{'passed' if res.get('passed') else 'failed'}")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(head + [line]) + "\n")


def process_exit_state(inner: Any) -> dict[str, Any]:
    """The poll result of every process handle the adapter keeps (None means still running)."""
    out: dict[str, Any] = {}
    for a in ("_proc", "_pop", "proc", "_process"):
        p = getattr(inner, a, None)
        poll = getattr(p, "poll", None)
        if callable(poll):
            try:
                out[a] = poll()
            except Exception as e:                               # noqa: BLE001
                out[a] = f"poll failed: {type(e).__name__}"
    return out


def smoke_game(rnd: int, game: str, plan: Mapping[str, Any], *, out_root: Path | None = None, **kw: Any) -> dict[str, Any]:
    """The smoke under the game lock of section 28 item 7."""
    with GameLock(game, f"smoke round {rnd}", out_root):
        return _smoke_game(rnd, game, plan, out_root=out_root, **kw)


def _smoke_game(rnd: int, game: str, plan: Mapping[str, Any], *, out_root: Path | None = None,
               adapter_factory: Callable[[], Any] | None = None, memory=None, check_machine: bool = True,
               hasher=H.hash_any, bugs_guard: bool = True, steps: int = SMOKE_STEPS,
               manifester=None, ledger: Path | None = None, state_any=None, scanner=H.scan_any,
               reviews: Path | None = None, linker=None, many=None, retry_reason: str | None = None,
               screen_free: bool = False, screen_confirmation: str | None = None) -> dict[str, Any]:
    """Section 23 P0-1 and section 24 (closure N2, N5). The same launch path as ``run``: settings,
    layer, guards, the RecordingLayer proxy and ``acceptance.run_episode``, with a no op body in place
    of the coach and the random body. Two episodes of at most ``steps`` control steps in ONE launch,
    on the game's first development group, so the second reset in a launch is exercised. Each episode
    goes through ``crash_report`` and the process exit check exactly as a measured one does. The
    stream is written to a scratch file and deleted after the checks. No acceptance row, never an
    attempt of a cell. It records per episode the done reason and the process exit state a normal
    short episode gives, the state manifests before and after by path, and what the game itself
    wrote. Every smoke is a new numbered record, never an overwrite, and a ledger line (N5)."""
    from .. import acceptance as A
    if game not in plan["games"]:
        raise Refused(f"{game} is not in the round {rnd} plan")
    gp = plan["games"][game]
    if gp.get("waits"):
        raise Refused(f"{game} waits and is not smoked: {gp['waits']}")
    scr = screen_problems(game, screen_free)
    if scr:
        raise Refused("; ".join(scr), EXIT_REFUSED)              # review P2-3, enforced in the smoke itself
    smoke_plan = dict(plan, games={game: dict(gp)})
    gr = GameRun(rnd, game, smoke_plan, None, out_root=out_root, adapter_factory=adapter_factory, memory=memory,
                 check_machine=False, hasher=hasher, bugs_guard=bugs_guard, manifester=manifester,
                 state_any=state_any, scanner=scanner, linker=linker, many=many)
    retry = smoke_retry_problems(rnd, game, plan, out_root, hasher, check_trees=False, reviews=reviews)
    if retry:
        raise Refused(f"{game}: a new smoke is not allowed (section 26, P1-4): " + "; ".join(retry), EXIT_REFUSED)
    # section 35 item 3 (section 33 item 4b): a smoke of a game that already has a smoke under the same driver
    # state needs a written reason, stored in its record, so the machine change of 26.5 item 1 is on record
    digest_now = driver_digest()
    same_state = same_state_smokes(rnd, game, digest_now, out_root)
    reason = (retry_reason or "").strip()
    if same_state and not reason:
        raise Refused(f"{game}: it already has {len(same_state)} smoke(s) under this driver state "
                      f"({digest_now[:12]}), attempts {[h.get('attempt') for h in same_state]}, so a new smoke needs "
                      "--retry-reason naming the change of machine state or environment (section 33 item 4b)",
                      EXIT_REFUSED)
    last0 = latest_smoke(rnd, game, out_root)
    retry_basis = last0 if last0 is not None and not last0.get("passed") else None
    if check_machine:
        bad = machine_problems(game, processes(), rnd, one_at_a_time=bool(plan.get("outing")))
        if bad:
            raise Refused("; ".join(bad), EXIT_BUSY)
    d = smoke_dir(rnd, game, out_root)
    d.mkdir(parents=True, exist_ok=True)
    gr.dir, gr.round_dir = d, d.parent                       # nothing is written under the round folder
    attempt = len(smoke_history(rnd, game, out_root)) + 1
    dev_group = S.dev_groups(GAMES[game].G)[0]
    ep_seeds = [S.episode_seed(dev_group, 0), S.episode_seed(dev_group, 1)]
    launch_seed = S.launch_seed_episode(ep_seeds[0])
    trees = [resolve(t["path"]) for t in gp.get("hook_only_trees") or []]
    gr.beat(phase="smoke_start", attempt=attempt)
    res: dict[str, Any] = {"game": game, "round": rnd, "attempt": attempt, "at": now(), "dev_group": dev_group,
                           "ep_seeds": ep_seeds, "launch_seed": launch_seed, "steps_asked_per_episode": steps,
                           "launched": False, "first_observation": False, "steps_answered": 0,
                           "episodes": [], "clean_exit": False, "launch_failure": False,
                           "error": None, "commit": head_commit(), "driver_digest": digest_now,
                           "environment": env_record(), "interpreter": interpreter_record(),
                           "retry_reason": reason or None,
                           "retry_of_attempts": [h.get("attempt") for h in same_state],
                           "screen_free_confirmed": bool(screen_free),
                           "screen_confirmation": screen_confirmation,
                           "reported_code": {f: (text_hashes(REPO / f) or {}).get("lf") for f in REPORTED_CODE},
                           "trees_before": {p: (tree_hash(p, gp, hasher) or {}).get("sha256") for p in trees},
                           "state_before": gr.manifester(gr.folders)}
    rec: dict[str, Any] = {"launches": []}
    scratch = d / f"scratch-stream-{attempt}.jsonl.gz"
    res["launches"] = []

    def one_launch(n: int, seeds: list[int]) -> None:
        """One smoke launch with ``len(seeds)`` no op episodes. Fills ``res`` and raises on a fault."""
        layer = None
        lrow: dict[str, Any] = {"launch": n, "episodes": [], "clean_exit": False}
        res["launches"].append(lrow)
        try:
            mem = gr.preflight()
            lrow["memory"] = dict(mem)
            try:
                layer, caps, geo, upm = gr.launch(rec, launch_seed, f"smoke-{launch_seed}-{n}", mem=mem)
            except Exception as e:                               # noqa: BLE001
                res["launch_failure"] = n == 1 and failure_kind(e, "launch") == "launch"
                raise
            if n == 1:
                res["launched"] = True
                res["build_identity_exposed"] = bool(rec["launches"][-1].get("build_identity_exposed"))
            inner = getattr(layer, "inner", None)
            for k, ep_seed in enumerate(seeds):
                w = StreamWriter(scratch, {"game": game, "smoke": True, "ep_seed": ep_seed})
                proxy = RecordingLayer(layer, w, beat=lambda t, k=k: gr.beat(phase="smoke", launch=n, episode=k,
                                                                              step=t),
                                       check=STREAM_CHECKS.get(game))
                try:
                    look = game in SMOKE_LOOK_AUDIT and n == 1 and k == 0
                    r = A.run_episode(proxy, LookScriptBody() if look else NoOpBody(), ep_seed, int(steps), geo, upm,
                                      None)
                    proxy.finish()
                    if look:                                     # ruling [O-1]: the launch tally after the looks
                        res["look_script"] = ("launch 1, episode 0 was played by LookScriptBody (look commands only, "
                                              "ruling [O-1]); every other smoke episode by the no op body")   # P2-AI
                        la = (((proxy._prev or {}).get("extra") or {}).get("look_audit") or {}).get("launch")
                        res["look_audit"] = la
                        res["look_audit_problems"] = look_audit_problems(la)
                finally:
                    w.close()
                why = crash_report(r, proxy.error_events, inner)
                ep = {"launch": n, "episode": k, "ep_seed": ep_seed, "steps": proxy._t,
                      "done_reason": r.get("done_reason"), "error_events": proxy.error_events,
                      "process_exit_state": process_exit_state(inner), "stream_rows": w.n, "crash": why,
                      "normal_end": why is None}
                lrow["episodes"].append(ep)
                if n == 1:
                    res["episodes"].append(ep)
                    if k == 0:
                        res["first_observation"] = w.n >= 1
                res["steps_answered"] += proxy._t
                scratch.unlink(missing_ok=True)               # the stream is discarded after the checks
                if why:
                    raise GameCrash(why)
        finally:
            scratch.unlink(missing_ok=True)
            if layer is not None:
                try:
                    layer.close()
                    lrow["clean_exit"] = True
                except Exception as e:                           # noqa: BLE001
                    res["error"] = res["error"] or f"close failed: {type(e).__name__}: {e}"
                lrow["process_exit_state_after_close"] = process_exit_state(getattr(layer, "inner", None))

    def after(n: int) -> list[str]:
        m = gr.manifester(gr.folders)
        ch = manifest_changes(res["state_before"], m, gr.folders)
        res.setdefault("state_changes_per_launch", {})[str(n)] = ch
        rs = state_call(rnd, game, gr.folders, "restore", state_any, gr.state_host_root)
        res.setdefault("restores", []).append(dict(rs, after_launch=n))
        # section 31 item 2: the pinned files of a hook only root this launch rewrote, put back from the snapshot
        res.setdefault("pinned_files_rewritten_per_launch", {})[str(n)] = sorted(
            x for v in (rs.get("sides") or {}).values() for x in (v.get("restored_pinned") or []))
        if not rs["ok"]:
            raise StateNotRestorable(f"the restore after smoke launch {n} did not reach the snapshot: {rs['sides']}")
        return sorted(f"{c['path']}::{x}" for c in ch for k in ("changed", "added", "removed") for x in c.get(k) or [])

    usable = False
    finished = False
    try:
        # section 32 item 1: when a snapshot exists it was written only from roots that hashed as their record,
        # so the smoke first restores from it, and only then requires every root to hash as its record
        exists = snapshot_exists(rnd, game, gr.folders, state_any, gr.state_host_root)
        if exists:
            pre = state_call(rnd, game, gr.folders, "restore", state_any, gr.state_host_root)
            pre["kind"] = "restore to the snapshot of an earlier smoke"
            res["state_snapshot_step"] = pre
            if not pre["ok"]:
                res["state_not_restorable"] = True
                raise StateNotRestorable(f"the restore to the existing snapshot failed: {pre['sides']}")
            res["trees_before_restore"] = res["trees_before"]
            res["trees_before"] = {q: (tree_hash(q, gp, hasher) or {}).get("sha256") for q in trees}
        if retry_basis is not None:
            # section 26.5: the trees must be those of the failed smoke, read after the restore (section 32)
            if res["trees_before"] != (retry_basis.get("trees_before") or {}):
                raise RetryRefused(f"{game}: a new smoke is not allowed (section 26, P1-4): a hook only tree differs "
                                   "from the failed smoke after the restore")
        # section 31 item 2: the snapshot is taken, and every smoke starts, only from hook only roots that hash
        # as their record, so a snapshot can never hold a state the record does not name
        off = [t["path"] for t in gp.get("hook_only_trees") or []
               if t.get("recorded_sha256") and not tree_record_ok(t, res["trees_before"].get(resolve(t["path"])))]
        if off:
            raise StateNotRestorable(f"a hook only root does not hash as its record before the smoke, so no snapshot "
                                     f"is taken from it and no launch starts (section 31): {off}")
        # section 26, P0-1: the snapshot is taken once, before the game's first launch, and never replaced
        if not exists:
            pre = state_call(rnd, game, gr.folders, "snapshot", state_any, gr.state_host_root)
            res["state_snapshot_step"] = pre
            if not pre["ok"]:
                res["state_not_restorable"] = True
                raise StateNotRestorable(f"no usable snapshot of the written state: {pre['sides']}")
        usable = True
        res["state_snapshot"] = {k: v.get("sha256") for k, v in pre["sides"].items()}
        res["state_before"] = gr.manifester(gr.folders)
        one_launch(1, ep_seeds)
        w1 = after(1)
        one_launch(2, ep_seeds[:1])
        w2 = after(2)
        finished = True
        res["written_set_launch_1"], res["written_set_launch_2"] = w1, w2
        # section 32 item 7: the template rule, the raw sets are kept above
        agree, winfo = written_sets_agree(w1, w2)
        res["written_set_rule"] = "section 32 item 7"
        res["written_set_check"] = winfo
        res["restore_reproduces"] = agree
        if not agree:
            res["state_not_restorable"] = True
            res["error"] = res["error"] or ("after a restore the second launch wrote another set of paths "
                                            f"(section 32 item 7): {winfo}")
    except MemoryRefusal as e:
        res["error"] = f"memory guard refusal before launch: {e}"
    except RetryRefused:
        raise
    except Refused as e:
        res["error"] = f"refused: {e}"
    except StateNotRestorable as e:
        res["state_not_restorable"] = True
        res["error"] = f"state not restorable: {e}"
    except Exception as e:                                       # noqa: BLE001
        res["error"] = f"{type(e).__name__}: {e}"
    finally:
        # section 32 item 1: a smoke that stopped partway restores once more from its snapshot, so a launch that
        # rewrote a pinned file and then failed leaves no root off its record
        if usable and not finished:
            try:
                fin = state_call(rnd, game, gr.folders, "restore", state_any, gr.state_host_root)
            except Exception as e:                               # noqa: BLE001
                fin = {"ok": False, "why": f"{type(e).__name__}: {e}"}
            res["restore_after_a_stop"] = fin
            if not fin.get("ok"):
                res["state_not_restorable"] = True
                res["error"] = res["error"] or f"the restore after a stopped smoke failed: {fin}"
    res["clean_exit"] = bool(res["launches"]) and all(x["clean_exit"] for x in res["launches"])
    res["trees_after"] = {p: (tree_hash(p, gp, hasher) or {}).get("sha256") for p in trees}
    # section 31 item 1: every path of the adapter's hook manifest outside the named roots, as proven, and its
    # hash again after the smoke, which must be the same
    res["reported_outside_trees"] = [dict(r) for r in gr.outside_seen.values()]
    res["root_links"] = ({"links": gr.links_seen, "outside": gr.link_rows} if gr.links_seen is not None else None)
    for r in res["reported_outside_trees"]:
        r["sha256_after"] = (hasher(r["path"]) or {}).get("sha256")
        if r["sha256_after"] != r.get("sha256"):
            res["error"] = res["error"] or (f"the reported tree {r['path']} outside the named roots changed during "
                                            f"the smoke (section 31): {r.get('sha256')} then {r['sha256_after']}")
    res["state_after"] = gr.manifester(gr.folders)
    ch1 = (res.get("state_changes_per_launch") or {}).get("1") or []
    res["state_changes"] = ch1
    res["written_by_game"] = volatile_from_smoke(ch1)
    res["trees_unchanged"] = res["trees_before"] == res["trees_after"]
    nw = [c for c in ch1 if H.canon(c["path"]) in SMOKE_NO_WRITE.get(game, ())
          and (c.get("changed") or c.get("added") or c.get("removed"))]
    if nw:
        res["error"] = res["error"] or (f"the game wrote in a root it must not write (section 25), "
                                        f"{[(c['path'], (c.get('changed') or []) + (c.get('added') or [])) for c in nw]}")
    if game in SMOKE_LOOK_AUDIT and res.get("launched") and "look_audit_problems" not in res:
        res["look_audit_problems"] = ["the look script did not run"]
    if res.get("look_audit_problems"):
        res["error"] = res["error"] or ("ruling [O-1] smoke condition: " + "; ".join(res["look_audit_problems"]))
    res["passed"] = bool(res["launched"] and res["first_observation"] and len(res["episodes"]) == 2
                         and len(res["launches"]) == 2 and res.get("restore_reproduces")
                         and all(e["steps"] >= 1 and not e["crash"] for x in res["launches"] for e in x["episodes"])
                         and res["clean_exit"] and res["trees_unchanged"] and not res["error"])
    name = f"smoke-{attempt:03d}.json"
    write_json_atomic(d / name, res)
    with open(d / "smoke-history.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"attempt": attempt, "at": res["at"], "record": name, "passed": res["passed"],
                            "sha256": H.sha256_file(d / name), "driver_digest": res["driver_digest"],
                            "retry_reason": res["retry_reason"]}) + "\n")
    append_smoke_ledger(rnd, game, res, ledger or SEED_LEDGER)
    (d / "heartbeat.json").unlink(missing_ok=True)
    return res


#: Section 32 item 8. The driver states cleared by a recorded review, each with its review document. A smoke
#: after a failed one under another driver state is allowed only under a driver state listed here.
SMOKE_REVIEWS = ROUNDS_DOCS / "SMOKE-REVIEWS.json"


def driver_digest(root: Path = REPO) -> str:
    """The LF hash of the five driver files together, the driver state a smoke ran under."""
    return H.sha256_bytes(json.dumps({f: (text_hashes(root / f) or {}).get("lf") for f in DRIVER_FILES},
                                     sort_keys=True).encode())


def load_reviews(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or (ROUNDS_DOCS / "SMOKE-REVIEWS.json")
    if not p.exists():
        return []
    return list((json.loads(p.read_text(encoding="utf-8")) or {}).get("cleared") or [])


def smoke_retry_problems(rnd: int, game: str, plan: Mapping[str, Any], root: Path | None = None,
                         hasher=H.hash_any, check_trees: bool = True, reviews: Path | None = None) -> list[str]:
    """Section 26, P1-4. A game whose newest smoke failed may be smoked again only after a change of
    machine state or environment. Its adapter, its hook only trees, its settings and plan rows and every
    measurement path file must be as they were at the failed smoke. Empty when a new smoke is allowed."""
    last = latest_smoke(rnd, game, root)
    if last is None or last.get("passed"):
        return []
    # section 31 item 5: a change of the five driver files alone does not block a new smoke. Such a change
    # stops every game's passed smoke from carrying (25.4 item 2), so every game smokes again and none can be
    # smoked again selectively by it. The game's adapter, trees, rows and every other measurement path file
    # must still be as they were at the failed smoke.
    bad = list(smoke_carries(last, game, plan, ignore=tuple(DRIVER_FILES)))
    # section 32 item 8: from section 32 on, a smoke after a failed one under another driver state needs that
    # driver state cleared by a recorded review, and a game that failed under one cleared state and fails again
    # under a later one is no verdict, with no further revision made for its sake
    now_d = driver_digest()
    cleared = {r.get("driver_digest") for r in load_reviews(reviews)}
    hist = smoke_history(rnd, game, root)
    failed_digests = []
    for h in hist:
        f = smoke_dir(rnd, game, root) / h.get("record", "")
        if not h.get("passed") and f.exists():
            d = (json.loads(f.read_text(encoding="utf-8")) or {}).get("driver_digest")
            if d:
                failed_digests.append(d)
    if last.get("driver_digest") != now_d:
        if now_d not in cleared:
            bad.append("the driver changed since the failed smoke and this driver state has no recorded review in "
                       f"{rel(reviews or (ROUNDS_DOCS / 'SMOKE-REVIEWS.json'))} (section 32 item 8)")
        cleared_fails = {d for d in failed_digests if d in cleared and d != now_d}
        if cleared_fails:
            bad.append("the game already failed under a reviewed driver state, so it is no verdict and no further "
                       "revision is made for its sake (section 32 item 8)")
    if check_trees:
        gp = (plan.get("games") or {}).get(game) or {}
        now_trees = {p: (tree_hash(p, gp, hasher) or {}).get("sha256") for p in last.get("trees_before") or {}}
        if now_trees != (last.get("trees_before") or {}):
            bad.append("a hook only tree differs from the failed smoke")
    return bad


def smoke_attempt_history(rnd: int, game: str, root: Path | None = None) -> list[dict[str, Any]]:
    """Section 32 item 8. Every smoke attempt of a game with its commit, its driver state and its result, and the
    driver files that changed since the attempt before it."""
    out, prev = [], None
    for h in smoke_history(rnd, game, root):
        f = smoke_dir(rnd, game, root) / h.get("record", "")
        r = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        row = {"attempt": h.get("attempt"), "at": h.get("at"), "passed": h.get("passed"), "commit": r.get("commit"),
               "driver_digest": r.get("driver_digest"), "error": (r.get("error") or "")[:160]}
        if prev and prev.get("commit") and row["commit"] and prev["commit"] != row["commit"]:
            d = git("diff", "--name-only", prev["commit"], row["commit"], "--", *DRIVER_FILES)
            row["driver_files_changed_since_last"] = d.stdout.split() if d.returncode == 0 else ["git diff failed"]
        out.append(row)
        prev = row
    return out


def no_verdict(rnd: int, plan: Mapping[str, Any], root: Path | None = None) -> dict[str, str]:
    """Section 26, P1-4. The games with no smoke verdict yet or none possible, with their category."""
    out = {}
    for g, gp in plan["games"].items():
        if gp.get("waits"):
            out[g] = "waiting"
            continue
        sr = latest_smoke(rnd, g, root)
        if sr is None:
            out[g] = "not started for a machine reason" if NEEDS_SCREEN.get(g) else "not smoked yet"
        elif not sr.get("passed"):
            out[g] = ("no verdict, state not restorable" if sr.get("state_not_restorable")
                      else "no verdict, did not open")
    return out


def smoke_status_lines(rnd: int, root: Path | None = None, history: bool = False) -> list[str]:
    """One line per game of the plan: the newest smoke, its attempt, steps and done reasons."""
    plan = load_plan(rnd)
    lines, counts = [], {"passed": 0, "failed": 0, "none": 0, "waits": 0}
    for g, gp in plan["games"].items():
        if gp.get("waits"):
            counts["waits"] += 1
            lines.append(f"{g}: waits, not smoked")
            continue
        sr = latest_smoke(rnd, g, root)
        if sr is None:
            counts["none"] += 1
            lines.append(f"{g}: no smoke yet")
            continue
        counts["passed" if sr.get("passed") else "failed"] += 1
        eps = "; ".join(f"ep{e['episode']} {e['steps']} steps done_reason {e['done_reason']}"
                        for e in sr.get("episodes") or [])
        lines.append(f"{g}: attempt {sr.get('attempt')} {'passed' if sr.get('passed') else 'FAILED'} "
                     f"{sr.get('at')} {eps}" + ("" if sr.get("passed") else f" error {sr.get('error')}"))
        if history:
            for h in smoke_attempt_history(rnd, g, root):
                lines.append(f"    attempt {h['attempt']} {'passed' if h['passed'] else 'failed'} at {h['at']} commit "
                             f"{(h['commit'] or '')[:8]} driver {(h['driver_digest'] or 'not recorded')[:8]}"
                             + (f" driver files changed {h['driver_files_changed_since_last']}"
                                if h.get("driver_files_changed_since_last") else ""))
    br = (root or OUT_ROOT) / f"round{rnd}" / "CIRCUIT-BREAKER.md"
    head = [f"round {rnd} smoke: {counts['passed']} passed, {counts['failed']} failed, {counts['none']} not yet, "
            f"{counts['waits']} waiting" + (f", CIRCUIT BREAKER TRIPPED ({br})" if br.exists() else "")]
    return head + lines


class GameLock:
    """Section 28 item 7. One rounds job (any round, smoke or run) restores or launches a given game at a
    time. The lock is a file created exclusively under ``<out>/locks``. A lock whose process is gone is
    taken over and the takeover is recorded."""

    def __init__(self, game: str, what: str, root: Path | None = None) -> None:
        self.path = (root or OUT_ROOT) / "locks" / f"{game}.lock.json"
        self.what = what
        self.took_over: Any = None

    def __enter__(self) -> "GameLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    lk = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    lk = {}
                if lk.get("pid") and int(lk["pid"]) != os.getpid() and _pid_alive(int(lk["pid"])):
                    raise Refused(f"another rounds job holds this game ({lk.get('what')}, pid {lk['pid']}, since "
                                  f"{lk.get('at')}), section 28", EXIT_BUSY)
                self.took_over = lk
                self.path.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "what": self.what, "at": now(), "took_over": self.took_over}, f)
            return self
        raise Refused(f"the game lock {self.path} could not be taken", EXIT_BUSY)

    def __exit__(self, *exc: Any) -> None:
        try:
            lk = json.loads(self.path.read_text(encoding="utf-8"))
            if int(lk.get("pid") or 0) == os.getpid():
                self.path.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


def _pid_alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)        # type: ignore[attr-defined]
    if not h:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))  # type: ignore[attr-defined]
    ctypes.windll.kernel32.CloseHandle(h)                             # type: ignore[attr-defined]
    return code.value == 259


# ====================================================================== evaluation
def completeness(rec: Mapping[str, Any]) -> dict[str, Any]:
    """Section 17.7 item 5: complete only with 18 recorded episodes per body."""
    groups = rec["groups"]
    names = [b["name"] for b in rec.get("bodies") or [{"name": "coach"}, {"name": "random"}]]
    per = {}
    keys = [(e["arm"], e["group"], e["episode"]) for e in rec["episodes"]]
    dup = len(keys) != len(set(keys))
    n_ep = int(rec.get("episodes_per_group") or EPISODES)
    extra = [k for k in keys if k[0] not in names or k[1] not in groups or not 0 <= k[2] < n_ep]
    for b in names:
        have = {(e["group"], e["episode"]) for e in rec["episodes"] if e["arm"] == b}
        per[b] = len([1 for g in groups for k in range(n_ep) if (g, k) in have])
    need = len(groups) * n_ep
    return {"per_body": per, "needed": need, "duplicates": dup, "extra_records": len(extra),
            "complete": all(v == need for v in per.values()) and not dup and not extra}


def _round2() -> Any:
    from . import round2
    return round2


def _round2_held(plan: Mapping[str, Any]) -> dict[str, Any]:
    """The auditor's held fix list, read by the driver only, refused unless its hash is the plan's."""
    from .. import held_fixes as HF
    rec = (plan.get("adapter_fixes") or {}).get("held_fix_input") or {}
    p = REPO / str(rec.get("held_fix_input"))
    if HF.input_sha256(p) != rec.get("sha256_lf"):
        raise Refused("the held fix input differs from the hash in the plan")
    return HF.load(p)


def evaluate_game(rec: Mapping[str, Any], denominators: str | Mapping[str, Any] = "none") -> dict[str, Any]:
    """Both readings. The evaluator sees the bodies named coach and random (a Round 2 coach_v2 arm
    would be evaluated by renaming it to coach in a copy)."""
    if rec.get("round", 0) >= 2:
        return _round2().evaluate_game_r2(rec, None if denominators == "none" else denominators)
    from . import evaluate3 as E
    comp = completeness(rec)
    eps = [e for e in rec["episodes"] if e["arm"] in ("coach", "random")]
    both = E.evaluate_both(eps, rec["groups"], complete=comp["complete"], denominators=denominators)
    both["completeness"] = comp
    both["provisional"] = bool(rec.get("playability_failures"))
    return both


# ====================================================================== seed sensitivity
def _stream_rows(p: Path) -> list[dict[str, Any]]:
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return [json.loads(l) for l in f]


def seed_sensitivity(stream_a: Path, stream_b: Path) -> dict[str, Any]:
    """Section 6. Two episodes with different seeds. Only the first observation is compared, because
    later steps differ through the bodies' own actions even in a game that ignores its seed (P2-9)."""
    ra, rb = _stream_rows(stream_a)[1:], _stream_rows(stream_b)[1:]

    def first(rows: list[dict[str, Any]]) -> Any:
        o = rows[0].get("reset_obs") or {}
        return {k: v for k, v in o.items() if k not in ("episode", "humanlike", "perceived")}
    fd = first(ra) != first(rb)
    return {"first_observation_differs": fd, "sensitive": fd}


# ====================================================================== report
# The report lives in ``report.py`` (review P1-13), outside the pinned files.
def _attempt_rows(rnd: int, game: str) -> list[dict[str, Any]]:
    p = out_dir(rnd, game) / "attempts.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# ====================================================================== status
def status_lines(rnd: int) -> list[str]:
    plan = load_plan(rnd)
    out = []
    for g, gp in plan["games"].items():
        d = out_dir(rnd, g)
        p = d / "episodes.json"
        if not p.exists():
            out.append(f"{g:42s} " + ("waits" if gp.get("waits") else "not started"))
            continue
        rec = json.loads(p.read_text(encoding="utf-8"))
        comp = completeness(rec)
        hb = d / "heartbeat.json"
        age = None
        if hb.exists():
            try:
                age = round(time.time() - json.loads(hb.read_text(encoding="utf-8"))["t"])
            except (ValueError, KeyError):
                pass
        fails = sum(1 for a in _attempt_rows(rnd, g) if a.get("result") == "failed")
        state = ("finished, " + rec["evaluation"]["rules3"]["verdict"]) if rec.get("finished") else \
            ("stopped " + rec["stopped"]["why"]) if rec.get("stopped") else "in progress"
        per = ", ".join(f"{b} {n}/{comp['needed']}" for b, n in comp["per_body"].items())
        out.append(f"{g:42s} {state}; {per}; missing {len(rec.get('missing', []))}; failed attempts {fails}; "
                   f"heartbeat age {age} s")
    return out


# ====================================================================== dry run
def dry_run(rnd: int, *, plan: Mapping[str, Any] | None = None, write: bool = True, machine: bool = True,
            hasher=H.hash_any, scanner=H.scan_any, label: str = "") -> dict[str, Any]:
    """Section 17 deliverable 7. Walks every game of the plan and checks every precondition it can
    without launching a game: the round level files and the per game launch check."""
    plan = plan or load_plan(rnd)
    glob: list[str] = []
    glob += source_tree_problems(plan=plan)
    glob += registered_pin_problems()
    if plan.get("registration_lf_sha256") != norm_sha(rel(REGISTRATION)):
        glob.append("the registration changed since the plan was written")
    glob += settings_problems()
    if not DECISION_LOG.exists() or "H47" not in DECISION_LOG.read_text(encoding="utf-8", errors="replace"):
        glob.append("the orchestrator note H47 is not in DECISION-LOG.md")
    if not predictions_path(rnd).exists():
        glob.append(f"the prediction file {rel(predictions_path(rnd))} does not exist (owed item 4)")
    ver = json.loads(verification_path(rnd).read_text(encoding="utf-8")) if verification_path(rnd).exists() else None
    if ver is None:
        glob.append("the seed verification has not run")
    elif not ver.get("clean"):
        glob.append(f"the seed verification is not clean ({ver.get('summary')})")
    if not pinsheet_path(rnd).exists():
        glob.append("no pin sheet yet (name writes it, from the clean worktree)")
    glob += env_problems()
    procs = processes() if machine else []
    if machine and procs is None:
        glob.append("the process query failed, so the machine state is unknown (fails closed)")
    elif machine and mix_fleet_running(procs):
        glob.append("the OpenFire first look fleet is running now (machine state, it has priority)")
    holder = wsl_holder(procs) if machine else []
    smoked = sum(1 for g in plan["games"] if latest_smoke(rnd, g) is not None)
    glob.append(f"smoke results exist for {smoked} of {len(plan['games'])} games (section 23, P0-1)")
    rows = {}
    from ...registry import load_adapter_class
    for g, gp in plan["games"].items():
        notes: list[str] = []
        try:
            cls = load_adapter_class(str(ADAPTERS / g / "adapter.py"))
            notes.append(f"adapter class {cls.__name__}")
            why: list[str] = []
        except Exception as e:                                    # noqa: BLE001
            why = [f"adapter does not load: {type(e).__name__}: {e}"]
        pin, w2 = launch_check(g, gp, hasher=hasher, scanner=scanner)
        why += w2
        sr = latest_smoke(rnd, g)
        if sr is not None:
            notes.append("smoke " + ("passed" if sr.get("passed") else f"FAILED ({sr.get('error')})"))
        else:
            notes.append("no smoke yet")
        if GAMES[g].family == "WSL":
            notes.append("WSL game, needs the session holder" + ("" if holder or not machine else ", none alive now"))
        if gp.get("needs_screen"):
            notes.append(f"runs only when the screen is free ({gp['needs_screen']})")
        notes.append(f"launch {gp['launch_mode']}, groups {gp['groups'][0]} to {gp['groups'][-1]}, launch seed "
                     f"{gp['launch_seeds'][0]}" + (" and one per episode" if len(gp["launch_seeds"]) > 1 else ""))
        rows[g] = {"G": gp["G"], "ready": not why, "blocked_by": why, "notes": notes,
                   "trees": [{k: t.get(k) for k in ("path", "kind", "sha256")} for t in pin["trees"]],
                   "adapter": {k: pin["adapter"].get(k) for k in ("ok", "pin_form", "why", "census_pin", "lf")}}
    out = {"round": rnd, "written": now(), "label": label, "global_blockers": glob, "games": rows,
           "ready": sorted(g for g, r in rows.items() if r["ready"]),
           "blocked": sorted(g for g, r in rows.items() if not r["ready"])}
    if write:
        write_json_atomic(ROUNDS_DOCS / f"DRY-RUN-round{rnd}.json", out)
        md = [f"# Dry run of Round {rnd}", "", f"Written {out['written']}. No game was launched. {label}", "",
              "Round level blockers.", ""] + [f"- {x}" for x in glob] + [
              "", f"Games ready {len(out['ready'])}, blocked {len(out['blocked'])}.", "",
              "| G | game | ready | blocked by | notes |", "|---|---|---|---|---|"]
        for g, r in sorted(rows.items(), key=lambda kv: kv[1]["G"]):
            md.append(f"| {r['G']} | {g} | {'yes' if r['ready'] else 'no'} | {'; '.join(r['blocked_by'])} | "
                      f"{'; '.join(r['notes'])} |")
        (ROUNDS_DOCS / f"DRY-RUN-round{rnd}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return out


# ====================================================================== Round 1 replay proof
class ReplayInner:
    """An inner adapter that plays back the raw observations of a stored stream."""

    def __init__(self, caps: Mapping[str, Any], rows: list[dict[str, Any]]) -> None:
        self._caps, self._rows = dict(caps), rows
        self.name, self.tier, self.engine = "replay", "T1", "replay"
        self._i = 0

    @staticmethod
    def raw(obs: Mapping[str, Any]) -> dict[str, Any]:
        return {k: copy.deepcopy(v) for k, v in obs.items() if k not in ("perceived", "humanlike")}

    def capabilities(self) -> dict[str, Any]:
        return dict(self._caps)

    def launch(self, seed: int, config: Any = None) -> None:
        pass

    def reset(self, seed: int) -> dict[str, Any]:
        self._i = 1
        return self.raw(self._rows[0]["reset_obs"])

    def step(self, action: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        nxt = self._rows[self._i + 1] if self._i + 1 < len(self._rows) else None
        obs = nxt.get("obs") if nxt and "obs" in nxt else (nxt or {}).get("final_obs")
        ev = self._rows[self._i].get("events") or []
        self._i += 1
        return self.raw(obs or {}), ev

    def close(self) -> None:
        pass


def replay_episode(stream: Path, inner_caps: Mapping[str, Any], launch_seed: int) -> dict[str, Any]:
    """Section 8.2. The recorded actions through layer 1.0 and layer 1.1 on the recorded
    observations. The applied actions must be equal step for step."""
    from ...contract import Action
    from ...humanlike_v1_1 import make_layer
    lines = _stream_rows(stream)
    meta, rows = lines[0]["meta"], lines[1:]
    steps = [r for r in rows if "act" in r]
    out = {}
    for v in ("1.0", "1.1"):
        lay = make_layer(ReplayInner(inner_caps, rows), {"humanlike_layer": v}, aim_seed=launch_seed)
        lay.launch(launch_seed, {})
        lay.reset(meta["ep_seed"])
        applied = []
        for r in steps:
            lay.step(Action.from_dict(r["act"]))
            applied.append(lay.last_applied.to_dict())
        out[v] = applied
    recorded = [r["applied"] for r in steps]
    first = next((i for i, (a, b) in enumerate(zip(out["1.0"], out["1.1"])) if a != b), None)
    return {"stream": str(stream), "steps": len(steps), "equal": out["1.0"] == out["1.1"],
            "first_difference": first, "v10_reproduces_record": out["1.0"] == recorded}


def replay_proof(from_round: int, games: list[str], root: Path | None = None) -> dict[str, Any]:
    res = {}
    for g in games:
        d = out_dir(from_round, g, root)
        rec = json.loads((d / "episodes.json").read_text(encoding="utf-8"))
        eps = []
        for e in rec["episodes"]:
            lr = json.loads((d / "launches" / f"{e['launch_id']}.json").read_text(encoding="utf-8"))
            eps.append(replay_episode(d / e["stream"], lr["inner_capabilities"], e["launch_seed"]))
        eq = bool(eps) and all(x["equal"] for x in eps)
        rp = bool(eps) and all(x["v10_reproduces_record"] for x in eps)
        res[g] = {"episodes": len(eps), "all_equal": eq, "all_reproduce_record": rp,
                  "round0_result_stands_for_round1": eq and rp, "detail": eps}
    return res


# ====================================================================== run preconditions
#: Section 34.8 item 3.2 and review P0-1 of 2026-11-15. The one pin sheet addendum the driver reads: Round 0,
#: xo_beta, one run. It extends the frozen pin sheet, which is never rewritten.
ADDENDUM_ROUND, ADDENDUM_GAME, ADDENDUM_FILE = 0, "xo_beta", "PIN-SHEET-ADDENDUM-xo_beta.json"
ADDENDUM_KEYS = frozenset({
    "kind", "written", "ruling", "decision_log_row", "scope", "round", "game", "extends_pinsheet",
    "extends_pinsheet_sha256", "driver_py_lf_old", "driver_py_lf_new", "driver_state_old", "driver_state_new",
    "unchanged_files", "smoke", "reported_outside_trees", "root_links", "proof", "covered_row_note",
    "launch_seeds", "smoke_review", "overrides", "note"})
ADDENDUM_DRIVER_FILE = "ufa/coach/rounds/driver.py"


def addendum_path(rnd: int) -> Path:
    return round_docs(rnd) / ADDENDUM_FILE


def seed_uses(rnd: int, game: str, seed: int, root: Path | None = None) -> list[dict[str, Any]]:
    """Review 2 P1-A. Every earlier launch of ``game`` with launch seed ``seed``, read from the round's launch ledger,
    with the episodes and attempt rows each launch left. Read only."""
    rd = out_dir(rnd, None, root)
    gd = out_dir(rnd, game, root)
    led = rd / "LAUNCH-LEDGER.jsonl"
    rows = [json.loads(x) for x in (led.read_text(encoding="utf-8").splitlines() if led.exists() else []) if x.strip()]
    ep = gd / "episodes.json"
    eps = (json.loads(ep.read_text(encoding="utf-8")) or {}).get("episodes") or [] if ep.exists() else []
    att = gd / "attempts.jsonl"
    atts = [json.loads(x) for x in (att.read_text(encoding="utf-8").splitlines() if att.exists() else []) if x.strip()]
    out = []
    for r in rows:
        if r.get("game") != game or r.get("launch_seed") != seed:
            continue
        lid = r.get("launch_id")
        out.append({"launch_id": lid, "at": r.get("at"), "body": r.get("body"), "repeat": bool(r.get("repeat")),
                    "episodes_recorded": sum(1 for e in eps if e.get("launch_id") == lid),
                    "attempt_rows": [{k: a.get(k) for k in ("cell", "result", "kind", "at")}
                                     for a in atts if a.get("launch_id") == lid]})
    return out


def addendum_smoke_problems(sm: Mapping[str, Any], rnd: int, game: str, root: Path | None = None) -> list[str]:
    """Review 2 P2-B. The addendum's smoke block must be the smoke record it names, as its history line hashes it."""
    hist = [h for h in smoke_history(rnd, game, root) if h.get("record") == sm.get("record")]
    if len(hist) != 1:
        return [f"the addendum's smoke record {sm.get('record')} is not once in the smoke history of {game}"]
    f = smoke_dir(rnd, game, root) / str(sm.get("record"))
    if not f.exists() or H.sha256_file(f) != hist[0].get("sha256"):
        return [f"the smoke record {sm.get('record')} does not hash as its history line"]
    rec = json.loads(f.read_text(encoding="utf-8"))
    diff = sorted(k for k in sm if k != "record" and sm.get(k) != rec.get(k))
    if diff or not hist[0].get("passed"):
        return [f"the addendum's smoke block differs from its record in {diff or ['passed']}"]
    return []


def apply_addendum(sheet: Mapping[str, Any], add: Mapping[str, Any], game: str | None,
                   reviews: Path | None = None, smoke_root: Path | None = None) -> tuple[dict[str, Any], list[str]]:
    """Review P0-1. Check the addendum and return the sheet a run of ``game`` reads. The addendum may override the
    pin of ``driver.py`` and the xo_beta smoke block, and nothing else. Any other content refuses. It applies to a
    run of xo_beta in Round 0 only. For every other game the frozen sheet is returned unchanged."""
    bad: list[str] = []
    extra = sorted(set(add) - ADDENDUM_KEYS - {"_sha256"})
    if extra:
        bad.append(f"the pin sheet addendum holds keys it may not hold: {extra}")
    if add.get("kind") != "pin sheet addendum" or add.get("round") != ADDENDUM_ROUND \
            or add.get("game") != ADDENDUM_GAME:
        bad.append(f"the pin sheet addendum is not the Round 0 xo_beta addendum of section 34.8: "
                   f"{add.get('kind')!r}, round {add.get('round')!r}, game {add.get('game')!r}")
    if add.get("extends_pinsheet_sha256") != sheet.get("_sha256"):
        bad.append(f"the addendum extends pin sheet {add.get('extends_pinsheet_sha256')}, the frozen sheet is "
                   f"{sheet.get('_sha256')}")
    ov = add.get("overrides") or {}
    if set(ov) != {"files", "games"} or set(ov.get("files") or {}) != {ADDENDUM_DRIVER_FILE} \
            or set(ov.get("games") or {}) != {ADDENDUM_GAME} \
            or set((ov.get("games") or {}).get(ADDENDUM_GAME) or {}) != {"smoke"}:
        bad.append("the addendum may override only the driver.py pin and the xo_beta smoke block "
                   f"(section 34.8), it overrides {json.dumps(ov, sort_keys=True)[:300]}")
    files = sheet.get("files") or {}
    if files.get(ADDENDUM_DRIVER_FILE) != add.get("driver_py_lf_old"):
        bad.append("the addendum's old driver.py hash is not the frozen sheet's")
    if (ov.get("files") or {}).get(ADDENDUM_DRIVER_FILE) != add.get("driver_py_lf_new"):
        bad.append("the addendum's driver.py override is not its stated new hash")
    if add.get("driver_state_new") != driver_digest():
        bad.append(f"the addendum names driver state {add.get('driver_state_new')}, this driver is {driver_digest()}")
    if add.get("driver_state_new") not in {r.get("driver_digest") for r in load_reviews(reviews)}:
        bad.append("the addendum's driver state has no recorded review in SMOKE-REVIEWS.json (section 34.8 item 3.2)")
    sm = ((ov.get("games") or {}).get(ADDENDUM_GAME) or {}).get("smoke") or {}
    if not sm.get("passed") or sm.get("driver_digest") != add.get("driver_state_new"):
        bad.append("the addendum's xo_beta smoke did not pass under the addendum's driver state")
    elif sm != (add.get("smoke") or {}):
        bad.append("the addendum's smoke override differs from its own smoke block")
    else:
        bad += addendum_smoke_problems(sm, ADDENDUM_ROUND, ADDENDUM_GAME, smoke_root)
    unchanged = add.get("unchanged_files") or {}
    if {k: v for k, v in files.items() if k != ADDENDUM_DRIVER_FILE} != unchanged:
        bad.append("the addendum's list of unchanged files is not the frozen sheet's")
    gs = (sheet.get("games") or {}).get(ADDENDUM_GAME) or {}
    if add.get("reported_outside_trees") != gs.get("reported_outside_trees") \
            or add.get("root_links") != gs.get("root_links"):
        bad.append("the addendum's reported outside trees or links differ from the frozen sheet's")
    if bad:
        return dict(sheet), bad
    meta = {"path": rel(addendum_path(ADDENDUM_ROUND)), "sha256": add.get("_sha256"),
            "driver_state_old": add.get("driver_state_old"), "driver_state_new": add.get("driver_state_new"),
            "applies_to": ADDENDUM_GAME}
    if game != ADDENDUM_GAME:
        out = dict(sheet)
        out["_addendum_not_applied"] = dict(meta, why=f"the addendum applies to {ADDENDUM_GAME} only")
        return out, []
    out = copy.deepcopy(dict(sheet))
    out["files"] = dict(out.get("files") or {}, **{ADDENDUM_DRIVER_FILE: add["driver_py_lf_new"]})
    out["games"][ADDENDUM_GAME] = dict(out["games"][ADDENDUM_GAME], smoke=dict(sm))
    out["_addendum"] = meta
    return out, []


def load_sheet(rnd: int, game: str | None = None, reviews: Path | None = None) -> dict[str, Any]:
    """The frozen pin sheet, with ``_sha256`` its own hash. In Round 0, when the xo_beta addendum of section 34.8
    exists, it is checked and applied for a run of xo_beta only. The frozen file is only read, never written."""
    p = pinsheet_path(rnd)
    if not p.exists():
        raise Refused(f"no pin sheet for round {rnd}, run name first")
    sheet = json.loads(p.read_text(encoding="utf-8"))
    sheet["_sha256"] = H.sha256_file(p)
    ap = addendum_path(rnd)
    if rnd == ADDENDUM_ROUND and ap.exists():
        add = json.loads(ap.read_text(encoding="utf-8"))
        add["_sha256"] = H.sha256_file(ap)
        sheet, bad = apply_addendum(sheet, add, game, reviews)
        if bad:
            raise Refused("the pin sheet addendum is refused (section 34.8, review P0-1): " + "; ".join(bad), EXIT_PIN)
    elif ap.exists():
        raise Refused(f"a pin sheet addendum exists for round {rnd}, only the Round 0 xo_beta addendum is read",
                      EXIT_PIN)
    for q in round_docs(rnd).glob("PIN-SHEET-ADDENDUM*"):
        if q.name != ADDENDUM_FILE or rnd != ADDENDUM_ROUND:
            raise Refused(f"an unknown pin sheet addendum {rel(q)} exists, only {ADDENDUM_FILE} of Round 0 is read",
                          EXIT_PIN)
    return sheet


def committed_unmodified(paths: list[Path], root: Path = REPO) -> list[str]:
    """Each file must be tracked by git and equal to HEAD."""
    bad = []
    for p in paths:
        r = rel(p)
        if git("ls-files", "--error-unmatch", "--", r, cwd=root).returncode != 0:
            bad.append(f"{r} is not committed")
        elif git("diff", "--quiet", "HEAD", "--", r, cwd=root).returncode != 0:
            bad.append(f"{r} differs from HEAD")
    return bad


def run_preconditions(rnd: int, plan: Mapping[str, Any], sheet: Mapping[str, Any], root: Path = REPO) -> list[str]:
    """P1-1. ``run`` needs a clean worktree, the plan, the pin sheet, the predictions, the seed
    verification and the dispositions committed and equal to HEAD, a HEAD that descends from the
    commit the sheet names, the plan the sheet pins, and the output folder the sheet names (P2-7)."""
    bad = list(source_tree_problems(root, plan))
    need = [plan_path(rnd), pinsheet_path(rnd)] + ([] if plan.get("outing") else
                                                    [predictions_path(rnd), verification_path(rnd), dispositions_path(rnd)])
    bad += committed_unmodified(need, root)
    c = sheet.get("commit")
    if not c or git("merge-base", "--is-ancestor", c, "HEAD", cwd=root).returncode != 0:
        bad.append(f"HEAD does not descend from the commit the pin sheet names ({c})")
    if (sheet.get("files") or {}).get("plan") != (text_hashes(plan_path(rnd)) or {}).get("lf"):
        bad.append("the plan differs from the pin sheet")
    if sheet.get("out_root") and str(OUT_ROOT) != sheet["out_root"]:
        bad.append(f"the output folder {OUT_ROOT} is not the one the pin sheet names ({sheet['out_root']})")
    return bad


# ====================================================================== CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.coach.rounds.driver")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("plan", "verify-seeds", "reclassify-seeds", "name", "pins", "run", "smoke", "report", "status",
              "dry-run", "smoke-status"):
        p = sub.add_parser(c)
        p.add_argument("--round", type=int, required=True)
        if c in ("run", "smoke"):
            p.add_argument("--game", required=True)
            p.add_argument("--allow-screen", action="store_true",
                           help="the student has confirmed a free screen (26.5 item 4, 26.8 item 12)")
            p.add_argument("--screen-confirmation", default=None,
                           help="where the student's confirmation is recorded, required with --allow-screen")
        if c == "run":
            p.add_argument("--started-by", choices=("person", "supervisor"), default="person",
                           help="recorded with every start (section 35 item 3), never a reason to refuse")
        if c == "smoke":
            p.add_argument("--retry-reason", default=None,
                           help="required when the game already has a smoke under this driver state (33 item 4b)")
        if c == "plan":
            p.add_argument("--add-games", nargs="*", default=[])
        if c == "smoke-status":
            p.add_argument("--history", action="store_true")
    hp = sub.add_parser("hook-eol")
    hp.add_argument("--round", type=int, required=True)
    hp.add_argument("--write", action="store_true")
    rp = sub.add_parser("replay-proof")
    rp.add_argument("--from-round", type=int, default=0)
    rp.add_argument("--games", nargs="+", required=True)
    a = ap.parse_args(argv)
    if getattr(a, "allow_screen", False) and NEEDS_SCREEN.get(getattr(a, "game", ""))             and not (a.screen_confirmation or "").strip():
        print("REFUSED: --allow-screen needs --screen-confirmation naming where the student's confirmation is "
              "recorded (review P2-3)", file=sys.stderr, flush=True)
        return EXIT_REFUSED
    try:
        if a.cmd == "plan":
            plan = make_plan(a.round, extra_games=a.add_games)
            validate_plan(plan)
            write_json_atomic(plan_path(a.round), plan)
            print(f"plan written {rel(plan_path(a.round))}, {len(plan['games'])} games, "
                  f"{len(plan['waiting'])} wait")
        elif a.cmd == "verify-seeds":
            return EXIT_OK if verify_seeds(a.round)["clean"] else EXIT_REFUSED
        elif a.cmd == "reclassify-seeds":
            r = reclassify_seeds(a.round)
            print(f"round {a.round}: clean {r['clean']}. {r['summary']}")
            return EXIT_OK if r["clean"] else EXIT_REFUSED
        elif a.cmd == "name":
            bad = review_gate_problems() + interpreter_problems(load_plan(a.round))
            if bad:
                raise Refused("name refused: " + "; ".join(bad))
            s = name_round(a.round)
            print(f"pin sheet written {rel(pinsheet_path(a.round))}, {len(s['games'])} games named, "
                  f"{len(s['waiting'])} wait")
            for g, w in s["waiting"].items():
                print(f"  waits {g}: {'; '.join(w['waits'])}")
        elif a.cmd == "pins":
            plan = load_plan(a.round)
            sheet = load_sheet(a.round)
            bad = check_pins(sheet, plan, a.round)
            print("pins equal the pin sheet" if not bad else "\n".join(bad))
            return EXIT_OK if not bad else EXIT_PIN
        elif a.cmd == "run":
            plan = load_plan(a.round)
            sheet = load_sheet(a.round, a.game)
            bad = run_preconditions(a.round, plan, sheet)
            if plan.get("outing"):
                # review P2-4 and P2-5: the exact ledger line, and the crash reproduction before a fix
                from . import outing as O
                bad += O.ledger_problems(plan, a.game) + O.crash_rule_problems(plan, a.game)
            if sheet.get("_addendum"):
                bad += committed_unmodified([addendum_path(a.round)])
            bad += review_gate_problems() + interpreter_problems(plan)
            if bad:
                raise Refused("run refused: " + "; ".join(bad), EXIT_PIN)
            eol = hook_eol_problems(a.game)
            if eol:
                raise Refused("run refused before any record, the hook line end attributes are not applied in "
                              "this worktree (section 35 item 10): " + "; ".join(eol), EXIT_PIN)
            scr = screen_problems(a.game, a.allow_screen)
            if scr:
                raise Refused("run refused: " + "; ".join(scr), EXIT_REFUSED)
            rec = GameRun(a.round, a.game, plan, sheet, screen_free=a.allow_screen, started_by=a.started_by,
                          screen_confirmation=a.screen_confirmation).run()
            if rec.get("stopped"):
                why = rec["stopped"]["why"]
                if why.startswith("launch failure"):
                    return EXIT_LAUNCH
                return EXIT_MEMORY if "memory" in why else EXIT_STOPPED
        elif a.cmd == "smoke":
            plan = load_plan(a.round)
            bad = source_tree_problems(plan=plan) + settings_problems() + registered_pin_problems()
            bad += screen_problems(a.game, a.allow_screen)
            bad += review_gate_problems() + interpreter_problems(plan)
            # section 35 item 10: refused before any smoke record is written, so a worktree without the
            # attributes never leaves a failed smoke in the history
            bad += hook_eol_problems(a.game)
            if bad:
                raise Refused("smoke refused: " + "; ".join(bad))
            r = smoke_game(a.round, a.game, plan, retry_reason=a.retry_reason, screen_free=a.allow_screen,
                           screen_confirmation=a.screen_confirmation)
            print(json.dumps({k: r.get(k) for k in ("game", "passed", "launched", "first_observation",
                                                    "steps_answered", "clean_exit", "trees_unchanged", "error")}))
            if r["passed"]:
                return EXIT_OK
            return EXIT_LAUNCH if r.get("launch_failure") else EXIT_REFUSED
        elif a.cmd == "hook-eol":
            rows = derive_hook_eol(load_plan(a.round))
            if a.write:
                write_json_atomic(hook_eol_path(), {"rule": HOOK_EOL_RULE, "written": now(), "entries": rows})
                lf = hook_eol_path().read_bytes().replace(b"\r\n", b"\n")
                hook_eol_path().write_bytes(lf)
            for r in rows:
                print(f"{r['file']}\t{r['form']}\t{r.get('conflict') or ''}")
            print("attributes lines:")
            for line in hook_eol_attribute_lines(rows):
                print(line)
            bad = [r for r in rows if r.get("conflict")]
            return EXIT_REFUSED if bad else EXIT_OK
        elif a.cmd == "smoke-status":
            for line in smoke_status_lines(a.round, history=a.history):
                print(line)
        elif a.cmd == "report":
            from . import report as RP
            return RP.main(["--round", str(a.round)])
        elif a.cmd == "status":
            print("\n".join(status_lines(a.round)))
        elif a.cmd == "dry-run":
            r = dry_run(a.round)
            print(f"ready {len(r['ready'])}, blocked {len(r['blocked'])}; round blockers {r['global_blockers']}")
        elif a.cmd == "replay-proof":
            r = replay_proof(a.from_round, a.games)
            write_json_atomic(round_docs(1) / "REPLAY-PROOF.json", r)
            print(json.dumps({g: {k: v for k, v in x.items() if k != "detail"} for g, x in r.items()}, indent=1))
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr, flush=True)
        return e.code if isinstance(e.code, int) else EXIT_REFUSED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
