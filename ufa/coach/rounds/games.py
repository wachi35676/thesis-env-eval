"""The games of ROUNDS-REGISTRATION.md section 15, and the fixed per game facts the driver needs.

G is the game's position in ``ufa/bugs/ext/census_games_2026-11-10.json`` counted from 1. The
order is copied here so that the driver never opens a file under ``ufa/bugs``; a test checks the
copy against the registration's own table. ``family`` is the census runtime family (the lane a
game runs in). ``screen`` marks the two games the registration says need the real screen.
"""
from __future__ import annotations

import re
from pathlib import Path

from dataclasses import dataclass


@dataclass(frozen=True)
class Game:
    G: int
    slug: str
    status: str            # measured, anchor, closed, not_measured
    census_cap: int
    minutes: float | None  # minutes of play for 36 episodes at 1,000 steps (section 15), None if not measured
    trigger: bool          # one of the 15 trigger fault games (Round 1)
    family: str            # WSL, native, web, none

    @property
    def measured(self) -> bool:
        return self.status in ("measured", "anchor")


_ROWS = [
    (1, "alien_arena", "measured", 1000, 8.4, 0, "WSL"),
    (2, "arena", "measured", 1000, 1.2, 0, "native"),
    (3, "ashworth_station", "measured", 1800, 7.7, 0, "web"),
    (4, "assaultcube", "measured", 2000, 5.6, 0, "WSL"),
    (5, "astra_floor", "measured", 2000, 1.2, 0, "web"),
    (6, "audioquake", "measured", 1000, 1.0, 0, "WSL"),
    (7, "ballpoint_breach", "measured", 2000, 2.1, 0, "web"),
    (8, "battle_of_bottles", "measured", 1000, 1.7, 0, "WSL"),
    (9, "black_shades", "measured", 1000, 3.2, 0, "WSL"),
    (10, "block_assault_cs_mt", "not_measured", 600, None, 0, "WSL"),
    (11, "blue_nebula", "measured", 2000, 3.1, 0, "WSL"),
    (12, "bserene_alifegames", "measured", 1000, 3.0, 0, "native"),
    (13, "chaosesque_anthology", "closed", 1000, None, 0, "none"),
    (14, "claude_of_duty", "measured", 1000, 12.6, 0, "web"),
    (15, "cube", "measured", 1000, 7.5, 0, "WSL"),
    (16, "cube_2_sauerbraten", "measured", 2000, 6.3, 0, "WSL"),
    (17, "dead_signal_exclusion_zone", "measured", 2000, 3.8, 0, "web"),
    (18, "dungeon_of_quake", "measured", 1000, 6.5, 0, "WSL"),
    (19, "dust_corridor", "measured", 1000, 13.9, 0, "web"),
    (20, "enemy_lines_3", "measured", 1000, 3.1, 1, "WSL"),
    (21, "et_legacy", "measured", 1000, 4.7, 0, "WSL"),
    (22, "ex_astris", "measured", 1000, 8.4, 0, "WSL"),
    (23, "forest_chung", "measured", 1800, 22.5, 1, "web"),
    (24, "fps2_unfa", "measured", 1000, 9.7, 1, "native"),
    (25, "g_2_slowa_do_ojca_dyr", "measured", 1000, 0.3, 1, "WSL"),
    (26, "godot_small_fps", "measured", 1000, 5.9, 1, "native"),
    (27, "greywatch", "measured", 1800, 8.5, 0, "web"),
    (28, "inexor", "measured", 2000, 3.1, 0, "WSL"),
    (29, "ironsight", "measured", 1000, 10.3, 0, "web"),
    (30, "irr_chung", "measured", 1000, 9.8, 1, "native"),
    (31, "keep_firing_3d", "measured", 1500, 10.8, 0, "native"),
    (32, "last_line", "measured", 2000, 19.9, 0, "native"),
    (33, "librequake", "measured", 1000, 8.5, 0, "WSL"),
    (34, "linkinland", "measured", 1000, 9.0, 0, "WSL"),
    (35, "monstersmash", "measured", 1000, 2.0, 1, "WSL"),
    (36, "nazi_zombies_portable", "anchor", 1000, 1.5, 0, "WSL"),
    (37, "nexuiz", "closed", 1000, None, 0, "WSL"),
    (38, "nquake", "measured", 1000, 1.3, 0, "WSL"),
    (39, "open_quartz", "measured", 1000, 3.3, 0, "WSL"),
    (40, "openarena", "measured", 1000, 1.7, 0, "WSL"),
    (41, "openfire", "anchor", 1000, 4.0, 0, "native"),
    (42, "operation_ironhold", "measured", 2000, 12.2, 1, "web"),
    (43, "phantom_overload", "measured", 1000, 2.7, 1, "native"),
    (44, "potato_killer", "measured", 600, 0.4, 1, "WSL"),
    (45, "quest_for_nothing", "measured", 1000, 1.0, 0, "WSL"),
    (46, "red_eclipse", "measured", 2000, 1.7, 0, "WSL"),
    (47, "red_planet_rampage", "measured", 1400, 18.4, 1, "native"),
    (48, "rexuiz_nexuiz_classic", "not_measured", 1000, None, 0, "WSL"),
    (49, "rind", "measured", 1000, 0.3, 1, "WSL"),
    (50, "sandbox_ursina", "measured", 600, 10.8, 0, "native"),
    (51, "sandstorm_cla_go", "measured", 1300, 1.0, 0, "web"),
    (52, "skruzd", "closed", 2000, None, 0, "none"),
    (53, "survive_the_night", "measured", 2000, 8.8, 0, "native"),
    (54, "system_hazard", "measured", 1500, 3.5, 0, "native"),
    (55, "the_communist_dogifesto", "closed", 2000, None, 0, "none"),
    (56, "theasis", "measured", 1800, 10.5, 1, "web"),
    (57, "tuer_truly_unusual_experience_of_revolut", "measured", 1000, 0.7, 0, "WSL"),
    (58, "turf_war_taipei", "measured", 1800, 7.8, 0, "web"),
    (59, "unvanquished", "measured", 1000, 5.5, 0, "WSL"),
    (60, "vortex_arena", "measured", 1000, 7.4, 0, "native"),
    (61, "warsow", "measured", 1000, 4.4, 0, "WSL"),
    (62, "world_of_padman", "measured", 1000, 5.5, 0, "WSL"),
    (63, "xo_beta", "measured", 2000, 6.4, 1, "native"),
    (64, "xonotic", "measured", 1000, 12.5, 0, "WSL"),
    (65, "zombie_survival_fps", "measured", 2000, 4.7, 1, "web"),
]

GAMES: dict[str, Game] = {r[1]: Game(r[0], r[1], r[2], r[3], r[4], bool(r[5]), r[6]) for r in _ROWS}
BY_G: dict[int, Game] = {g.G: g for g in GAMES.values()}
#: The 59 games of the rounds (section 3, "games").
MEASURED: list[str] = [g.slug for g in sorted(GAMES.values(), key=lambda g: g.G) if g.measured]
#: The 15 games Round 1 measures (section 8.2).
TRIGGER15: list[str] = [g.slug for g in sorted(GAMES.values(), key=lambda g: g.G) if g.trigger]
#: Declared difference 3: one launch per episode (ruling H24 (4)).
ONE_LAUNCH_PER_EPISODE: frozenset[str] = frozenset({"et_legacy", "openfire", "battle_of_bottles", "vortex_arena"})
#: Section 14: Greywatch needs the real GPU and irr chung an interactive session.
#: Section 35 item 9. The timing class of a game, read from the ``speed`` its adapter declares in its
#: capabilities source: lockstep (the game waits for every control step), timescale (the game runs a scaled clock)
#: or real time. A game whose adapter declares none, or more than one, is "unknown" and is treated as real time.
TIMING_CLASSES = {"lockstep": "lockstep", "timescale": "timescale", "realtime": "real time", "real_time": "real time"}


def timing_class(slug: str, root: Path | None = None) -> str:
    p = (root or Path(__file__).resolve().parents[3]) / "ufa" / "adapters" / slug / "adapter.py"
    try:
        found = set(re.findall(r'speed\s*=\s*["\']([a-z_ ]+)["\']', p.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return "unknown"
    kinds = {TIMING_CLASSES.get(x, "unknown") for x in found}
    return kinds.pop() if len(kinds) == 1 else "unknown"


#: Section 35 item 9, orchestrator ruling of 2026-11-15. Games whose own notes name run to run variation from inside
#: the engine that may involve thread timing. They run with nothing beside them, whatever their timing class.
RUNS_ALONE: dict[str, str] = {
    "openfire": "in process resets are not identical",
    "red_planet_rampage": "in process resets diverge after about 45 steps",
    "vortex_arena": "not deterministic across launches",
    "battle_of_bottles": "variation born in the Bullet step",
    "red_eclipse": "differs on its rendered path",
}


NEEDS_SCREEN: dict[str, str] = {"greywatch": "needs the real GPU", "irr_chung": "needs an interactive session"}

assert len(MEASURED) == 59 and len(TRIGGER15) == 15 and len(GAMES) == 65


def cheapest_first(slugs: list[str]) -> list[str]:
    """Section 17.10: games run cheapest first by the play time of section 15 (ties by G)."""
    return sorted(slugs, key=lambda s: (GAMES[s].minutes if GAMES[s].minutes is not None else 1e9, GAMES[s].G))

#: Section 19.3, the 12 held out games (student ruling H45). Rounds 0 and 1 only: from Round 2 on the group is
#: released (student, 2026-11-15), and round2.development_refusal_r2 refuses parked games alone.
HELD_OUT: frozenset[str] = frozenset({
    "ballpoint_breach", "cube_2_sauerbraten", "dungeon_of_quake", "g_2_slowa_do_ojca_dyr", "ironsight", "last_line",
    "nquake", "openfire", "quest_for_nothing", "system_hazard", "turf_war_taipei", "world_of_padman"})
#: Section 19.5, the parked games. No development pass and no reviewer time, measured in every round.
#: Section 26 took et_legacy off the list (H50). Section 27.12 puts it back (H58): its class question was settled
#: by the student in favour of the shipped default (medic), no further effort is spent on it, this is not a ceiling.
PARKED: frozenset[str] = frozenset({
    "forest_chung", "rind", "last_line", "xo_beta", "unvanquished", "monstersmash", "black_shades", "et_legacy"})


def development_refusal(slug: str) -> str | None:
    """Why a development run of this game is refused (sections 6 and 19), or None."""
    if slug in HELD_OUT:
        return f"{slug} is held out (section 19.4): no development run in Rounds 2 and 3"
    if slug in PARKED:
        return f"{slug} is parked (section 19.5): no development pass"
    return None
