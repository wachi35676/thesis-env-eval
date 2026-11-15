"""The plan of experiment R-1 and its pass rule, written into code BEFORE any run.

Source: docs/fps-expansion/reflex-explore/JUDGEMENT-2026-11-15.md section 4. Every reading and
bar below is the judgement's, in its words where it gives them. Where the judgement was not
specific, the choice made here is marked ASSUMPTION and listed in R1-READY-2026-11-15.md.

The hash of this file (``plan_hash``) is stamped into the manifest at the FIRST launch of a real
run. Every later launch and the analysis refuse when the hash differs, so the pass rule cannot
change after a number has been seen.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

EXPERIMENT = "R-1"
JUDGEMENT = "docs/fps-expansion/reflex-explore/JUDGEMENT-2026-11-15.md section 4"

# ---------------------------------------------------------------- games
#: Fixed by the judgement's rule, not by any result. Neither is held out
#: (coach-v3/ROUNDS-REGISTRATION.md section 19). Slot numbers place each game's seed block.
GAMES: dict[str, dict[str, Any]] = {
    "openarena": {"slot": 0, "G": 40, "launch_config": {"bots": 3, "port_lo": 40872, "skip_memory_guard": True},
                  "config_note": "the pristine default runtime of the adapter (no rt or home key, as the H8 "
                                 "go check pointed every build at the default pristine runtime), 3 bots as "
                                 "the census and H8. port_lo 40872: the adapter block is 40860 to 40879, so 8 ports remain above "
                                 "it (review A14: 40876 left only four). R-1 never runs beside another "
                                 "game job, so the H8 (40864) and rounds (40870) starts cannot meet it; the "
                                 "adapter still searches for a free port from there. skip_memory_guard as the H8 go check (R-1 has its "
                                 "own guard)",
                  "smoke_steps_per_s": 405, "family": "WSL"},
    "assaultcube": {"slot": 1, "G": 4, "launch_config": {},
                    "config_note": "the adapter's own defaults (map ac_complex, mode 8, 3 bots, medium, the "
                                   "pristine BINARY). No hook build, nothing armed",
                    "smoke_steps_per_s": 1597, "family": "WSL"},
}
HELD_OUT = frozenset({
    "ballpoint_breach", "cube_2_sauerbraten", "dungeon_of_quake", "g_2_slowa_do_ojca_dyr", "ironsight",
    "last_line", "nquake", "openfire", "quest_for_nothing", "system_hazard", "turf_war_taipei",
    "world_of_padman"})
LAYER_VERSION = "1.1"
STEPS_PER_EPISODE = 1000

# ---------------------------------------------------------------- seeds
#: R-1's own band. ASSUMPTION: the judgement proposed each game's development range (offsets 900
#: to 999 of its band); those are the coach's development seeds, "taken in order from 900"
#: (ROUNDS-REGISTRATION.md 5.1), so a collision with coach development is possible there. R-1
#: therefore takes a band outside every game band: groups 368000 to 369999. Game bands end at
#: 365999 (G at most 65), the coach rounds' episode seeds end at 3,659,992, and the expansion's
#: used groups end at 23,899. Episode seeds are 3,680,000 to 3,699,999, inside the magnitude the
#: rounds already pass to both adapters. ``r1 verify-seeds`` proves it on disk before a run.
BAND_BASE = 368000
BAND_TOP = 369999


def block_base(game: str) -> int:
    return BAND_BASE + 1000 * GAMES[game]["slot"]


#: offsets inside a game's block of 1,000 groups
PART1_OFFSETS = tuple(range(0, 6))           # six groups, three episodes each
GOCHECK_OFFSETS = tuple(range(100, 106))     # six FRESH groups, six episodes each
TRAIN_OFFSETS = tuple(range(200, 700))       # training episodes, nine per group (k 0 to 8), 4,500 in all
PART1_EPISODES = 3
GOCHECK_EPISODES = 6
TRAIN_EPISODES_PER_GROUP = 9                 # k 0 to 8, so no episode seed ends in 9, the launch digit
DRYRUN_BASE = 399000                         # stand in only, never a game, never reported


def groups(game: str, part: str) -> list[int]:
    off = {"part1": PART1_OFFSETS, "gocheck": GOCHECK_OFFSETS}[part]
    return [block_base(game) + o for o in off]


def episode_seed(group: int, k: int) -> int:
    return 10 * int(group) + int(k)


def launch_seed(first_group: int) -> int:
    """10 times the first group of the block plus 9 (the rounds' rule), so never an episode seed."""
    return 10 * int(first_group) + 9


def train_episode_seed(game: str, k: int) -> int:
    """The k-th training episode: group base+200+k//9, episode k%9. Refuses past 4,500."""
    if not 0 <= k < len(TRAIN_OFFSETS) * TRAIN_EPISODES_PER_GROUP:
        raise ValueError(f"training episode {k} is outside the R-1 training block")
    g = block_base(game) + TRAIN_OFFSETS[0] + k // TRAIN_EPISODES_PER_GROUP
    return episode_seed(g, k % TRAIN_EPISODES_PER_GROUP)


def planned_numbers() -> dict[int, list[str]]:
    """Every group, episode seed and launch seed R-1 will use, with what it is."""
    out: dict[int, list[str]] = {}

    def add(n: int, what: str) -> None:
        out.setdefault(int(n), []).append(what)
    for g in GAMES:
        for part, eps in (("part1", PART1_EPISODES), ("gocheck", GOCHECK_EPISODES)):
            gs = groups(g, part)
            for x in gs:
                add(x, f"{g} {part} group")
                for k in range(eps):
                    add(episode_seed(x, k), f"{g} {part} episode seed")
            add(launch_seed(gs[0]), f"{g} {part} launch seed")
        tg = [block_base(g) + o for o in TRAIN_OFFSETS]
        for x in tg:
            add(x, f"{g} training group")
            for k in range(TRAIN_EPISODES_PER_GROUP):
                add(episode_seed(x, k), f"{g} training episode seed")
        add(launch_seed(tg[0]), f"{g} training launch seed")
    return out


#: The network seed. D's recipe as written ("seed 4242"); it seeds torch and the sampler only.
#: It is the pilot training seed of H8 and H9 too; a network seed is a recipe constant, not a
#: game seed, and no game receives it.
TRAIN_SEED = 4242
TRAIN_STEPS = 1_000_000                      # rounded down to whole rollouts by track.budget_steps

#: The one run root (audit condition C6, review P2-13). A run anywhere else is a new experiment
#: and the harness refuses a real run elsewhere. Never under D:/fps-slr/adapters/work or a census folder.
RUN_ROOT = "D:/fps-slr/reflex-r1"
#: Not honoured from a manifest in a real run (review P1-2): fixed here, under the plan hash.
FORCE_TRAIN = False

#: The smoke band (review P1-6): groups 367000 to 367099, outside the 10,138 planned numbers and
#: every game band. Smoke streams are never analysed and never reported.
SMOKE_BASE = 367000
SMOKE_EPISODES = 2
SMOKE_STEPS = 200


def smoke_base(game: str) -> int:
    return SMOKE_BASE + 50 * GAMES[game]["slot"]


def smoke_numbers() -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for g in GAMES:
        base = smoke_base(g)
        for x in range(base, base + 10):
            out.setdefault(x, []).append(f"{g} smoke group")
            for k in range(SMOKE_EPISODES):
                out.setdefault(episode_seed(x, k), []).append(f"{g} smoke episode seed")
        out.setdefault(launch_seed(base), []).append(f"{g} smoke launch seed")
        for k in range(27):                                   # up to 27 short training episodes
            out.setdefault(episode_seed(base + 20 + k // 9, k % 9), []).append(f"{g} smoke training episode seed")
        out.setdefault(launch_seed(base + 20), []).append(f"{g} smoke training launch seed")
    return out


# ---------------------------------------------------------------- bodies
PART1_BODIES = ("coach_helper", "coach_lead3", "coach_lead_range",       # the aim swap, coach_v2 as shipped
                "coach_helper_db", "coach_lead3_db",                     # printed extras behind the debounce
                "random", "h8blind", "h8blind_raw", "holdaim")           # D's four untrained bodies
GOCHECK_BODIES = ("random", "holdaim", "track_trained", "track_untrained", "track_rule_aim",
                  "track_rule_aim_range", "track_rule_aim_open")         # the two last: review P0-1

# ---------------------------------------------------------------- the pass rule
ALPHA = 0.05                                 # "p at or below 0.05"
ALPHA_NOTE = ("uncorrected: part 2 passes in at least one of two games, so there are two chances at 0.05 each; "
              "every write up states this (review P2-1)")
TEST = "exact one sided permutation test over all 924 assignments of the 12 group means, unpaired"
#: The unit of "hits" (review P1-7), fixed before any data. The judgement says "hits per episode",
#: and its recount and D's forensics count hit EVENTS. OpenArena sends one hit event per control step
#: whose amount is the number of hits in that step, so the unit is the number of the agent's own hit
#: events (in OpenArena: control steps with at least one hit). The amount summed is printed beside it
#: for every body as hit_amount and decides nothing.
HIT_UNIT = "hit events of the agent (source self, credit rule of ufa.env.agent_credit_excluded) per episode"

#: Part 1, reading P1-a, "the weak spot is the helper's": coach_lead3 above coach_helper on hits per
#: episode, p at or below ALPHA, in BOTH games. Both coach_v2 as shipped, no debounce (judgement).
#: VOID, not failed, in a game where coach_lead3 applied the lead on fewer than half of its steps
#: with a target (review P1-6 item 6: the lead never reached the game, so nothing was tested).
P1A = {"a": "coach_lead3", "b": "coach_helper", "key": "hits", "both_games": True,
       "void_if_lead_share_below": 0.5}
#: Part 1, reading P1-b, "the game can be trained on": the debounced blind body lands at least
#: 0.5 hits per 4,096 steps AND at least three times the undebounced one. Per game. A game that
#: fails P1-b is not trained. It rests on a handful of hits (review P2-12): say so wherever used.
P1B = {"body": "h8blind", "reference": "h8blind_raw", "min_hits_per_4096": 0.5, "min_ratio": 3.0}
#: Part 2. "A learned reflex beyond a rule exists" if, in at least one of the two games, (a), (b)
#: and every comparison of (c) hold by the same test at p at or below ALPHA. (c) AMENDED 2026-11-15
#: by the review (P0-1), before any data: the trained network must be above EACH of three rule aimed
#: copies of itself (fixed 3 degree gate, range trigger, open trigger), so a network that merely
#: learned to hold fire, or to fire more loosely than one rule, cannot pass.
P2 = {
    "a": {"a": "track_trained", "b": "track_untrained", "key": "hits"},
    "b": {"a": "track_trained", "b": "holdaim", "key": "fast_hits"},
    "c": [{"a": "track_trained", "b": b, "key": "hits"}
          for b in ("track_rule_aim", "track_rule_aim_range", "track_rule_aim_open")],
    "games_needed": 1,
}
#: Printed, decides nothing: the words "learned lead" are allowed only if the trained network is
#: also above all three rule copies on fast crossing hits by the same test (review P0-1 item 3).
LEARNED_LEAD_WORDING = [{"a": "track_trained", "b": b, "key": "fast_hits"}
                        for b in ("track_rule_aim", "track_rule_aim_range", "track_rule_aim_open")]
#: Printed for every body whatever happens.
PRINTED = ("hits", "hit_amount", "damage", "kills", "shots", "hits_per_shot", "fast_hits", "view_modes")
#: "No second recipe, no second seed, no longer budget if it fails."
NO_RETRY = True

#: The wording each outcome allows (review, "What the write up may say"). Fixed under the hash.
OUTCOMES = {
    "abc_pass": "One network, trained once, landed more hit events per episode than its untrained self, more fast "
                "crossing hits than aim held, and more hit events than the same network with each of three rules "
                "aiming for it, on 6 seed groups in the game named, at an uncorrected 0.05 in one of two games. "
                "Its movement was trained with its own aim. Nothing follows about bugs or the mix, nor that "
                "training reliably gives such a network. Next by the judgement: option 1",
    "ac_pass_b_fail": "The network beat its untrained self and every rule aimed copy of itself on hit events, but "
                      "was not shown above aim held on fast crossing hits. The pass rule is not met. Reported as "
                      "measured. Next: option 4",
    "a_pass_c_fail": "A network was trained. It was not shown to land more hits than a rule aiming for it. The test "
                     "had 6 groups per arm and could see only large differences; the observed differences and the "
                     "reverse tests are printed. Next: option 4",
    "a_fail": "This recipe at one seed and 1,000,000 steps was not shown to beat its untrained self. Nothing follows "
              "about whether these games can be trained. Next: option 4 without a trained network",
    "not_trained": "No game passed P1-b, so no network was trained. The gate rests on a handful of hits; its counts "
                   "are printed. No statement about learning follows",
    "incomplete": "A game passed P1-b but its training is held after repeated failures. No part 2 outcome is "
                  "given while a training is broken (review P2-5)",
    "p1a_pass": "With the lead the coach landed more hit events in both games: instrument evidence for the aim "
                "phase, kept from whoever edits the coach before Round 2 is frozen. No size is carried to other "
                "games and nothing is claimed about bugs",
    "p1a_fail_both": "The lead was not shown to add hit events in both games, with 6 groups. Not: the lead does not "
                     "help",
    "p1a_void": "In at least one game the lead was applied on fewer than half of the coach's steps with a target, "
                "so P1-a tested nothing there and is void, not failed",
}


def plan_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def plan_dict() -> dict[str, Any]:
    nums = planned_numbers()
    return {"experiment": EXPERIMENT, "source": JUDGEMENT, "plan_sha256": plan_hash(), "games": GAMES,
            "layer": LAYER_VERSION, "steps_per_episode": STEPS_PER_EPISODE,
            "band": [BAND_BASE, BAND_TOP], "groups": {g: {p: groups(g, p) for p in ("part1", "gocheck")}
                                                     for g in GAMES},
            "train_seed": TRAIN_SEED, "train_steps": TRAIN_STEPS, "part1_bodies": PART1_BODIES,
            "gocheck_bodies": GOCHECK_BODIES, "run_root": RUN_ROOT, "force_train": FORCE_TRAIN,
            "smoke_base": SMOKE_BASE,
            "pass_rule": {"alpha": ALPHA, "alpha_note": ALPHA_NOTE, "test": TEST, "hit_unit": HIT_UNIT, "P1a": P1A,
                          "P1b": P1B, "P2": P2, "learned_lead_wording": LEARNED_LEAD_WORDING, "printed": PRINTED,
                          "no_retry": NO_RETRY},
            "outcomes": OUTCOMES, "planned_numbers": len(nums),
            "planned_distinct": len(nums) == sum(len(v) for v in nums.values())}
