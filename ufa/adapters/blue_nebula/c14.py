"""Contract 1.4 for Blue Nebula 1.6.1 (fix group ``contract_1_4``, off by default). A rebuild game of the
rebuild family (ufa/c14_pilot_runs/REBUILD-PLAN.md section 3), prepared like the red_eclipse rebuild
(its sibling engine).

The group needs the c14 hook (``hook/c14/ufa_hook.cpp`` plus ``hook/c14/patch_source_c14.py``), built
from the pristine v1.6.1 source into its own scratch tree (plan section 0b, C1). With the group on the
adapter sets ``UFA_C14=1`` and runs the binary named by config ``binary``. It refuses to launch when no
binary is configured, when the binary or the home directory lies inside a shared tree (the shared
work tree ``/root/ufa/R46012`` and every other tree there runs a hook without the c14 block), when the
bug guard list is not empty (C2), and at the first reply that lacks the hook's ``"c14"`` marker. The
data directory (``GAME_DIR``, the working directory of every launch) stays the shared copy of the
release data and is only read, as it always was.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state``: ``on_ground`` is the game's own floor test ``physstate >= PHYS_SLOPE``
  (shared/ents.h:76, 113; the same term in game/physics.cpp:765), evaluated by the c14 hook and sent
  as ``c14.floor``; ``on_ladder`` is the game's ``onladder`` (ents.h:109, written by updatematerial,
  physics.cpp); ``mode`` is "liquid" while the game's ``inliquid`` is set, "dry" while it is clear (ruling
  H262, 2026-11-20), null only when the reply lacks the flag.
  ``wall_contact`` is null: the game's ``blocked`` is set on any slide, including a steep floor, so it
  is not claimed as wall contact (plan section 3.5).
* ``extra.streak``: ``life_kills`` is the agent's ``clientstate::spree`` (game/game.h:552), which the
  server raises on each kill and zeroes on death and the client copies from the kill message
  (client.cpp:2471, 2486). After the agent dies the client keeps the old value until its respawn
  clears it (game.h:771), so it is null while the game's own state says the agent is not alive.
  ``announced`` lists the game's own obituary words for the spree and multi-kill style bits
  (FRAG_SPREE1-4, FRAG_MKILL1-3, game.h:274-279, worded in game.cpp killed) of kills BY the agent in
  this step, named by the hook. ``death_streak`` is null (the game keeps none).
* ``extra.objective``: one ``match_clock`` row: ``timer_s`` is the game's own ``timeremaining`` in
  seconds as last set by the server's tick (game.cpp timeupdate, server.cpp timeleft), sent raw by the
  shipped hook as ``timeremaining_s``; the game's -1 (no time limit, server.cpp changemap) gives null.
  ``state`` is the game state name from the game's own name table (game/gamemode.h ``gamestates``).
  ``progress``, ``owner``, ``count`` and ``goal`` are absent or null (the launched config has no point
  limit to reach).
* ``episode.outcome``: CLAIMED ONLY when the launched configuration has no adapter step cap
  (``max_steps`` 0), so the episode can end only at the game's own intermission. Then it is "won" when
  the game's own end of match announcement at intermission is S_V_YOUWIN (scoreboard.cpp showscores:
  in a team mode the game announces it only when the agent is in the winning team's group, which the
  game names in the same announcement; in free for all when the agent heads the score group), "lost"
  when it is S_V_YOULOSE, and "unknown" at a draw (S_V_DRAW) or when no announcement came (for example
  the agent is a spectator, for whom the game announces nothing). The hook latches only an
  announcement made while the game state is intermission, so a duel or survivor round win during play
  never sets it. With a step cap (every pilot run of ``ufa.c14_pilot`` sets one) the outcome is not
  claimed and the key is absent.
* Not claimed: zone (materials are not named regions), buys (no shop), dropped_by (no item list in this
  hook). zoom and drop are NOT declared: the rifle, the only zoom weapon, is not in the launched loadout
  and its pickups are removed (no live fov proof is possible, ruling 6); the c14 hook takes no zoom or
  drop input.
"""
from __future__ import annotations

import posixpath
from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: the hook's switch (hook/c14/ufa_hook.cpp), set only with the group on
SWITCH_ENV = "UFA_C14"
#: the marker the c14 hook adds to every state reply while the switch is set
MARKER = "c14"
#: shared trees: every binary and home under these runs or serves a hook without the c14 block
SHARED_ROOTS = ("/root/ufa", "/root/ufa-R46012", "/mnt/d/fps-slr/adapters/work")
#: the agent's alive state (CS_ALIVE, game.h), as in adapter.py
CS_ALIVE = 0
#: the game's own state names (game/gamemode.h, gamestates[0]), indexed by game::gamestate
GAMESTATES = ("waiting", "getmap", "sendmap", "readying", "gameinfo", "playing", "overtime",
              "intermission", "voting")
#: the hook's names of the game's own end of match announcements, mapped to the 1.4 outcome
OUTCOME = {"youwin": "won", "youlose": "lost", "draw": "unknown"}

CLAIMS = {
    "extra.move_state": ("on_ground from the game's floor test physstate >= PHYS_SLOPE (ents.h:76, 113, "
                         "physics.cpp:765) evaluated by the c14 hook; on_ladder the game's onladder; mode "
                         "'liquid' or 'dry' (H262) from inliquid; wall_contact null"),
    "extra.streak": ("life_kills the agent's clientstate::spree (game.h:552, set from N_DIED, client.cpp:2486), "
                     "null while not alive; announced the game's obituary words of the spree and multi-kill "
                     "style bits of the agent's kills this step (game.h:274-279); death_streak null"),
    "extra.objective": ("match_clock: timer_s the game's own timeremaining in seconds (game.cpp timeupdate), "
                        "null at the game's -1 (no limit); state the game's own state name (gamemode.h "
                        "gamestates); progress and owner null"),
}
OUTCOME_CLAIM = ("won or lost from the game's own end of match announcement (S_V_YOUWIN or S_V_YOULOSE, "
                 "scoreboard.cpp showscores: in a team mode YOUWIN only when the agent is in the group of "
                 "the team the game names as winner) latched by the c14 hook only during intermission; "
                 "unknown at a draw or with no announcement; claimed only when max_steps is 0")


class C14LaunchRefused(RuntimeError):
    """The group is on but this launch cannot run the c14 hook (fail closed)."""


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def outcome_claimed(config: Mapping[str, Any] | None) -> bool:
    """True only when the launched configuration has no adapter step cap, so the episode can end only at
    the game's own intermission. A fixed rule on the configuration, never derived from a run."""
    return int((config or {}).get("max_steps") or 0) == 0


def _shared(path: Any) -> str | None:
    """The normalised path when it lies inside a shared tree, or when it is not absolute (a relative
    path resolves against the launch's working directory, the shared data folder); None otherwise."""
    s = str(path).replace("\\", "/")
    if not s.startswith("/"):
        return s
    s = "/" + posixpath.normpath(s).lstrip("/")
    for root in SHARED_ROOTS:
        if s == root or s.startswith(root + "/"):
            return s
    return None


def check_launch(config: Mapping[str, Any] | None, merged: Mapping[str, Any]) -> None:
    """Refuse a group on launch that would not run the c14 hook from its own scratch tree, that would
    write into a shared home, or that carries a bug guard list (condition C2). ``config`` is the
    caller's own configuration (the merged one always carries the shared default binary). Called
    before anything is started."""
    cfg = config or {}
    if merged.get("ufa_bugs"):
        raise C14LaunchRefused("contract_1_4: the bug guard list must be empty (REBUILD-PLAN 0b, C2)")
    b = cfg.get("binary")
    if not b:
        raise C14LaunchRefused("contract_1_4: no c14 runtime configured (config binary); the shared binary "
                               "runs the old hook")
    s = _shared(b)
    if s is not None:
        raise C14LaunchRefused(f"contract_1_4: binary {s} is inside a shared tree or not absolute, not a c14 build")
    h = cfg.get("home_dir")
    if not h:
        raise C14LaunchRefused("contract_1_4: no scratch home configured (config home_dir); the default home "
                               "is the shared tree's")
    s = _shared(h)
    if s is not None:
        raise C14LaunchRefused(f"contract_1_4: home_dir {s} is inside a shared tree or not absolute")


def env(e: dict[str, str]) -> dict[str, str]:
    e[SWITCH_ENV] = "1"
    return e


def caps(c: dict[str, Any], config: Mapping[str, Any] | None) -> dict[str, Any]:
    claims = dict(CLAIMS)
    if outcome_claimed(config):
        claims["episode.outcome"] = OUTCOME_CLAIM
    out = mark_caps_1_4(c, claims=claims, zoom=False, drop=False,
                        notes="Blue Nebula: move_state, streak and the match clock from the c14 hook; outcome "
                              "only without a step cap. No zoom (the only zoom weapon is not obtainable in the "
                              "launched loadout) or drop declared.")
    # 2026-11-24 (H398, RERUN-DEFECTS-DIAGNOSIS-2026-11-24.md section B): the adapter claims extra.items whenever
    # the Round 2 group items is on, but writes it only when the reply carries "items", which only the private
    # rollout hook build sends. Under contract_1_4 the claim is kept only if the reset reply of this launch carried
    # it, so contract 1.4 claims only what the running build sends. Nothing is changed when contract_1_4 is off.
    if isinstance(config, Mapping) and config.get("_c14_items_sent") is False:
        ob = out.get("obs")
        if isinstance(ob, dict) and "extra.items" in ob:
            del ob["extra.items"]
            out["contract_1_4"]["items_claim_dropped"] = "the running build sends no items field (H398)"
    return out


def _int(x: Any) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any], config: Mapping[str, Any] | None) -> dict[str, Any]:
    m = raw.get(MARKER)
    if not isinstance(m, dict):
        raise RuntimeError("contract_1_4: the game reply lacks the c14 marker, so the binary does not run "
                           "the c14 hook with UFA_C14 set (fail closed)")
    if isinstance(config, dict) and "_c14_items_sent" not in config:   # H398: first reply of this launch
        config["_c14_items_sent"] = "items" in raw
    p = raw.get("p") or {}
    alive = p.get("state") == CS_ALIVE
    fl, lad, liq = m.get("floor"), m.get("ladder"), m.get("liquid")
    obs["extra"]["move_state"] = {"on_ground": None if fl is None else bool(fl),
                                  "wall_contact": None,
                                  "on_ladder": None if lad is None else bool(lad),
                                  "mode": None if liq is None else ("liquid" if liq else "dry")}
    sp = m.get("spree")
    an = m.get("announced")
    obs["extra"]["streak"] = {"life_kills": int(sp) if (alive and _int(sp) and sp >= 0) else None,
                              "death_streak": None,
                              "announced": [str(x) for x in an] if isinstance(an, list) else []}
    gs = raw.get("gamestate")
    name = GAMESTATES[gs] if _int(gs) and 0 <= gs < len(GAMESTATES) else None
    tr = raw.get("timeremaining_s")
    timer = tr if isinstance(tr, (int, float)) and not isinstance(tr, bool) and tr >= 0 else None
    obs["extra"]["objective"] = [{"id": "match_clock", "kind": "match_clock", "progress": None,
                                  "timer_s": timer, "owner": None, "state": name}]
    if outcome_claimed(config):
        ep = obs["episode"]
        ep["outcome"] = OUTCOME.get(m.get("outcome"), "unknown") if ep.get("done") else None
    return obs
