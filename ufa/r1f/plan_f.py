"""The plan of R-1f, one reflex network per game with a staged budget, 2026-11-25. Source:
``R1F-DESIGN-2026-11-25.md`` (an addendum to ``R1E-DESIGN-R2-2026-11-25.md``; both copied into
``docs/fps-expansion/reflex-explore/``), decision log rows H448 (the R-1e NO GO) and H449 (the R-1f design).

R-1f is R-1e with two changes only: one network per game and seed (six networks, lanes 4401 and 4402 as in R-1e,
each network starting from ``initial_state(seed)``), and a staged budget that stops a game at the first rung where
it passes. Rungs after block 1, 2, 4 and 10 of 25 rollouts. At a rung both seeds' frozen rung checkpoints are
SCREENED on set A; a screening pass is CONFIRMED on a fresh set C of that rung; a confirmed rung is a GO for that
game ("decent level reached, selected for use", the decent bar of amendment 1, H451). The verdict unit is the game.
Everything else is R-1e's: inputs, heads, reward,
harness, layer 1.1, the turn cap, the aim noise, rollout and block sizes, the visible hit count, the bodies, 36 test
episodes of 1,000 steps per body, the most likely action at test, and conditions 1 and 2 of the go rule.

The hash of this file (``plan_hash``) is stamped into each lane's manifest at ``init``; every later launch and the
analysis refuse when it differs.
"""
from __future__ import annotations

import hashlib
from fractions import Fraction
from pathlib import Path
from typing import Any

DRAFT = False
EXPERIMENT = "R-1f"
SOURCE = "docs/fps-expansion/reflex-explore/R1F-DESIGN-2026-11-25.md"
SOURCE_BASE = "docs/fps-expansion/reflex-explore/R1E-DESIGN-R2-2026-11-25.md"   # the recipe R-1f keeps
DECISIONS = {
    "H322": "train it on more games and make it better",
    "H324": "the aim for me button is taken away from the network",
    "H328": "the bar: a network must land at least as many hits as the simple aiming rule",
    "H329": "at least 2 of the training games",
    "H348": "no code driven turning toward an enemy",
    "H371": "amendment 1 of the go rule: plain comparison, no margin, 'decides nothing' when a rule mean is zero",
    "H445": "R-1e design revision 2: one shared network, harness moves and respawns, visible hits, reward of section 5",
    "H446": "engineer corrections of the dust_corridor report: harness reload, weapon ready with reloading, target id rule",
    "H448": "R-1e result: NO GO, the shared network cleared 0 of 3 training games; the fallback of answer 1 is next",
    "H449": "R-1f design: one network per game and seed, staged budget (rungs after block 1, 2, 4, 10), screening on "
            "set A and confirmation on a fresh set C per rung, verdict per game; the student's words of 2026-11-25",
    "H451": "R-1f design amendment 1: the decent bar replaces the deciding test of a rung (each seed clearly beats "
            "random and untrained, p <= 0.05, and the seed mean is at least the game's floor); confirmation runs e_s1, "
            "e_s2, random and untrained on set C; R-1e's conditions 1 and 2 are a secondary record deciding nothing",
}
LAYER_VERSION = "1.1"
AIM_HELPER_RULE = "2.0"        # the rule aimed copies' helper (R-1d's RULE_VERSION)
RULE_VERSION = AIM_HELPER_RULE
CONTRACT = "1.4"
STEPS_PER_EPISODE = 1000
RUN_ROOT = "D:/fps-slr/reflex-r1f"
LOCK_DIR = "D:/fps-slr/locks"
LOCK_PREFIX = "r1f-"
#: The lock dir is shared with R-1e. A game held by a live lock of ANY of these prefixes is busy for R-1f.
BUSY_LOCK_PREFIXES = ("r1e-", "r1f-")
PYTHON = r"C:\Users\wasif\Documents\GitHub\thesis-env-eval\bridges\piqueserver\.venv\Scripts\python.exe"

#: Two lanes, one network seed each. A lane trains only its own seed, so a checkpoint has one learner. R-1f: one
#: network (one checkpoint) per game per lane.
LANES: dict[str, int] = {"lane1": 4401, "lane2": 4402}
LANE_OF_SEED = {s: l for l, s in LANES.items()}
SEEDS = tuple(LANES.values())

# ---------------------------------------------------------------- games (design sections 8 and 12)
GAME_ORDER = ("cube_2_sauerbraten", "open_quartz", "dust_corridor")
_C2_BIN = "/mnt/d/fps-slr/adapters/work/N0306-S/bugs/rollout-2026-11-08/hook/bin/linux_64_client_ufa"
GAMES: dict[str, dict[str, Any]] = {
    "cube_2_sauerbraten": {
        "family": "Cube", "block": 387000, "wsl": True,
        "adapter_module": "ufa.adapters.cube_2_sauerbraten.adapter_c14_r20261124",
        "launch_config": {"adapter_fixes": ["contract_1_4"], "claim_items": True, "max_steps": 0, "binary": _C2_BIN},
        "own_log_wsl": "log.txt", "per_launch_home": True,
        "clean_files": {"windows": {r"D:\fps-slr\adapters\work\N0306-S\bugs\rollout-2026-11-08\hook\bin\linux_64_client_ufa":
                                    "d5427d12a5a5a8c6a9c73d2a6dbf0fa5cb5d77bb802b6ef22ded3b237592900c"}},
        "refuse_hashes": {
            "60f3ff2ec7e208b4e81f2f741ad2bcaf5221e70fc26b06117c3074ab769cd782": "patched binary (D:/wt/inject-cube_2_sauerbraten)",
            "e43d4965991db2594923f7ac2d2e93b2774bec7a705f4cd59c5b8da99951c295": "sabotage binary (D:/wt/inject-cube_2_sauerbraten)"},
        "source": "connectors/cube_2_sauerbraten.md; binary d5427d12 is the hook only clean binary; dotted adapter "
                  "revision adapter_c14_r20261124 with claim_items true (design section 8 item 1)"},
    "open_quartz": {
        "family": "Quake engine", "block": 388000, "wsl": True,
        "adapter_module": "open_quartz",
        "launch_config": {"adapter_fixes": ["items", "scale", "events", "contract_1_4"], "max_steps": 0},
        "own_log_wsl": None,
        "clean_files": {"windows": {r"D:\fps-slr\adapters\work\R61888\game\openquartz-ufa-glx":
                                    "4458c62f1e2d5dbad4b55fa4f63c7a2fd1844d039449a5363fe8678722c1b4bf"},
                        "wsl": {"/root/ufa-R61888-run/openquartz-ufa-glx":
                                "4458c62f1e2d5dbad4b55fa4f63c7a2fd1844d039449a5363fe8678722c1b4bf"}},
        "refuse_hashes": {
            "8938c71aa4ee8851c73ab29a63171779fc56ed1fd00f20435adcb3baed358ab6": "hook only progs.dat (inject-open_quartz)",
            "bdafd137b30649b5493201dbeb13dd266a70f5d266674800560459f25576c4fd": "patched progs.dat (armed set)",
            "c3462023e914cde0e84140b728c7e651d70768088c849743d579d5f3c5b1f0c0": "patched progs.dat (armed set h20)"},
        "refuse_config_keys": ("progs_dir", "engine", "item_list", "ufa_bugs"), "progs_sha256_must_be_none": True,
        "source": "connectors/open_quartz.md; shipped progs run (progs_dir unset), binary 4458c62f"},
    "dust_corridor": {
        "family": "three.js", "block": 389000, "wsl": False,
        "adapter_module": "dust_corridor",
        "launch_config": {"adapter_fixes": ["contract_1_4"], "max_steps": 0},
        "own_log_wsl": None,
        "clean_files": {"tree": {r"D:\fps-slr\adapters\work\R26664\dist":
                                 "ba180969338e889def6583f3cabce519589b38542454e38e93f15b403b9cc316"}},
        "refuse_hashes": {
            "01829e988a0635ce0fba3aac03d85e2b3b751951954643d91fa0eca793963746": "hook_only copy tree incl dist (inject-dust_corridor)",
            "319d98dcc3e5914243968342843f8e0950eb56fe34694b6791cc52ffb27a5918": "hook_only copy tree without dist (inject-dust_corridor)"},
        "refuse_config_keys": ("bug_obs", "ufa_bugs", "src_root"),
        "source": "connectors/dust_corridor.md; served tree ba180969 (3 files); bug_obs is never set (H446)"},
}
SELECTED = GAME_ORDER
#: Every key a launch config may never carry, for every game (design section 8 item 3).
FORBIDDEN_CONFIG_KEYS = ("ufa_bugs", "bug_obs", "bugs_obs", "ufa_bug", "armed", "progs_dir", "engine", "item_list",
                         "src_root")
FORBIDDEN_ENV_PREFIXES = ("UFA_BUG",)
FORBIDDEN_ENV = ("UFA_ADAPTER_FIXES",)

# ---------------------------------------------------------------- seeds (R-1f design section 8)
# The unused part of the R-1e reserved band. Episode seed = group x 10 + k, launch seed = group x 10 + 9.
SCREEN_OFFSETS = tuple(range(100, 106))                 # screening set A, the same set at every rung
CONFIRM_OFFSETS: dict[int, tuple[int, ...]] = {1: tuple(range(110, 116)), 2: tuple(range(120, 126)),
                                               4: tuple(range(130, 136)), 10: tuple(range(140, 146))}
EVAL_OFFSETS = SCREEN_OFFSETS
EVAL_EPISODES = 6
TRAIN_EPISODES_PER_GROUP = 9
TRAIN_OFFSET_RANGES = {4401: (200, 450), 4402: (500, 750)}
SMOKE_BASE, SMOKE_END = 389945, 389974       # ten groups per game; R-1e's smokes took 389915 to 389944
SMOKE_GROUPS_PER_GAME = 10                   # game i smokes in groups 389945 + 10 i to 389954 + 10 i
PROBE_BASE, PROBE_END = 389900, 389914       # R-1e's connector probes, never used here
GROUP_BANDS = ((387000, 389899), (389945, 389974))
BAND = (387000, 389974)


def block_base(game: str) -> int:
    return int(GAMES[game]["block"])


def screen_groups(game: str) -> list[int]:
    return [block_base(game) + o for o in SCREEN_OFFSETS]


def confirm_groups(game: str, rung: int) -> list[int]:
    return [block_base(game) + o for o in CONFIRM_OFFSETS[int(rung)]]


def eval_groups(game: str, which: str = "A", rung: int | None = None) -> list[int]:
    """Set A (screening and the fixed arms) or set C of a rung (confirmation)."""
    if which == "A":
        return screen_groups(game)
    if which == "C":
        if rung is None:
            raise ValueError("set C needs a rung")
        return confirm_groups(game, rung)
    raise ValueError(f"unknown test set {which!r}")


def episode_seed(group: int, k: int) -> int:
    return 10 * int(group) + int(k)


def launch_seed(first_group: int) -> int:
    return 10 * int(first_group) + 9


def train_groups(game: str, seed: int) -> list[int]:
    lo, hi = TRAIN_OFFSET_RANGES[int(seed)]
    return [block_base(game) + o for o in range(lo, hi)]


def train_episode_seed(game: str, seed: int, k: int) -> int:
    gs = train_groups(game, seed)
    if not 0 <= k < len(gs) * TRAIN_EPISODES_PER_GROUP:
        raise ValueError(f"training episode {k} is outside the training block of seed {seed} on {game}")
    return episode_seed(gs[k // TRAIN_EPISODES_PER_GROUP], k % TRAIN_EPISODES_PER_GROUP)


def smoke_group(game: str) -> int:
    """The first smoke group of a game, inside 389945 to 389974."""
    return SMOKE_BASE + SMOKE_GROUPS_PER_GAME * list(GAME_ORDER).index(game)


# ---------------------------------------------------------------- training (R-1e section 5, R-1f sections 1 and 2)
ROLLOUT = 4096                 # STORED (alive) steps
BLOCK_ROLLOUTS = 25
BLOCKS_PER_GAME = 10
BLOCK_STEPS = ROLLOUT * BLOCK_ROLLOUTS
#: One network's whole plan, the top rung. The learning rate decays over it, by the network's own step count.
STEPS_PER_GAME = BLOCK_STEPS * BLOCKS_PER_GAME
GAMMA = 0.99
EP_LEN = STEPS_PER_EPISODE      # cut counts every control step, dead or alive
TRAIN_UNIT = "train"
#: The ladder: a rung is after this many blocks of one continuing run (102,400, 204,800, 409,600, 1,024,000 steps).
RUNGS = (1, 2, 4, 10)
assert RUNGS[-1] == BLOCKS_PER_GAME and list(RUNGS) == sorted(set(RUNGS))


def train_units(seed: int) -> list[str]:
    return [f"train:{g}:b{b:02d}" for b in range(BLOCKS_PER_GAME) for g in GAME_ORDER]


def blocks_done(steps_by_game: dict[str, int], game: str) -> int:
    return int(steps_by_game.get(game, 0)) // BLOCK_STEPS


def rung_steps(rung: int) -> int:
    return int(rung) * BLOCK_STEPS


# ---------------------------------------------------------------- test bodies (R-1e section 6, R-1f section 3)
#: name -> (kind, seed of the network it reads or None, lane that plays it)
EVAL_BODIES: dict[str, tuple[str, int | None, str]] = {
    "random": ("random", None, "lane1"),
    "untrained": ("net_untrained", 4401, "lane1"),
    "untrained_rule": ("rule_untrained", 4401, "lane2"),
    "e_s1": ("net", 4401, "lane1"),
    "e_s2": ("net", 4402, "lane2"),
    "e_s1_rule": ("rule", 4401, "lane1"),
    "e_s2_rule": ("rule", 4402, "lane2"),
}
#: Tested once per game on set A, from initial_state(4401) (the untrained ones) or no network (random).
FIXED_BODIES = ("random", "untrained", "untrained_rule")
#: Tested at every rung on set A, from that rung's frozen checkpoints.
SCREEN_BODIES = ("e_s1", "e_s1_rule", "e_s2", "e_s2_rule")
#: Tested again on the rung's fresh set C when its screening passed (amendment 1, A1.2): the bodies of the decent
#: bar. No rule copy and no untrained_rule on set C.
CONFIRM_BODIES = ("e_s1", "random", "untrained", "e_s2")
REGISTERED_PAIRS = (("e_s1", "e_s1_rule"), ("e_s2", "e_s2_rule"))
FIXED_RULE_ARM = "untrained_rule"
TRAINED = ("e_s1", "e_s2")
RULE_COPIES = ("e_s1_rule", "e_s2_rule")
#: The bodies of the decent bar (amendment 1, A1.1), on set A and again on set C.
DECISION_BODIES = TRAINED + ("random", "untrained")
#: The bodies of R-1e's strict conditions 1 and 2, computed on set A as a secondary record deciding nothing (A1.3).
STRICT_BODIES = TRAINED + RULE_COPIES + (FIXED_RULE_ARM,)
#: Amendment 1 (H451): the minimum hit level per game, visible hits per episode, half of R-1e's untrained_rule.
FLOORS: dict[str, Fraction] = {"cube_2_sauerbraten": Fraction("5.64"), "open_quartz": Fraction("13.88"),
                               "dust_corridor": Fraction("2.65")}
FLOOR_SOURCE = ("half of what R-1e's untrained_rule scored in R-1e (H448): Cube 2 Sauerbraten 11.28, Open Quartz 27.75, "
                "Dust Corridor 5.31; fixed from those already seen R-1e numbers, from R-1e's own test seeds, before any "
                "R-1f number")
#: Each per seed test: the exact one sided permutation test over the 6 seed group means, p at most this.
P_BAR = Fraction("0.05")
#: The seed whose initial state the untrained bodies read (R-1e's untrained arm).
UNTRAINED_SEED = 4401


def body_lane(body: str) -> str:
    return EVAL_BODIES[body][2]


def fixed_units(game: str) -> list[str]:
    return [f"eval:{game}:A:{b}" for b in FIXED_BODIES]


def screen_units(game: str, rung: int) -> list[str]:
    return [f"eval:{game}:r{int(rung):02d}:A:{b}" for b in SCREEN_BODIES]


def confirm_units(game: str, rung: int) -> list[str]:
    return [f"eval:{game}:r{int(rung):02d}:C:{b}" for b in CONFIRM_BODIES]


def parse_unit(unit: str) -> dict[str, Any]:
    """``train:<g>:bNN``, ``eval:<g>:A:<body>`` (a fixed arm) or ``eval:<g>:rNN:<A|C>:<body>`` (a rung body)."""
    parts = unit.split(":")
    if parts[0] == "train" and len(parts) == 3 and parts[2].startswith("b"):
        return {"kind": "train", "game": parts[1], "block": int(parts[2][1:])}
    if parts[0] == "eval" and len(parts) == 4 and parts[2] == "A" and parts[3] in FIXED_BODIES:
        return {"kind": "eval", "game": parts[1], "rung": None, "set": "A", "body": parts[3], "role": "fixed"}
    if parts[0] == "eval" and len(parts) == 5 and parts[2].startswith("r") and parts[3] in ("A", "C"):
        rung = int(parts[2][1:])
        if rung not in RUNGS:
            raise ValueError(f"{unit}: {rung} is not a rung")
        role = "screen" if parts[3] == "A" else "confirm"
        if parts[4] not in (SCREEN_BODIES if role == "screen" else CONFIRM_BODIES):
            raise ValueError(f"{unit}: {parts[4]} is not a {role} body")
        return {"kind": "eval", "game": parts[1], "rung": rung, "set": parts[3], "body": parts[4], "role": role}
    raise ValueError(f"{unit!r} is not an R-1f unit")


# ---------------------------------------------------------------- held out games (design section 7), recorded, not run
HELD_OUT = [
    {"family": "Cube", "role": "near", "pick": "blue_nebula", "next": "red_eclipse"},
    {"family": "Quake engine", "role": "near", "pick": "nquake", "next": "xonotic", "note": "reflex wall (answer 10)"},
    {"family": "three.js", "role": "near", "pick": "astra_floor", "next": "survive_the_night"},
    {"family": "Unity", "role": "far", "pick": "keep_firing_3d", "next": "last_line, then quest_for_nothing"},
]
HELD_OUT_RULE = ("Recorded, not run. They are tested later on whichever networks pass (answer 7), by a separate "
                 "step. No recipe change after a held out number is read. They are not in the go rule.")

# ---------------------------------------------------------------- the go rule text (R-1f sections 3, 4 and 7)
VISIBLE_HIT_UNIT = ("own hit events (source self, credit exclusions of ufa.env.agent_credit_excluded) whose target id, "
                    "compared as text, is among the ids of perceivable_targets of the observation before the step, or, "
                    "with no target id, when that list is not empty")
REGISTERED_COUNT = ("the mean of visible hits per episode over the 36 episodes of the 6 seed groups of one test set "
                    "of a body")
GO_RULE_TEXT = (
    "Per game, at each rung (after block 1, 2, 4 and 10 of 25 rollouts), both seeds' frozen checkpoints of that rung "
    "are tested (amendment 1, H451). THE DECENT BAR on one set of 36 test episodes (6 seed groups of 6), most likely "
    "action, visible hits only: (1) clearly beats random: for each seed separately, e_s1 and e_s2, its mean visible "
    "hits per episode is above random's and the exact one sided permutation test over the 6 seed group means gives p "
    "at most 0.05; (2) clearly beats the untrained network: the same against untrained, for each seed separately; (3) "
    "minimum hit level: the mean of e_s1 and e_s2 is at least the game's floor (Cube 2 Sauerbraten 5.64, Open Quartz "
    "13.88, Dust Corridor 2.65 visible hits per episode, half of R-1e's untrained_rule). A set passes when 1, 2 and 3 "
    "all hold; no other margin. Screening: on set A of the game (6 seed groups of 6 episodes, the same set at every "
    "rung) e_s1, e_s1_rule, e_s2 and e_s2_rule of the rung are tested, and random, untrained and untrained_rule once "
    "per game, all three before any screening decides; the decent bar decides the screening. Confirmation: when "
    "screening passes, e_s1, e_s2, random and untrained are tested again on a fresh set C of that rung (6 new seed "
    "groups of 6 episodes, used for nothing else, never reused), and the decent bar must hold on set C alone; rule "
    "copies and untrained_rule are not run on set C. A game whose confirmation passes stops training: GO at that rung, "
    "worded 'decent level reached, selected for use'. A game whose screening or confirmation fails continues to the "
    "next rung. A game that has not passed at the top rung is a NO GO for that game. A game ended by the crash rule in "
    "either lane is not cleared. The verdict unit is the game; R-1e's '2 of 3 games' does not apply. The result is "
    "the list of games that passed, with their rungs. No training block past a rung starts before that rung's "
    "decision is made. SECONDARY RECORD, DECIDES NOTHING: R-1e's conditions 1 and 2 (the mean of e_s1 and e_s2 at "
    "least the mean of the two rule copies, and at least untrained_rule, each rule mean above zero) are computed on "
    "set A at every rung and printed beside the decision, with the words 'a rule mean is zero: this rung decides "
    "nothing' (H371) where a rule mean is zero; they never stop or continue a game and the driver never reads them. "
    "The confirmation numbers are the ones reported for a pass; the screening numbers are printed beside them. "
    "Printed beside each rung and deciding nothing: the median aim error of every body, hits per shot, shots, the "
    "R-1d style count, invisible and corpse hits, null target hits, dead steps, turn cap readings and the one sided "
    "permutation tests, as in R-1e.")
DUST_CORRIDOR_SENTENCE = ("Dust Corridor: there a hit counts as visible when an enemy was in view in the observation "
                          "before the step, because its clean build gives no hit target id, which is weaker than an id "
                          "match (H446 item 3).")
SEVERAL_LOOKS_SENTENCE = (
    "Several looks: each game can be looked at up to 4 times, 12 looks in all, and the screening set repeats at every "
    "rung, so the looks are correlated and a lucky pass is more likely than with one look. The confirmation on a "
    "fresh set guards against test seed luck only; it does not remove the chance that a network sitting right at the "
    "bar passes, which is about one confirmation in two, and the first passing rung is the smallest budget that passed "
    "these tests, not a measured minimum.")
LEARNING_RATE_SENTENCE = (
    "Learning rate: R-1e decayed the learning rate linearly over its total plan of 3,072,000 stored steps per network; "
    "a per game network's total plan is the top rung, 1,024,000, so the decay runs over 1,024,000 steps of the "
    "network's own count, and a network that stops at a lower rung stops with its learning rate not fully decayed.")
DECENT_BAR_SENTENCE = (
    "The bar (amendment 1, H451, the student's choice of 2026-11-25, made before any R-1f number existed) is much "
    "weaker than R-1e's: a GO means clearly better than random and untrained, and at least half the plain rule's "
    "level, not that it aims as well as the rule. The floors are half of R-1e's untrained_rule, fixed from already "
    "seen R-1e numbers on R-1e's own test seeds, not R-1f's. A false pass needs all four per seed tests (p at most "
    "0.05 on 6 group means against 6) and the floor to hold on set A and again on a fresh set C; the tests guard "
    "against test seed luck, and the floor cannot be met by luck at the low levels of the random and untrained bodies. "
    "R-1e's conditions 1 and 2 are kept as a secondary record that decides nothing.")
SHARED_STREAMS_SENTENCE = (
    "Shared random streams: the three networks of one seed (one per game) share R-1e's random stream names (the "
    "wander, view noise and random body streams r1e-wander-, r1e-view- and r1e-random-, seeded per episode) and the "
    "same rollout and minibatch streams (seeded from [seed, stored steps, 1] and seed x 100003 + updates), so the "
    "networks of one seed on different games draw from streams of the same names and seeds. This is not a recipe "
    "change; it is disclosed.")
DISCLOSURE = (
    "R-1e is a further attempt after the R-1d NO GO, designed after the R-1d numbers were read. Every reward choice "
    "that answers the diagnosis was made after seeing results. It is a trial that selects a recipe. An R-1e go "
    "read 'selected for more training'; an R-1f GO reads as stated below. It gives no thesis result by itself. In tests every network part takes its most "
    "likely action, a change from R-1d. A drop on an earlier game is reported, nothing is undone for it. "
    "Both seeds are compared against the same untrained network, the seed 4401 initial state, as in R-1e. "
    "R-1f is R-1e with one network per game and a staged budget, made after the R-1e NO GO (H448). The staged budget "
    "stops a game on a test number, which amends R-1e's rule that no budget is chosen from a number; the amendment is "
    "the student's decision of 2026-11-25, made before any R-1f number existed, and fixed in advance by the ladder and "
    "the confirmation guard. " + SEVERAL_LOOKS_SENTENCE + " " + LEARNING_RATE_SENTENCE + " " + DUST_CORRIDOR_SENTENCE
    + " " + SHARED_STREAMS_SENTENCE + " " + DECENT_BAR_SENTENCE)
HELD_OUT_COACH = ("cube_2_sauerbraten",)
HELD_OUT_LINE = ("BLIND WALL. Cube 2 Sauerbraten is a held out game of the coach rounds, and nQuake and Ballpoint "
                 "Breach keep the reflex wall. Every R-1f number for Cube 2, including the rung at which it passes or "
                 "fails, stays away from anyone who edits the coach. World of Padman is not used by R-1f.")

# ---------------------------------------------------------------- the harness (design section 4 and H446)
HARNESS = {"wander_mean_run": 8, "jump_p": 0.05, "dead_fire": "alternate, pressed first",
           "reload": "press when self.ammo_mag is a number equal to 0 and extra.reloading is not True, never on two "
                     "steps in a row (H446 item 1)"}
NOISE_SIGMA_DEG = 1.0

# ---------------------------------------------------------------- the crash rule (R-1b's, unchanged)
RESUME_NOTE = r"D:\wt\reflex-night\RESUME.md"
LAUNCH_RETRIES = 3
CONSISTENT_IN_A_ROW = 10
RANDOM_CRASH_PAUSE_OVER = 30
REPLAYS_NO_VERDICT_PAUSE_AT = 30
MISMATCH_PAUSES = True
STALL_S = 120.0
KILL_S = 300.0
HEARTBEAT_STEPS = 100
PAUSE_DECISIONS = ("resume", "end")
DISK_BAR_GB = 10.0
LOG_KEY = "log_path"
LOG_TAIL_LINES = 40
NO_WRITE_ROOTS = ("D:/fps-slr/reflex-r1f", "D:/fps-slr/reflex-r1e", "D:/fps-slr/reflex-r1d", "D:/fps-slr/reflex-r1c",
                  "D:/fps-slr/reflex-r1b", "D:/fps-slr/reflex-r1", "D:/fps-slr/adapters/work")
GAME_STATE_TEXT = {
    "crash_rule_end": "Ended by the crash rule. This game counts as not cleared. An event of the test setup",
    "complete": "Every training and every evaluation unit of this game is complete",
    "training": "The networks of this game are training toward the next rung",
    "waiting": "Both networks of this game are at a rung; its tests are running or waiting",
    "go": "GO for this game at the rung named: decent level reached, selected for use",
    "no_go": "NO GO for this game: no rung passed up to the top rung",
}
GAME_STATES = ("training", "waiting", "go", "no_go", "crash_rule_end")
STOPPED_STATES = ("go", "no_go", "crash_rule_end")


def plan_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def eval_body_names() -> tuple[str, ...]:
    return tuple(EVAL_BODIES)


def eval_units(game: str) -> list[str]:
    """Every test unit a game can have: the fixed arms, then per rung the screening and the confirmation units."""
    out = fixed_units(game)
    for n in RUNGS:
        out += screen_units(game, n) + confirm_units(game, n)
    return out


def planned_numbers() -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}

    def add(n: int, what: str) -> None:
        out.setdefault(int(n), []).append(what)

    def add_set(gs: list[int], what: str) -> None:
        for x in gs:
            add(x, f"{what} group")
            for k in range(EVAL_EPISODES):
                add(episode_seed(x, k), f"{what} episode seed")
        add(launch_seed(gs[0]), f"{what} launch seed")
    for g in GAME_ORDER:
        add_set(screen_groups(g), f"{g} screening set A")
        for n in RUNGS:
            add_set(confirm_groups(g, n), f"{g} rung {n} confirmation set C")
        for s in SEEDS:
            tg = train_groups(g, s)
            for x in tg:
                add(x, f"{g} seed {s} training group")
                for k in range(TRAIN_EPISODES_PER_GROUP):
                    add(episode_seed(x, k), f"{g} seed {s} training episode seed")
            add(launch_seed(tg[0]), f"{g} seed {s} training launch seed")
        for j in range(SMOKE_GROUPS_PER_GAME):
            x = smoke_group(g) + j
            add(x, f"{g} smoke group")
            for k in range(TRAIN_EPISODES_PER_GROUP):
                add(episode_seed(x, k), f"{g} smoke episode seed")
            add(launch_seed(x), f"{g} smoke launch seed")
    return out


def plan_dict() -> dict[str, Any]:
    return {"experiment": EXPERIMENT, "source": SOURCE, "source_base": SOURCE_BASE, "draft": DRAFT,
            "plan_sha256": plan_hash(), "games": GAMES, "game_order": GAME_ORDER, "lanes": LANES,
            "layer": LAYER_VERSION, "contract": CONTRACT, "steps_per_episode": STEPS_PER_EPISODE,
            "screen_groups": {g: screen_groups(g) for g in GAME_ORDER},
            "confirm_groups": {g: {n: confirm_groups(g, n) for n in RUNGS} for g in GAME_ORDER},
            "rollout": ROLLOUT, "block_rollouts": BLOCK_ROLLOUTS, "blocks_per_game": BLOCKS_PER_GAME,
            "rungs": RUNGS, "steps_per_game": STEPS_PER_GAME, "eval_bodies": EVAL_BODIES,
            "fixed_bodies": FIXED_BODIES, "screen_bodies": SCREEN_BODIES, "confirm_bodies": CONFIRM_BODIES,
            "floors": {g: str(v) for g, v in FLOORS.items()}, "floor_source": FLOOR_SOURCE, "p_bar": str(P_BAR),
            "registered_pairs": REGISTERED_PAIRS, "fixed_rule_arm": FIXED_RULE_ARM, "held_out": HELD_OUT,
            "held_out_rule": HELD_OUT_RULE, "visible_hit_unit": VISIBLE_HIT_UNIT, "registered_count": REGISTERED_COUNT,
            "go_rule": GO_RULE_TEXT, "harness": HARNESS, "decisions": DECISIONS, "disclosure": DISCLOSURE,
            "held_out_line": HELD_OUT_LINE, "planned_numbers": len(planned_numbers())}
