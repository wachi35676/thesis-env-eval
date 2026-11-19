"""Contract 1.4 for Red Eclipse 2.0.0 (fix group ``contract_1_4``, off by default). A rebuild game of the
rebuild family (ufa/c14_pilot_runs/REBUILD-PLAN.md section 2), prepared like the black_shades pilot.

The group needs the c14 hook (``hook/c14/ufa_hook.cpp`` plus ``hook/c14/patch_source_c14.py``), built
into its own scratch game tree from the pristine source (plan section 0b, C1). With the group on the
adapter sets ``UFA_C14=1`` and runs the binary of the tree named by config ``game_dir``. It refuses to
launch when no such tree is configured or the tree lies inside the shared work root (every tree there
runs a hook without the c14 block), when the bug guard list is not empty (C2), and at the first reply
that lacks the hook's ``"c14"`` marker.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state``: ``on_ground`` is the game's own floor test ``physstate >= PHYS_SLOPE``
  (shared/ents.h:126, 166; the same term in game/physics.cpp:745), evaluated by the c14 hook and sent
  as ``c14.floor``; ``on_ladder`` is the game's ``onladder`` (ents.h:162, written by updatematerial,
  physics.cpp:1057); ``mode`` is "liquid" while the game's ``inliquid`` is set (physics.cpp:1056), "dry" while it
  is clear (ruling H262, 2026-11-20), null only when the reply lacks the flag. ``wall_contact`` is null: the game's parkour impulse is wall run and climb, not every
  touch, so it is not claimed as contact (plan section 2.1, offered to the reviewer).
* ``extra.streak``: ``life_kills`` is the agent's ``clientstate::spree`` (game/game.h:638), which the
  server raises on each kill and zeroes on death (server.cpp:4417-4444) and the client copies from the
  kill message (client.cpp:2855). After the agent dies the client keeps the old value until its
  respawn clears it (game.h:926), so it is null while the game's own state says the agent is not alive.
  ``announced`` lists the game's own obituary words for the spree and multi-kill style bits
  (FRAG_SPREE1-4, FRAG_MKILL1-3, game.h:328-334, worded in game.cpp killed) of kills BY the agent in
  this step, named by the hook. ``death_streak`` is null (the game keeps none).
* ``extra.objective``: one ``match_clock`` row: ``timer_s`` is the game's own ``timeremaining`` in
  seconds as last set by the server's tick (client.cpp:3223-3226, game.cpp:1848), sent raw by the
  shipped hook as ``timeremaining_s``; ``state`` is the game state name (the shipped name table,
  gamemode.h). ``progress``, ``owner``, ``count`` and ``goal`` are absent or null (deathmatch has no
  point limit to reach in the launched config).
* ``episode.outcome``: CLAIMED ONLY when the launched configuration has no adapter step cap
  (``max_steps`` 0), so the episode can end only at the game's own intermission. Then it is "won" when
  the game's own end of match announcement at intermission is S_V_YOUWIN (scoreboard.cpp showscores:
  the agent heads the score group, or its team does in a team mode), "lost" when it is S_V_YOULOSE,
  and "unknown" at a draw (S_V_DRAW) or when no announcement came. The hook latches only an
  announcement made while the game state is intermission, so a duel or survivor round win during play
  never sets it. With a step cap (every pilot run of ``ufa.c14_pilot`` sets one) the outcome is not
  claimed and the key is absent.
* Not claimed: zone (no named regions in deathmatch), buys (no shop), dropped_by (dropped weapons are
  projectiles, not item rows). zoom and drop are NOT declared: the c14 hook can take both as optional
  trailing step fields, but the adapter never sends them in this step, zoom waits for a live fov proof
  (ruling 6) and drop for a live proof of the game's own weapdrop.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: the hook's switch (hook/c14/ufa_hook.cpp), set only with the group on
SWITCH_ENV = "UFA_C14"
#: the marker the c14 hook adds to every reply while the switch is set
MARKER = "c14"
#: every tree under this root runs a hook without the c14 block (default, hook only and other trees)
SHARED_ROOT = "/mnt/d/fps-slr/adapters/work"
#: the agent's alive state (CS_ALIVE, game.h), as in adapter.py
CS_ALIVE = 0
#: the hook's names of the game's own end of match announcements, mapped to the 1.4 outcome
OUTCOME = {"youwin": "won", "youlose": "lost", "draw": "unknown"}

CLAIMS = {
    "extra.move_state": ("on_ground from the game's floor test physstate >= PHYS_SLOPE (ents.h:126, "
                         "physics.cpp:745) evaluated by the c14 hook; on_ladder the game's onladder; mode "
                         "'liquid' or 'dry' (H262) from inliquid; wall_contact null"),
    "extra.streak": ("life_kills the agent's clientstate::spree (game.h:638, set from N_DIED, client.cpp:2855), "
                     "null while not alive; announced the game's obituary words of the spree and multi-kill "
                     "style bits of the agent's kills this step (game.h:328-334); death_streak null"),
    "extra.objective": ("match_clock: timer_s the game's own timeremaining in seconds (client.cpp:3223-3226), "
                        "state the game state name; progress and owner null"),
}
OUTCOME_CLAIM = ("won or lost from the game's own end of match announcement (S_V_YOUWIN or S_V_YOULOSE, "
                 "scoreboard.cpp showscores) latched by the c14 hook only during intermission; unknown at a "
                 "draw or with no announcement; claimed only when max_steps is 0")


class C14LaunchRefused(RuntimeError):
    """The group is on but this launch cannot run the c14 hook (fail closed)."""


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def outcome_claimed(config: Mapping[str, Any] | None) -> bool:
    """True only when the launched configuration has no adapter step cap, so the episode can end only at
    the game's own intermission. A fixed rule on the configuration, never derived from a run."""
    return int((config or {}).get("max_steps") or 0) == 0


def check_launch(config: Mapping[str, Any] | None, merged: Mapping[str, Any]) -> None:
    """Refuse a group on launch that would not run the c14 hook from its own scratch tree, or that
    carries a bug guard list (condition C2). Called before anything is started."""
    cfg = config or {}
    if merged.get("ufa_bugs"):
        raise C14LaunchRefused("contract_1_4: the bug guard list must be empty (REBUILD-PLAN 0b, C2)")
    gd = cfg.get("game_dir")
    if not gd:
        raise C14LaunchRefused("contract_1_4: no c14 runtime configured (config game_dir); the shared tree "
                               "runs the old hook")
    s = str(gd).replace("\\", "/").rstrip("/")
    root = SHARED_ROOT.rstrip("/")
    if s == root or s.startswith(root + "/"):
        raise C14LaunchRefused(f"contract_1_4: game_dir {s} is inside the shared work tree, not a c14 build")


def env(e: dict[str, str]) -> dict[str, str]:
    e[SWITCH_ENV] = "1"
    return e


def caps(c: dict[str, Any], config: Mapping[str, Any] | None) -> dict[str, Any]:
    claims = dict(CLAIMS)
    if outcome_claimed(config):
        claims["episode.outcome"] = OUTCOME_CLAIM
    return mark_caps_1_4(c, claims=claims, zoom=False, drop=False,
                         notes="Red Eclipse: move_state, streak and the match clock from the c14 hook; outcome "
                               "only without a step cap. No zoom or drop declared (no live proof yet).")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any], config: Mapping[str, Any] | None) -> dict[str, Any]:
    m = raw.get(MARKER)
    if not isinstance(m, dict):
        raise RuntimeError("contract_1_4: the game reply lacks the c14 marker, so the binary does not run "
                           "the c14 hook with UFA_C14 set (fail closed)")
    p = raw.get("p") or {}
    alive = p.get("state") == CS_ALIVE
    fl, lad, liq = m.get("floor"), m.get("ladder"), m.get("liquid")
    obs["extra"]["move_state"] = {"on_ground": None if fl is None else bool(fl),
                                  "wall_contact": None,
                                  "on_ladder": None if lad is None else bool(lad),
                                  "mode": None if liq is None else ("liquid" if liq else "dry")}
    sp = m.get("spree")
    an = m.get("announced")
    obs["extra"]["streak"] = {"life_kills": int(sp) if (alive and isinstance(sp, int) and sp >= 0) else None,
                              "death_streak": None,
                              "announced": [str(x) for x in an] if isinstance(an, list) else []}
    gs = obs["extra"].get("phase", {}).get("name") if isinstance(obs["extra"].get("phase"), dict) else None
    tr = raw.get("timeremaining_s")
    obs["extra"]["objective"] = [{"id": "match_clock", "kind": "match_clock", "progress": None,
                                  "timer_s": tr if isinstance(tr, (int, float)) and not isinstance(tr, bool) else None,
                                  "owner": None, "state": gs}]
    if outcome_claimed(config):
        ep = obs["episode"]
        ep["outcome"] = OUTCOME.get(m.get("outcome"), "unknown") if ep.get("done") else None
    return obs
