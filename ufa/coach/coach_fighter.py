"""The general fighter: ``GenericCoachV3`` with switchable fight rules (stages S0 to S2,
with revision R1 of spec section 6, revision R2 of spec section 7, revision R3 of spec
section 8, revision R4 of spec section 9, revision R5 of spec section 10, revision R7
of spec sections 14, 14.2 and 15.10 and revision R8 of spec section 15.12).

NOT FOR A GAME RUN (R3-5).  The two posture switches ``posture_back`` (F5) and
``posture_close`` (F6) are not for use in a game run until the evidence named in
``POSTURE-EVIDENCE-2026-11-16.md`` exists. ``FIRST_CHECK`` and ``GeneralFighterFirstCheck``
keep both off.

A NEW file next to ``coach_v3.py``, which stays as shipped. ``GeneralFighter`` subclasses
``GenericCoachV3`` and reuses its perception, weapon, explorer, steering and trace code.
Build spec: ``docs/fps-expansion/coach-v3/design/FIGHTER-SPEC-S0-S2-2026-11-15.md``.

Still ONE generic coach. No game name and no per game branch appears below. Every fact
about a game arrives through the contract (the observation, the events and
``capabilities()``). The coach stays blind to planted bugs.

SWITCHES.  Every new rule sits behind a named switch in ``SWITCHES``. ``switches=None``
means all off. With all off the fighter IS ``GenericCoachV3`` by construction (R2-1):
``perceive`` and ``_decide_v3`` return v3's own methods and no line of the game model
runs. With any switch on, ``_f_ladder`` runs, a copy of v3's ``_decide_v3`` in which every
added line carries the marker ``# [F]``. A test removes the marked lines and compares the
rest with v3's source line by line. ``FIRST_CHECK`` is the set for the first closed loop
check (R2-13): ``scale``, ``one_life``, ``awareness`` and ``two_channel`` on, the two
posture switches off and the three R5 switches off. ``SECOND_CHECK`` is ``FIRST_CHECK``
with the three R5 switches on (``near_by_motion``, ``no_outside_look``,
``search_needs_route``). ``THIRD_CHECK`` is ``SECOND_CHECK`` with ``hint_guard`` (R7-3) on,
the set for a round with route hints. ``FOURTH_CHECK`` is ``THIRD_CHECK`` with the two R8
switches on (``near_by_motion_undeclared``, ``life_look_needs_fast_turn``), the body of the
standard round. ``ALL_ON`` has every switch on. ``ALL_ON_S24`` is
exactly the six switches of s2.4, every one on, the set the s2.4 fixture recorded as
``all_on``.

THE MIX.  About one action in ten is replaced by a random one and the coach is not told.
Every counter and belief below is built from observations and events. The one place the
coach's own decision enters is the fire_working window, which counts only steps on which
the coach offered the aim flag, and then only when the observation shows a shot left the
weapon, where the adapter reports shots at all (see the table).

ADAPTER CONTRACT.  What each rule needs the adapter to report, and what it does without.

  rule  switch         the adapter must report                 when that is absent
  ----  -------------  --------------------------------------  ----------------------------------
  F1    scale          capabilities()["units_per_m"]            the fighter walks at 1 unit per m
                                                                and samples its alive step lengths
                                                                that were at least a quarter of the
                                                                largest step so far. A step longer
                                                                than 3 x the running upper quartile
                                                                (once 4 samples exist) is a
                                                                teleport and never enters the
                                                                sample or the largest step (R3-2).
                                                                With at least 40 samples and the
                                                                median of the last 10 within 30 per
                                                                cent of the upper quartile of all,
                                                                units per m = that quartile / (5.0
                                                                m/s x one step), once per episode,
                                                                clearing the explorer map. Not set
                                                                after 200 alive steps: it stays at
                                                                1, source assumed_1, belief
                                                                scale_unknown true. A step with no
                                                                reported self.pos is not a step
  F2    one_life       self.alive, and either a respawn         the fighter stays careful for the
                       event with target self or the alive      whole episode (low health at 0.5,
                       flag going true again                    F5 keep away x 1.5), the safe side
  F3a   awareness      the attacker's id as the source of       F3a is silent. A source that is
                       damage_taken, equal to the id that       None, a class word, or an id never
                       body carries in the perceived list       perceived in this episode never
                                                                counts
  F3a   awareness      the attacker's id as the source of       a hurt with no source in view does
        (ending)       damage_taken, equal to the id of a       not end the outside look round
                       body perceived on that step, and         (R3-1). Without hp the low health
                       self.hp with hp_max                      mark never ends it
  F3b   awareness      self.alive or a respawn event with       without either the look round runs
                       target self, the perceived list, and     only in the episode's first life.
                       damage_taken                             Without damage events only a
                                                                perceived enemy cancels the wait
  F3ab  awareness      self.yaw_deg (the turn is measured),     without yaw the look round runs to
                       self.fov_deg and humanlike.aspect        its guard of twice the expected
                       (the turn speed is chosen)               steps. Without fov_deg it uses
                                                                v2's sweep turn
  F3c   awareness      the perceived list, and a kill event     a sighting of a killed enemy is
                       naming the enemy id as target            still searched, once
  F4    two_channel    enemy positions over time under ids      without unique ids there is no
                       that are not None and unique in the      closing speed. Without damage
                       perceived list, and damage_taken         events only range and closing
                                                                speed make a threat
  fw    two_channel,   an event damage_dealt, hit or kill       without own hit events
        posture_close  with source self (and the enemy id as    fire_working ends "no". Without a
                       target) when shots land, and either a    target any own hit counts for the
                       weapon_fired event with source self or   current enemy. Without shot
                       self.ammo_mag, so a shot can be seen     evidence the window counts every
                                                                step the coach offered aim, which
                                                                is weaker: under the mix it also
                                                                counts replaced steps
  F5    posture_back   enemy positions under unique ids, and    F5 never acts. It steps back only
                       self.pos (the ground stood on, R3-3)     onto a cell stood in, so without
                                                                self.pos (read as the origin, as in
                                                                v2) it backs at most into the
                                                                origin cell
  F6    posture_close  as fw, plus unique ids                   without own hit events the fighter
                                                                closes to backoff_m against every
                                                                enemy that is not closing, giving
                                                                each up for the episode when the
                                                                gap stops shrinking. Without
                                                                unique ids it never acts
  R5-1  near_by_motion nothing new. It acts only while the scale    with a declared scale, and while
                       source is own_steps. Then a threat needs  the source is still assumed_1, the
                       a closing speed (enemy positions under    rule is silent and distance makes
                       unique ids) or a damage_taken naming it,  a threat as in F4. Without unique
                       or with source None while it was in view  ids or damage events nothing but
                                                                the fire_working belief holds the
                                                                legs under an own step scale
  R5-2  no_outside_look nothing                                  (nothing is needed) F3a never
                                                                starts. A hurt with nothing in view
                                                                goes to coach v3's own rule. F3b and
                                                                F3c are untouched
  R5-3  search_needs_  nothing from the adapter. A navigation    no search trip ever starts and the
        route          hint set on the coach by the driver,      ladder goes on to exploring. A
                       from the game's own shipped navigation    route that is None, empty, not a
                       data, whose route(own position,           list of positions, or that raises,
                       sighting) answers a path when the trip    is the same as no hint. Sightings
                       would start                               are still remembered
  R7-1  search_needs_  nothing more (the same hint)               no routed trip exists, so the rule
        route                                                    is silent
  R7-3  hint_guard     nothing. The hint comes from the driver,   absent a hint the rule is silent.
                       and the rule acts on a step where its      A walkable answer of None, any
                       walkable answer for the coach's own        value other than False, or an
                       position is exactly False                  exception is no answer, so silent
  R8-1  near_by_motion_ nothing. It acts only when capabilities()     with a declared scale the rule is
        undeclared     declare no scale (F1's test for "not      silent. With near_by_motion off it
                       declared") and needs near_by_motion on.   does nothing. Without unique ids or
                       Then from the first step, also while the  damage events nothing but the
                       scale source is still assumed_1, a        fire_working belief holds the legs
                       threat needs a closing speed or a hurt,
                       as under R5-1
  R8-2  life_look_     self.fov_deg (and humanlike.aspect when   without fov_deg the rule is silent
        needs_fast_    there is one). When R2-7's test says the  and the life start look round runs
        turn           slow turn would be needed, the life       as before, with R2-7's turn
                       start look round does not start for that
                       life

REVISION R1 (spec section 6, after the first closed loop run on the fight kit).
  R1-a  F3b waits ``life_look_wait`` alive steps of the new life with no enemy perceived
        and no damage_taken event before its look round. An enemy or a hurt during the
        wait cancels the look round of that life.
  R1-b  F6 walks forward on every step while fire_working is "no" (its fast start was
        removed again by R2-12).
  R1-c  ``closing_mps`` is the enemy's own displacement only.

REVISION R2 (spec section 7, after the two reviews of stage S2.1).
  R2-1  identity by construction, see SWITCHES.
  R2-2  an enemy is tracked only when its id is not None and unique in the perceived list
        on that step. A time span of zero gives no closing speed.
  R2-3  F1 uses its own steps only (the eye height source was dropped), see the table.
  R2-4  a new life is the coach's own death followed by alive, a respawn event with
        target self, or the first alive step of the episode. Nothing else re-arms F3b.
  R2-5  a hit from outside needs a source the coach has perceived earlier in the episode
        and does not perceive now. Several such events in one step count once.
        ``look_gap`` counts only the fighter's own look rounds.
  R2-6  every look round ends at once when an enemy not perceived at its start is
        perceived, or the coach is hurt, and the ladder runs on that step (aim 1 when an
        enemy is perceived). The outside look round never starts while a perceived enemy
        is nearer than the keep away range of F5.
  R2-7  a look round ends when the yaw read from the observation has turned 360 degrees
        in its direction, or after ``look_max_x`` times the expected steps. When three
        fast turns exceed the view width (fov_deg times the declared aspect) it uses the
        slow turn.
  R2-8  a sighting is forgotten on a kill event naming that enemy, and when its trip
        starts (one trip per sighting). A trip whose enemy is killed is dropped.
        ``sight_ttl`` is 150.
  R2-9  fire_working counts only steps on which the coach offered aim with an enemy
        perceived and the weapon ok (and saw a shot, where shots are reported). Its
        window restarts on a new life, on a change of the weapon in hand, and when the
        nearest enemy changes. An own hit is credited to the enemy it names.
  R2-10 when the fight does not own the legs the whole lower ladder (health, supply,
        objective, item, search, explore) runs with aim 1 kept, and may start new trips.
  R2-11 F5 no longer narrows v3's own back off. Its back step needs v3's ``_back_ok``.
  R2-12 F6 lost its fast start. It gives an enemy up for the episode when the gap has not
        shrunk by v2's ``progress_m`` over ``progress_steps`` advance steps, and while
        death is costly it does not advance within ``threat_memory`` steps of a hurt.

REVISION R3 (spec section 8, the open faults of the night stop).
  R3-1  a hurt ends an outside look round only when its source is the id of a body
        perceived on that step, or when health is under the low health mark. Any other
        hurt lets it go on. It still ends at once on a new enemy in view, at 360 degrees
        of yaw really turned, or after ``look_cap_x`` times its expected steps. The life
        start look round keeps R2-6 (any hurt ends it) and its guard ``look_max_x``.
  R3-2  scale from own steps with a teleport filter, a stability test and a give up,
        see the table.
  R3-3  F5 acts only in the band it adds, from v2's ``backoff_m`` (8 m) up to the keep
        away range, and there steps back only onto a cell stood in during this episode
        (and that ``_back_ok`` allows). Inside 8 m v3's own back off applies unchanged.
  R3-4  ``GeneralFighterFirstCheck`` runs ``FIRST_CHECK`` from a class alone, and
        ``readings()`` returns the coach's own counters (below).
  R3-5  the posture switches are not for a game run, see the top of this docstring.

REVISION R4 (spec section 9, counters only). No decision changes: every counter lives in a
method named ``_cnt_...`` (or in ``CommonCounter`` of ``coach_v3_counting.py``), writes
only to the counters, which no decision reads, draws nothing from the coach's random
generator and calls nothing with side effects. A test replaces them all with no ops and
compares the actions, and a fixture holds the action hashes recorded before R4.
  R4-1  ``legs_held_by_reason``.  R4-2  ``search_trips.dropped_by_reason``.
  R4-3  ``readings(final_obs=None)``.  R4-5  the ``common`` block, shared with
  ``CountingCoachV3`` (R4-4) by importing its counting code.

REVISION R5 (spec section 10, the three repairs after the wider practice pass). Each is a
new switch, off by default. The six switches of s2.4, ``FIRST_CHECK`` and
``GeneralFighterFirstCheck`` decide exactly as at s2.4. ``SECOND_CHECK`` and
``GeneralFighterSecondCheck`` add the three. No readings key was added or removed.
  R5-1  ``near_by_motion``. While the scale source is ``own_steps`` an enemy is no threat
        by distance (the near range of ``threat_m`` times an own step scale reached far
        beyond 25 real metres). It is a threat only when closing, or named by a hurt, or
        in view when an unnamed hurt arrived, each within ``threat_memory``. The
        fire_working reason is unchanged. ``legs_held_by_reason.near`` then stays at zero.
        A hole kept and recorded: the closing speed goes through the same scale, so a slow
        enemy approaching a fast body can read as not closing until it hurts the coach.
  R5-2  ``no_outside_look``. F3a never starts. While an enemy is in view the aim stays on.
        ``look_rounds.outside`` and the posture word ``sweep_outside`` stay and read zero.
  R5-3  ``search_needs_route``. A search trip starts only when a navigation hint is set and
        its ``route(own position, sighting)`` answers a path at the moment the trip would
        start. The trip follows that path waypoint by waypoint, as the explorer follows a
        hinted route, and ends by the reason words of today. Without a hint, or when the
        route is None or raises, no trip starts and nothing is dropped or forgotten.

REVISION R8 (spec section 15.12, two obvious and easily fixed problems). Each is a new
switch, off by default, and every older set decides exactly as before. ``FOURTH_CHECK`` and
``GeneralFighterFourthCheck`` add both to ``THIRD_CHECK``. No readings key and no parameter
was added.
  R8-1  ``near_by_motion_undeclared``. Where the capabilities declare no scale (the same
        test F1 uses), R5-1's rule applies from the first step, also while the scale source
        is still ``assumed_1``: an enemy is a threat only by closing or by a hurt, not by
        distance. Before, "near" was judged on the assumed scale, the fight held the legs
        from the first step, the body never walked and the scale was never estimated. It
        needs ``near_by_motion`` on. A declared scale switches it off.
  R8-2  ``life_look_needs_fast_turn``. The look round at the start of a life starts only
        when R2-7's own test of the view width does not call for the slow turn. When it
        does, no life look round starts for that life and the ladder decides. Before, a
        full circle at the slow turn took about 40 steps of every life in a narrow view.
        Without ``fov_deg`` the rule is silent. v2's own choice of the slow turn (a turn
        cap, not a view width) does not suppress the look round.

REVISION R7 (spec sections 14, 14.1, 14.2 and 15.10). With no hint set nothing decides
differently: ``THIRD_CHECK`` then decides exactly as ``SECOND_CHECK``.
  R7-1  under ``search_needs_route``, while a routed search trip is active its status is
        always the routed test of R5-3 (``_intention_status`` is overridden for that one
        intention), whichever rule of the ladder asks, the tracking rule right after an
        enemy is lost included. Before, the tracking rule judged it by v2's test against
        the current waypoint, which read "reached" at a middle waypoint, so the body stood
        there until tracking ended. Arrival stays as R5-3 built it: the last waypoint
        within ``item_reach_m``.
  R7-2  ``common.own_hit_steps``, counters only (in ``coach_v3_counting.py``).
  R7-3  ``hint_guard``. On a step where the hint answers exactly False to "can a body
        stand here" for the coach's own position, the coach does not believe the hint's
        walkable answers on that step. ``_walk_ok`` then tests only the coach's own hazard
        cells, so v3's move veto, ``_back_ok`` and the frontier filter refuse nothing
        because of the hint, in every state, and F6's known ground takes no walkable True
        from it. Routes are still asked for. Deadly ground the coach learned itself is
        respected exactly as before. ``coach_v3.py`` is pinned, so this is an override.
  R7-4  ``hint_use``, counters only (see READINGS).

READINGS (R3-4, R4).  ``readings(final_obs=None)`` returns a JSON serialisable dict of the
coach's own counters for the episode so far, with exactly the keys of ``READINGS_KEYS`` (a
closed list), reset by ``reset``, and an empty dict with every switch off (nothing is
counted then). Counts only: no position, no enemy id, no event detail, no text from the
game. Every key below the top level is one of the coach's own fixed words. With
``final_obs``, the last observation of the episode, a death it shows that the coach has
not seen while it last saw itself alive is added once (to ``own_deaths_by_posture`` under
the posture of the last decision, and to ``common.own_deaths``). The call changes nothing,
so calling it twice never counts twice.
  alive_steps_by_posture   alive steps by the posture chosen on that step
  aim_offered_steps        steps on which the coach's own action offered aim with an enemy
                           perceived and the weapon ok (the fire_working reading of R2-9)
  travel_aiming_steps      steps of the posture travel_aiming
  look_rounds              per kind (outside, life): started, completed (360 degrees
                           turned), ended_by_enemy (a new enemy in view), cancelled (any
                           other end: a hurt, the step guard, a new life). A life look
                           round whose quiet wait was cancelled (R1-a) never started.
                           With ``no_outside_look`` (R5-2) the outside counts read zero
  search_trips             started, reached, dropped (any other end, a death included), and
                           dropped_by_reason, every end by the coach's own reason word
                           (SEARCH_END_REASONS, reached included, "new_life" for a trip a
                           death or new life cleared, "other" for any word not on the list),
                           so its values sum to reached plus dropped
  own_hurts_by_posture     damage_taken events while alive, by the posture in force when
                           they arrived (the one chosen on the step before)
  own_deaths_by_posture    own deaths seen (alive going false, or a death event with target
                           self), by the posture in force when they arrived
  new_cells_by_posture     explorer map cells entered for the first time, by the posture in
                           force when they were entered. A scale fix clears the map, so
                           cells after it count again
  scale                    {"source", "units_per_m", "unknown"}
  death_cost               the belief at the time of the call
  legs_held_by_reason      alive steps with an enemy perceived on which the engage rung kept
                           the legs (rule R3_ENGAGE, posture not travel_aiming), by the FIRST
                           of LEGS_REASONS that held at the decision: near (inside threat_m),
                           closing (closing_mps above closing_mps_min), hurt_named (a
                           damage_taken naming the nearest enemy within threat_memory),
                           hurt_unnamed (a damage_taken with source None while it was
                           perceived, within threat_memory), fire_working (the belief is
                           "yes"), two_channel_off (the switch is off, v3's rule held), other.
                           With ``near_by_motion`` (R5-1) near is skipped while the scale
                           source is own_steps, so it reads zero on those steps
  common                   the block of coach_v3_counting.CommonCounter, the same code as
                           CountingCoachV3: alive_steps, dead_steps, enemy_perceived_steps,
                           aim_offered_steps, move_commanded_steps, still_steps, own_hurts,
                           own_deaths, new_cells, steps_by_rule, own_hit_steps (alive
                           steps with at least one damage_dealt, hit or kill event whose
                           source is "self", counted once per step, revision R7-2; see
                           that file)
  hint_use                 R7-4, what the navigation hint did, keys HINT_USE_KEYS in order:
                           present (bool, a hint object is set on the coach at the time of
                           the call), routes_asked (calls of the hint's route, by the
                           explorer's frontier choice and by the search trip start),
                           routes_given (of those, the answers the coach used: for the
                           explorer a non empty answer, which v3 takes as its path, for the
                           search a non empty list of positions), moves_refused (steps on
                           which v3's move veto dropped the coach's move and the cell
                           checked ahead is not one of its own hazard cells, so the hint's
                           walkable answer caused it. A back step ``_back_ok`` refused is not
                           a move dropped and is not counted), own_ground_denied_steps
                           (alive steps on which the hint answered exactly False for the
                           coach's own position). No position, no id, no answer of the hint

POSTURES (F4 to F6) refine the engage rung, so their rule id stays R3_ENGAGE and the
posture names the refinement: "step_back" (F5), "close_in" and "hold" (F6),
"travel_aiming" (F4, the lower rung that moved the legs is named in ``why``). The trigger
channel is unchanged: aim is 1 on every one of them, the shared aim part owns turning and
the trigger, and the coach never sets fire or a continuous look. A use press near an item
still goes out alone on its step (v3's W6), so it carries no aim.

GAME MODEL (beliefs, estimated from this episode only).  ``death_cost`` is "costly" at the
start and "cheap" for good once the coach sees itself alive again after being not alive,
or a respawn event with target self. ``units_per_m`` is the scale ``m()`` uses, with its
source ("declared", "own_steps", "assumed_1"), and ``scale_unknown`` is true once R3-2 gave
up. ``hit_from_outside`` counts the steps with
an outside hit inside ``outside_window``. Per enemy ``closing_mps`` is the enemy's own
displacement between consecutive perceived steps, projected onto the line from the enemy
to the coach at the earlier step, over its last ``closing_samples`` perceived steps.
``fire_working`` is "yes" when the window of the last ``nofx_steps`` counted steps holds an
own hit on the current enemy, "no" when it is full without one, else "unknown". The window
also restarts when an F6 advance reaches its near range (``backoff_m``). ``threat`` holds
for the nearest perceived enemy when it is nearer than ``threat_m``, closes faster than
``closing_mps_min``, was named as the source of a damage_taken within ``threat_memory``
steps, or was perceived when a damage_taken with source None arrived in that time.

READINGS OF THE SPEC where it was open, each the conservative choice.
  * F1 acts whenever v2 would fall back to 1 unit per m (no positive number declared).
    Lethal and suspected cells survive the map clear, moved to the new cells.
  * F3b (R1-a) counts the wait on every alive step of the life, whatever rule ran on it.
    Any damage_taken event counts as a hurt, environment and own damage included, for the
    wait (R1-a), for the end of a look round (R2-6) and for F6's pause (R2-12).
  * R2-6 "a new enemy" is a perceived id that was not perceived when the look round began.
    The keep away range is F5's, with the one life factor. R3-1 replaced the hurt end of
    the outside look round. The low health mark is v2's, as moved by F2.
  * R3-2 "the running upper quartile" is taken once the sample holds 4 steps, the fewest
    from which a quartile is a quartile at all (``teleport_min_n``). Before that no step
    is a teleport, so a run that starts from rest is not thrown away. A step thrown away
    as a teleport does not raise the largest step either. Known limit: after a start of
    jitter (4 or more tiny samples) real walking looks like teleports, so the scale stays
    at 1 and gives up after 200 alive steps (the safe side). A start of 40 or more even
    jitter steps still passes the stability test and fixes a small scale.
  * R3-3 "the cell behind" is the cell of the point ``safe_look_m`` along the away
    bearing, the point ``_back_ok`` checks.
  * R2-9 "really offered": the coach's own action carried aim 1 with an enemy perceived
    and the weapon ok. Once the episode has shown a shot (an own weapon_fired event or a
    fall of ammo_mag with the same weapon in hand) a step counts only with such evidence.
  * R2-12 uses the death_cost belief whether or not ``one_life`` is on.
  * ``nofx_steps`` has no value in the spec. It is v2's ``weapon_eval_steps`` (15).
  * R5-1 "while the scale source is own_steps" is read on every step from the belief, so
    before the estimate is fixed (``assumed_1``) and with a declared scale distance still
    makes a threat.
  * R8-1 "the capabilities declare no scale" is F1's own test in ``configure`` (no positive
    ``units_per_m``), kept as ``f_scale_declared``. It does not need the ``scale`` switch.
  * R8-2 "the existing test of R2-7" is its view width part, ``_f_view_needs_slow``, the one
    ``_f_start_sweep`` uses. The life look round of that life is consumed when it is
    suppressed, so it is not tried again later in the same life.
  * R5-3 "the way the explorer follows a hinted route": a waypoint is passed when the body
    stands in its cell or within 0.35 of a cell of it (v3's explorer), and the go to aims
    at the current waypoint. The trip is "reached" only at the last waypoint, within v2's
    ``item_reach_m`` as a search trip is today. It is dropped by today's words: "timeout"
    after v2's ``nav_timeout_steps`` plus 20 steps per hop after the first (the explorer's
    allowance for a hinted route), "no_progress" when the current waypoint is not closed
    by v2's ``progress_m`` over ``progress_steps`` (today's search values), and
    "target_killed", the preemptions and "new_life" as before. Only the nearest recent
    sighting is asked for a route, as only it is searched today. The route is taken as the
    hint gives it, as the explorer takes it.

TRACE.  With any switch on ``last_trace["fighter"]`` holds the switches that are on, the
game model, the posture chosen this step and one plain sentence ``why``. With all off the
key is absent, so the trace equals v3's.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, deque
from pathlib import Path
from statistics import median, quantiles
from typing import Any, Mapping

from ..contract import (MOVE_BACK, MOVE_LEFT, MOVE_NONE, MOVE_RIGHT, STEP_S, TURN_FAST_DEG, TURN_LEFT_FAST,
                        TURN_LEFT_SLOW, TURN_NONE, TURN_RIGHT_FAST, TURN_RIGHT_SLOW, TURN_SLOW_DEG,
                        Action, wrap_deg)
from . import coach_v2 as V2
from . import coach_v3 as V3
from .coach_v2 import _num, _xyz, bearing, visible_enemies
from . import coach_v3_counting as VC
from .coach_v3 import _MOVE_OFFSET, GenericCoachV3, NavHint, is_env_label
from .coach_v3_counting import OTHER, CommonCounter, cell_probe, entered_new

COACH_VERSION = "general-fighter-s2.8"

#: Switch name -> default (all off). ``ALL_ON`` has every switch on.
SWITCHES: dict[str, bool] = {
    "scale": False,           # F1: estimate the scale when the adapter declares none
    "one_life": False,        # F2: take fewer risks while a death may end the episode
    "awareness": False,       # F3: hits from outside the view, life start look, search
    "two_channel": False,     # F4: the trigger aims, the legs fight only against a threat
    "posture_back": False,    # F5: step back from a closing enemy inside the keep away range
    "posture_close": False,   # F6: close in on a target the weapon is not hurting
    "near_by_motion": False,  # R5-1: under an own step scale distance makes no threat
    "no_outside_look": False,  # R5-2: F3a, the look round when hit from outside, never starts
    "search_needs_route": False,  # R5-3: a search trip needs a route from the navigation hint
    "hint_guard": False,      # R7-3: a hint that denies the ground underfoot is not believed on that step
    "near_by_motion_undeclared": False,  # R8-1: with no declared scale R5-1 holds from the first step
    "life_look_needs_fast_turn": False,  # R8-2: no life start look round where R2-7 would need the slow turn
}
ALL_ON: dict[str, bool] = {k: True for k in SWITCHES}
#: R5 (spec 10.1): exactly the six switches of s2.4, every one on. The s2.4 fixture's "all_on".
ALL_ON_S24: dict[str, bool] = {k: True for k in ("scale", "one_life", "awareness", "two_channel",
                                                  "posture_back", "posture_close")}
#: R2-13: the set for the first closed loop check. The two posture switches stay off.
FIRST_CHECK: dict[str, bool] = {k: k in ("scale", "one_life", "awareness", "two_channel") for k in SWITCHES}
#: R5 (spec 10.1): the set for the recheck, FIRST_CHECK plus the three repairs.
SECOND_CHECK: dict[str, bool] = {**FIRST_CHECK, "near_by_motion": True, "no_outside_look": True,
                                 "search_needs_route": True}
#: R7 (spec 15.10): the set for the practice round with route hints, SECOND_CHECK plus the guard.
THIRD_CHECK: dict[str, bool] = {**SECOND_CHECK, "hint_guard": True}
#: R8 (spec 15.12): the body of the standard round, THIRD_CHECK plus the two R8 switches.
FOURTH_CHECK: dict[str, bool] = {**THIRD_CHECK, "near_by_motion_undeclared": True,
                                 "life_look_needs_fast_turn": True}

#: The fighter's rule ids, added to v3's ``RULES``.
RULES_F: tuple[str, ...] = (
    "F3A_OUTSIDE_SWEEP",      # two hits from a body seen before and not in view now: one look round, aim 0
    "F3B_LIFE_SWEEP",         # a new life, after a quiet wait (R1-a): one look round
    "F3C_SEARCH",             # no enemy in view, would explore: walk to a recent sighting first
)

#: Every fighter parameter, one value for every game. Metres or control steps.
PARAMS_F: dict[str, Any] = {
    "run_mps": 5.0,               # F1: assumed run speed, metres per second
    "scale_steps": 40,            # F1 (R2-3): step lengths sampled before the scale is set. Untested default
    "scale_min_frac": 0.25,       # F1 (R2-3): a step counts when at least this share of the largest so far
    "teleport_x": 3.0,            # F1 (R3-2): a step longer than this times the running upper quartile is a teleport. Untested default
    "teleport_min_n": 4,          # F1 (R3-2): samples before the teleport test applies (a reading of the spec). Untested default
    "scale_recent": 10,           # F1 (R3-2): the last samples whose median must agree with the upper quartile. Untested default
    "scale_agree": 0.30,          # F1 (R3-2): ... within this share of the upper quartile. Untested default
    "scale_give_up": 200,         # F1 (R3-2): alive steps after which an unset scale stays at 1. Untested default
    "low_health_costly": 0.5,     # F2: low health share while death is costly (v2: 0.30)
    "costly_keepaway_x": 1.5,     # F2: F5 keep away range factor while death is costly
    "outside_hits": 2,            # F3a: steps with a hit from outside the view ...
    "outside_window": 15,         # F3a: ... within this many steps ...
    "look_gap": 60,               # F3a: ... with no fighter look round in this many steps: look round
    "look_turns_in_view": 3,      # F3ab (R2-7): fast turns that must fit in the view width, else slow
    "look_max_x": 2,              # F3b (R2-7): a life look round stops after this times its expected steps
    "look_cap_x": 1.5,            # F3a (R3-1): an outside look round stops after this times its expected steps. Untested default
    "life_look_wait": 3,          # F3b (R1-a): quiet alive steps of a new life before its look round
    "sight_mem": 6,               # F3c: sighting positions remembered, one per enemy id
    "sight_ttl": 150,             # F3c (R2-8): a sighting older than this is not searched. Untested default
    "threat_m": 25.0,             # F4: an enemy nearer than this is a threat
    "closing_mps_min": 1.0,       # F4, F5, F6: closing faster than this is closing
    "closing_samples": 3,         # F4: consecutive perceived steps a closing speed is taken over
    "threat_memory": 30,          # F4, F6: a hit is held against an enemy (F6: a pause) this many steps
    "nofx_steps": 15,             # F4, F6: the fire_working window (v2's weapon_eval_steps)
    "keepaway_m": 12.0,           # F5, F3a: step back from a closing enemy nearer than this
}

#: R4: the keys of ``readings()``, a closed list. A new key needs a code change and a fresh clearance.
READINGS_KEYS: tuple[str, ...] = (
    "alive_steps_by_posture", "aim_offered_steps", "travel_aiming_steps", "look_rounds", "search_trips",
    "own_hurts_by_posture", "own_deaths_by_posture", "new_cells_by_posture", "scale", "death_cost",
    "legs_held_by_reason", "common", "hint_use")
#: R4-1: the reasons the fight held the legs, in the fixed order they are tried.
LEGS_REASONS: tuple[str, ...] = ("near", "closing", "hurt_named", "hurt_unnamed", "fire_working",
                                 "two_channel_off", "other")
#: R4-2: the coach's own reason words for the end of a search trip. Any other word reads "other".
#: "new_life" is a trip cleared without a drop (a death, a respawn, a new round or level).
SEARCH_END_REASONS: tuple[str, ...] = (
    "reached", "timeout", "no_progress", "blocked", "hazard", "item_gone", "none", "target_killed",
    "retreat_over", "preempted_by_enemy", "preempted_by_hazard", "preempted_by_health",
    "preempted_by_objective", "preempted_by_item", "preempted_by_supply", "preempted_by_search", "new_life")
#: R7-4: the keys of ``readings()["hint_use"]``, in order. Counts only, and one bool.
HINT_USE_KEYS: tuple[str, ...] = ("present", "routes_asked", "routes_given", "moves_refused",
                                  "own_ground_denied_steps")


def coach_fingerprint() -> str:
    """sha256 of this file, ``coach_v3.py``, ``coach_v2.py`` (the fighter runs both) and
    ``coach_v3_counting.py`` (its counters, R4)."""
    h = hashlib.sha256(Path(__file__).read_bytes())
    h.update(Path(V3.__file__).read_bytes())
    h.update(Path(V2.__file__).read_bytes())
    h.update(Path(VC.__file__).read_bytes())
    return h.hexdigest()


def _uq(xs: list[float]) -> float:
    """The upper quartile (inclusive method). One sample is its own quartile."""
    return xs[0] if len(xs) == 1 else quantiles(xs, n=4, method="inclusive")[2]


def _look_counts() -> dict[str, int]:
    return {"started": 0, "completed": 0, "ended_by_enemy": 0, "cancelled": 0}


def _key(aid: Any) -> str | None:
    """The string key of an actor id, None for a missing id."""
    return None if aid is None else str(aid)


class _RouteCount:
    """R7-4: the navigation hint as v3's explorer sees it while it picks a frontier. Every
    call goes to the hint unchanged, with its answer or its exception. After each ``route``
    call the coach's counter is told whether an answer came back that v3 takes (a non empty
    one). Counters only: nothing here is read by a decision."""

    def __init__(self, hint: Any, note: Any) -> None:
        self._hint, self._note = hint, note

    def walkable(self, pos: Any) -> Any:
        return self._hint.walkable(pos)

    def route(self, src: Any, dst: Any) -> Any:
        try:
            r = self._hint.route(src, dst)
        except Exception:
            self._note(False)
            raise
        self._note(bool(r))
        return r


class GeneralFighter(GenericCoachV3):
    """Generic coach v3 with switchable fight rules. Same interface as v3."""

    name = "coach"

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0,
                 keep_trace: bool = False, nav_hint: NavHint | None = None,
                 switches: Mapping[str, bool] | None = None) -> None:
        sw = dict(SWITCHES)
        for k, v in (switches or {}).items():
            if k not in SWITCHES:
                raise ValueError(f"unknown fighter switch {k!r}")
            sw[k] = bool(v)
        self.sw = sw
        self.f_on = any(sw.values())
        self.pf = dict(PARAMS_F)
        self.f_scale_mode: str | None = None
        super().__init__(caps, seed=seed, keep_trace=keep_trace, nav_hint=nav_hint)

    def switches_on(self) -> list[str]:
        return [k for k, v in self.sw.items() if v]

    # ------------------------------------------------------------------ setup
    def configure(self, caps: Mapping[str, Any] | None) -> "GeneralFighter":
        super().configure(caps)
        caps = caps or {}
        upm = _num(caps.get("units_per_m"))
        hl = caps.get("humanlike") if isinstance(caps.get("humanlike"), Mapping) else {}
        td = hl.get("turn_deg") if isinstance(hl.get("turn_deg"), Mapping) else {}
        self.f_turn_fast = _num(td.get("fast")) or TURN_FAST_DEG
        self.f_turn_slow = _num(td.get("slow")) or TURN_SLOW_DEG
        asp = _num(hl.get("aspect"))
        self.f_aspect = asp if asp is not None and asp > 0 else None
        self.f_scale_mode = None
        self.f_scale_declared = upm is not None and upm > 0   # F1's test, also read by R8-1
        if self.f_scale_declared:
            self.f_scale_source = "declared"
        else:                                             # F1 (R2-3): own steps only
            self.f_scale_source = "assumed_1"
            if self.sw["scale"]:
                self.f_scale_mode = "own_steps"
        return self

    def reset(self, seed: int | None = None) -> None:
        super().reset(seed)
        if self.f_scale_mode == "own_steps":              # F1: once per episode
            self.upm = 1.0
            self.f_scale_source = "assumed_1"
        self.f_steps: list[float] = []
        self.f_step_max = 0.0
        self.f_scale_prev: tuple[float, float, float] | None = None
        self.f_map_clears = 0
        self.f_scale_alive = 0                            # R3-2: alive steps seen while the scale is unset
        self.f_scale_unknown = False                      # R3-2: the estimate gave up
        self.f_death_cost = "costly"
        self.f_prev_alive: bool | None = None
        self.f_was_alive: bool | None = None              # R3-4: the alive flag of the step before
        self.f_hurt_found = False                         # R3-1: a hurt named a body perceived this step
        self.f_search_obj: dict[str, Any] | None = None   # R3-4: the search intention being counted
        self.f_rd: dict[str, Any] = {                     # R3-4: the coach's own counters
            "alive_steps_by_posture": {}, "aim_offered_steps": 0, "travel_aiming_steps": 0,
            "look_rounds": {"outside": _look_counts(), "life": _look_counts()},
            "search_trips": {"started": 0, "reached": 0, "dropped": 0, "dropped_by_reason": {}},
            "own_hurts_by_posture": {}, "own_deaths_by_posture": {}, "new_cells_by_posture": {},
            "legs_held_by_reason": {},
            "hint_use": {k: 0 for k in HINT_USE_KEYS if k != "present"}}             # R7-4
        self.f_own_denied = False                         # R7-3: the hint said not walkable underfoot this step
        self.f_common = CommonCounter(V3.RULES + RULES_F)  # R4-5: counters only
        self.f_cnt_probe: tuple[Any, Any] | None = None   # R4-5: read by the counters only
        self.f_first = True                               # R2-4: the first alive step is a new life
        self.f_dead = False                               # R2-4: an own death seen, not yet alive again
        self.f_life_sweep = True                          # F3b: a look round is due this life
        self.f_life_quiet = 0                             # F3b (R1-a): quiet alive steps of this life
        self.f_out_hits: deque[int] = deque()             # F3a: steps with a hit from outside
        self.f_look_t: int | None = None                  # F3a: step the last fighter look round started
        self.f_sw: dict[str, Any] | None = None           # a running fighter look round
        self.f_fov: float | None = None                   # R2-7: self.fov_deg of this step
        self.f_ever: set[str] = set()                     # R2-5: ids perceived in this episode
        self.f_ids_now: set[str] = set()                  # str ids perceived this step
        self.f_hurt_now = False
        self.f_hurt_t = -10 ** 9                          # last step with a damage_taken event
        self.f_kill_now: set[str] = set()                 # R2-8: ids a kill event named this step
        self.f_sight: dict[str, dict[str, Any]] = {}      # F3c: enemy id -> {"pos", "t"}
        self.f_posture = "v3"
        self.f_why = ""
        self.f_travel = False
        self.f_track: dict[str, deque[tuple[int, Any, Any]]] = {}
        self.f_closing: dict[str, float | None] = {}
        self.f_fw: deque[bool] = deque(maxlen=self.pf["nofx_steps"])
        self.f_fw_id: str | None = None                   # the enemy the window is about
        self.f_near: str | None = None                    # key of the nearest perceived enemy
        self.f_offered = False                            # R2-9: the last action offered aim
        self.f_offered_id: str | None = None
        self.f_shots_seen = False                         # R2-9: the episode has shown a shot
        self.f_prev_mag: int | None = None
        self.f_prev_weapon: Any = None
        self.f_fire = "unknown"
        self.f_named: dict[str, int] = {}                 # enemy id -> step it was named by damage_taken
        self.f_anon: dict[str, int] = {}                  # enemy id -> step of a source None hit while perceived
        self.f_threat = False
        self.f6: dict[str, Any] | None = None             # an F6 advance: {"id"}
        self.f6_prog: dict[str, dict[str, float]] = {}    # R2-12: per enemy advance progress
        self.f6_gave_up: set[str] = set()                 # R2-12: enemies given up for the episode

    # ------------------------------------------------------------------ perceive (mutates)
    def perceive(self, obs: Mapping[str, Any] | None) -> dict[str, Any]:
        if not self.f_on:
            return super().perceive(obs)                  # R2-1: no model code runs
        obs = obs or {}
        s = obs.get("self") if isinstance(obs.get("self"), Mapping) else {}
        alive = s.get("alive") is not False
        pos = _xyz(s.get("pos"))
        evs = [e for e in (obs.get("events") or []) if isinstance(e, dict)] \
            if isinstance(obs.get("events"), (list, tuple)) else []
        # death_cost, from the alive flag and the respawn event only
        if (self.f_prev_alive is False and alive) or any(
                e.get("type") == "respawn" and e.get("target") == "self" for e in evs):
            self.f_death_cost = "cheap"
        self.f_was_alive, self.f_prev_alive = self.f_prev_alive, alive
        if (self.sw["scale"] and self.f_scale_mode == "own_steps" and self.f_scale_source == "assumed_1"
                and not self.f_scale_unknown):
            self._f_scale_sample(pos, alive)
        if self.sw["one_life"]:
            self.params["low_health_frac"] = (self.pf["low_health_costly"] if self.f_death_cost == "costly"
                                              else V2.PARAMS["low_health_frac"])
        probe = cell_probe(self, obs)                     # R3-4, R4-5: read only
        b = super().perceive(obs)
        self.f_own_denied = self._f_own_ground_denied(b)  # R7-3, R7-4
        self._cnt_cell(probe)
        self._f_model(obs, s, evs, alive)
        return b

    # ------------------------------------------------------------------ counters only (R3-4, R4)
    # Every method named _cnt_ writes only to the counters (f_rd, f_common, f_search_obj,
    # f_cnt_probe), which no decision reads. A test replaces them all with no ops.
    def _cnt_by_posture(self, key: str, posture: str, n: int = 1) -> None:
        """R3-4: add ``n`` to a by posture (or by reason) counter."""
        d = self.f_rd[key]
        d[posture] = d.get(posture, 0) + n

    def _cnt_cell(self, probe: tuple[Any, Any]) -> None:
        """R3-4: a new cell by the posture in force on entry. R4-5: keep the probe."""
        self.f_cnt_probe = probe
        if entered_new(self, probe):
            self._cnt_by_posture("new_cells_by_posture", self.f_posture)

    def _cnt_look(self, kind: str, outcome: str) -> None:
        self.f_rd["look_rounds"][kind][outcome] += 1

    def _cnt_search_start(self) -> None:
        self.f_search_obj = self.intention                # this trip is counted
        self.f_rd["search_trips"]["started"] += 1

    def _cnt_search_end(self, reason: str) -> None:
        st = self.f_rd["search_trips"]
        st["reached" if reason == "reached" else "dropped"] += 1
        word = reason if reason in SEARCH_END_REASONS else OTHER          # R4-2
        st["dropped_by_reason"][word] = st["dropped_by_reason"].get(word, 0) + 1
        self.f_search_obj = None

    def _cnt_drop(self, reason: str) -> None:
        if getattr(self, "f_search_obj", None) is not None and self.intention is self.f_search_obj:
            self._cnt_search_end(reason)

    def _cnt_legs_reason(self) -> str:
        """R4-1: the first reason the fight held the legs, in the order of LEGS_REASONS. A
        pure query, called after the decision (so the step it decided on is ``t - 1``)."""
        pf, t, k = self.pf, self.t - 1, self.f_near
        c = self.f_closing.get(k) if k is not None else None
        if self._f_near_counts() and self.b["enemy"]["dist_m"] < pf["threat_m"]:   # R5-1
            return "near"
        if c is not None and c > pf["closing_mps_min"]:
            return "closing"
        if k is not None and t - self.f_named.get(k, -10 ** 9) <= pf["threat_memory"]:
            return "hurt_named"
        if k is not None and t - self.f_anon.get(k, -10 ** 9) <= pf["threat_memory"]:
            return "hurt_unnamed"
        if self.f_fire == "yes":
            return "fire_working"
        if not self.sw["two_channel"]:
            return "two_channel_off"
        return "other"

    def _cnt_route(self, given: bool) -> None:
        """R7-4: the hint was asked for a route, and whether the coach got one it uses."""
        hu = self.f_rd["hint_use"]
        hu["routes_asked"] += 1
        hu["routes_given"] += int(bool(given))

    def _cnt_refused(self, kw: Mapping[str, int]) -> None:
        """R7-4: v3's move veto dropped the move ``kw`` carried. Counted only when the hint's
        walkable answer caused it, that is when the cell checked ahead is not one of the
        coach's own hazard cells (the point is the one ``_safe`` checks)."""
        me = tuple(self.b["pos"])
        r = math.radians(self.b["yaw"] + _MOVE_OFFSET[kw.get("move", MOVE_NONE)])
        d = self.m(self.params["safe_look_m"])
        q = (me[0] + d * math.cos(r), me[1] + d * math.sin(r), me[2])
        if self.cell(q) not in self.hazard:                # type: ignore[arg-type]
            self.f_rd["hint_use"]["moves_refused"] += 1

    def _cnt_act(self, obs: Mapping[str, Any] | None, a: Action) -> None:
        """R3-4 and R4: the counters of one step, after the decision."""
        b, rd = self.b, self.f_rd
        if self.f_search_obj is not None and self.intention is not self.f_search_obj:
            self._cnt_search_end("new_life")              # cleared without a drop (a death, a new life)
        if b.get("alive"):
            rd["hint_use"]["own_ground_denied_steps"] += int(self.f_own_denied)   # R7-4
            self._cnt_by_posture("alive_steps_by_posture", self.f_posture)
            rd["aim_offered_steps"] += int(self.f_offered)
            rd["travel_aiming_steps"] += int(self.f_posture == "travel_aiming")
            if (b.get("enemy") is not None and self.last_trace.get("rule") == "R3_ENGAGE"
                    and self.f_posture != "travel_aiming"):
                self._cnt_by_posture("legs_held_by_reason", self._cnt_legs_reason())   # R4-1
        self.f_common.step(self, obs, a, self.f_cnt_probe)                         # R4-5

    def _f_scale_sample(self, pos: tuple[float, float, float] | None, alive: bool) -> None:
        """F1 (R2-3, R3-2): one own step length per alive step that moved at least
        ``scale_min_frac`` of the largest step so far and is no teleport. The scale is set
        once, from the upper quartile of all samples, when there are ``scale_steps`` of
        them and the median of the last ``scale_recent`` agrees with that quartile. After
        ``scale_give_up`` alive steps without that the scale stays at 1, unknown."""
        pf = self.pf
        prev, self.f_scale_prev = self.f_scale_prev, (pos if alive else None)
        if not alive:
            return
        self.f_scale_alive += 1
        d = 0.0 if (prev is None or pos is None) else math.hypot(pos[0] - prev[0], pos[1] - prev[1])
        xs = self.f_steps
        if d > 0.0 and not (len(xs) >= pf["teleport_min_n"] and d > pf["teleport_x"] * _uq(xs)):
            self.f_step_max = max(self.f_step_max, d)    # R3-2: a teleport raises nothing
            if d >= pf["scale_min_frac"] * self.f_step_max:
                xs.append(d)
                if len(xs) >= pf["scale_steps"]:
                    q = _uq(xs)
                    if abs(median(xs[-pf["scale_recent"]:]) - q) <= pf["scale_agree"] * q:
                        old = self.upm
                        self.upm = q / (pf["run_mps"] * STEP_S)
                        self.f_scale_source = "own_steps"
                        self._f_clear_map(old)
                        return
        if self.f_scale_alive >= pf["scale_give_up"]:
            self.f_scale_unknown = True                   # R3-2: stays at 1, source assumed_1

    def _f_clear_map(self, old_upm: float) -> None:
        """F1: the cell size changed, so the explorer map memory is cleared. Lethal and
        suspected cells are carried over to the new cells (a recorded spec deviation)."""
        oc = self.params["cell_m"] * old_upm

        def remap(c: tuple[int, int]) -> tuple[int, int]:
            return self.cell(((c[0] + 0.5) * oc, (c[1] + 0.5) * oc, 0.0))

        hz: dict[tuple[int, int], int | None] = {}
        for c, until in self.hazard.items():
            n = remap(c)
            hz[n] = None if (until is None or (n in hz and hz[n] is None)) else max(until, hz.get(n) or 0)
        self.hazard = hz
        sus: dict[tuple[int, int], int] = {}
        for c, k in self.suspect.items():
            n = remap(c)
            sus[n] = sus.get(n, 0) + k
        self.suspect = sus
        for r in self.trail:
            r["cell"] = self.cell(r["pos"])
        for store in (self.visits, self.blocked, self.sightings, self.links, self.edge_fail,
                      self.unreach, self.anchor):
            store.clear()
        self.prev_cell = None
        if self.intention is not None and self.intention.get("kind") == "explore":
            self.intention = None
        self.f_map_clears += 1

    def _f_model(self, obs: Mapping[str, Any], s: Mapping[str, Any], evs: list[dict[str, Any]],
                 alive: bool) -> None:
        """The fighter's beliefs, from this step's observation and events."""
        p, t, b = self.pf, self.t, self.b
        fov = _num(s.get("fov_deg"))
        self.f_fov = fov if fov is not None and 0.0 < fov < 180.0 else None
        en = visible_enemies(obs) if alive else []
        keys = [_key(a.get("id")) for a in en]
        self.f_ids_now = {str(a.get("id")) for a in en}
        known = {k for k in keys if k is not None}
        n_of = Counter(keys)
        track = {k for k in known if n_of[k] == 1}        # R2-2: tracked only when unique
        # R2-4: a new life
        respawn_self = any(e.get("type") == "respawn" and e.get("target") == "self" for e in evs)
        new_life = alive and (self.f_first or self.f_dead or respawn_self)
        if new_life:
            self.f_first = self.f_dead = False
            self.f_life_sweep, self.f_life_quiet = True, 0
            if self.f_sw is not None:
                self._f_end_sweep("cancelled")
        death_ev = any(e.get("type") == "death" and e.get("target") == "self" for e in evs)
        if not alive or death_ev:
            if not self.f_dead and (death_ev or self.f_was_alive is True):
                self._cnt_by_posture("own_deaths_by_posture", self.f_posture)   # R3-4: an own death seen
            self.f_dead = True
        # events
        landed_on: list[Any] = []                         # targets of own hit events this step
        fired = outside = hurt = found = False
        kills: set[str] = set()
        n_hurt = 0
        for e in evs:
            et, src = e.get("type"), e.get("source")
            if et in ("damage_dealt", "hit", "kill") and src == "self":
                landed_on.append(e.get("target"))
            if et == "kill" and e.get("target") is not None:
                kills.add(str(e.get("target")))           # R2-8: forget that enemy's sighting
            if et == "weapon_fired" and src == "self":
                fired = True
            if et == "damage_taken" and alive:
                hurt = True
                n_hurt += 1
                if src is not None and not isinstance(src, (dict, list)) and str(src) in known:
                    found = True                          # R3-1: the attacker is in view this step
            if et != "damage_taken" or not alive or src == "self" or is_env_label(src, e.get("detail")):
                continue
            if src is None:
                for k in known:
                    self.f_anon[k] = t                    # F4: a hit with no source while k was perceived
                continue
            self.f_named[str(src)] = t                    # F4: a hit that names its source
            if str(src) in self.f_ever and str(src) not in self.f_ids_now:
                outside = True                            # R2-5: a body seen before, not in view now
        self.f_hurt_now, self.f_hurt_found = hurt, found
        if n_hurt:
            self._cnt_by_posture("own_hurts_by_posture", self.f_posture, n_hurt)   # R3-4
        if hurt:
            self.f_hurt_t = t
        if outside:
            self.f_out_hits.append(t)                     # R2-5: once per step
        while self.f_out_hits and t - self.f_out_hits[0] >= p["outside_window"]:
            self.f_out_hits.popleft()
        for store in (self.f_named, self.f_anon):         # old entries can no longer matter
            for k in [k for k, v in store.items() if t - v > p["threat_memory"]]:
                del store[k]
        self.f_ever |= known
        # F3b (R1-a): the quiet wait before the life start look round
        if alive and self.f_life_sweep:
            if en or hurt:
                self.f_life_sweep = False                 # an enemy or a hurt cancels this life's look round
            else:
                self.f_life_quiet += 1
        # F3c: last sighting per enemy id, forgotten on a kill (R2-8)
        for a in en:
            k = _key(a.get("id"))
            if k is not None:
                self.f_sight[k] = {"pos": _xyz(a["pos"]), "t": t}
        for k in kills:
            self.f_sight.pop(k, None)
        self.f_kill_now = kills
        while len(self.f_sight) > p["sight_mem"]:
            del self.f_sight[min(self.f_sight, key=lambda k: (self.f_sight[k]["t"], k))]
        # F4 (R1-c, R2-2): closing speed per tracked enemy, from its own displacement only
        me = tuple(b["pos"])
        for k in [k for k in self.f_track if k not in track]:
            del self.f_track[k]
        for a in en:
            k = _key(a.get("id"))
            if k in track:
                self.f_track.setdefault(k, deque(maxlen=p["closing_samples"])).append(
                    (t, _xyz(a["pos"]), me))
        self.f_closing = {k: self._f_rate(dq) for k, dq in self.f_track.items()}
        # fire_working (R2-9)
        nearest = b["enemy"] if alive else None
        nid = None if nearest is None else (_key(nearest.get("id")) or "?")
        if nid is not None and nid not in track:
            nid = "?"                                     # an enemy that cannot be told apart
        self.f_near = nid
        weapon, mag = b.get("weapon"), b.get("mag")
        wchange = self.f_prev_weapon is not None and weapon != self.f_prev_weapon
        shot = fired or (not wchange and mag is not None and self.f_prev_mag is not None and mag < self.f_prev_mag)
        if shot:
            self.f_shots_seen = True
        if new_life or wchange or (nid is not None and nid != self.f_fw_id):
            self.f_fw.clear()
            if nid is not None:
                self.f_fw_id = nid
        elif self.f_offered and self.f_offered_id == self.f_fw_id and (shot or not self.f_shots_seen):
            self.f_fw.append(any(tg is None or str(tg) == self.f_fw_id for tg in landed_on))
        self.f_prev_mag = mag
        self.f_prev_weapon = weapon if weapon is not None else self.f_prev_weapon
        self._f_fire_update()
        self.f_threat = nearest is not None and self._f_is_threat(nearest)

    def _f_rate(self, dq: deque[tuple[int, Any, Any]]) -> float | None:
        """R1-c: closing speed in metres per second from the enemy's own displacement
        between consecutive perceived steps, projected onto the line from the enemy to
        the coach at the earlier step. Positive when the enemy moves toward the coach.
        The coach's own movement is excluded. None when it cannot be told (R2-2)."""
        if len(dq) < self.pf["closing_samples"]:
            return None
        s = list(dq)
        span = (s[-1][0] - s[0][0]) * STEP_S
        if not span > 0.0:
            return None
        toward = 0.0
        for (_, e0, me0), (_, e1, _me1) in zip(s, s[1:]):
            line = [me0[i] - e0[i] for i in range(3)]
            n = math.sqrt(sum(v * v for v in line))
            if n > 1e-9:
                toward += sum((e1[i] - e0[i]) * line[i] for i in range(3)) / n
        return toward / self.upm / span

    def _f_fire_update(self) -> None:
        self.f_fire = ("yes" if any(self.f_fw) else
                       "no" if len(self.f_fw) >= self.pf["nofx_steps"] else "unknown")

    def _f_near_counts(self) -> bool:
        """R5-1: False while ``near_by_motion`` is on and the scale source is ``own_steps``,
        then distance makes no threat. R8-1: also False from the first step when
        ``near_by_motion_undeclared`` is on as well and the capabilities declare no scale.
        True otherwise (F4 as written)."""
        if not self.sw["near_by_motion"]:
            return True
        return not (self.f_scale_source == "own_steps"
                    or (self.sw["near_by_motion_undeclared"] and not self.f_scale_declared))   # R8-1

    def _f_is_threat(self, enemy: Mapping[str, Any]) -> bool:
        p, k = self.pf, self.f_near
        c = self.f_closing.get(k) if k is not None else None
        return ((self._f_near_counts() and enemy["dist_m"] < p["threat_m"])                # R5-1
                or (c is not None and c > p["closing_mps_min"])
                or (k is not None and self.t - self.f_named.get(k, -10 ** 9) <= p["threat_memory"])
                or (k is not None and self.t - self.f_anon.get(k, -10 ** 9) <= p["threat_memory"]))

    def _f_legs_owned(self) -> bool:
        """F4: the fight owns the legs against a threat, or when the weapon is landing."""
        return self.f_threat or self.f_fire == "yes"

    # ------------------------------------------------------------------ F3 (awareness)
    def _f3_sweeps(self, enemy: Mapping[str, Any] | None) -> tuple[str, str, dict[str, int]] | None:
        """F3a and F3b. A running look round goes on until R2-6 or R2-7 ends it."""
        p = self.pf
        if self.f_sw is not None:
            r = self._f_sweep_continue()
            if r is not None:
                return r
        if (not self.sw["no_outside_look"] and len(self.f_out_hits) >= p["outside_hits"] and self.can["turn"]   # R5-2
                and (self.f_look_t is None or self.t - self.f_look_t >= p["look_gap"])
                and (enemy is None or enemy["dist_m"] >= self._f_keepaway())):     # R2-6
            self.f_out_hits.clear()
            self.f_life_sweep = False
            self._f_start_sweep("outside")
            return self._f_sweep_step()
        if self.f_life_sweep and self.f_life_quiet > p["life_look_wait"]:
            self.f_life_sweep = False                     # R1-a: once per life, after the quiet wait
            if enemy is None and self.can["turn"]:
                if self.sw["life_look_needs_fast_turn"] and self._f_view_needs_slow():
                    return None                           # R8-2: the slow turn would be needed, no look round this life
                self._f_start_sweep("life")
                return self._f_sweep_step()
        return None

    def _f_view_needs_slow(self) -> bool:
        """R2-7: True when the view width the game reports (fov_deg times the declared aspect,
        else the vertical value) is narrower than ``look_turns_in_view`` fast turns. False when
        fov_deg is not reported. Read by ``_f_start_sweep`` and by R8-2."""
        width = None if self.f_fov is None else self.f_fov * (self.f_aspect or 1.0)
        return width is not None and self.pf["look_turns_in_view"] * self.f_turn_fast > width

    def _f_start_sweep(self, kind: str) -> None:
        """R2-7: the turn and the step guard of a fighter look round."""
        self._start_sweep()                               # v2's direction flip and periodic schedule
        slow = self.sweep_turn == "slow" or self._f_view_needs_slow()
        size = self.f_turn_slow if slow else self.f_turn_fast
        left = self.sweep_sign > 0
        key = (TURN_LEFT_SLOW if left else TURN_RIGHT_SLOW) if slow else (TURN_LEFT_FAST if left else TURN_RIGHT_FAST)
        x = self.pf["look_cap_x"] if kind == "outside" else self.pf["look_max_x"]   # R3-1
        guard = int(x * max(1, math.ceil(360.0 / max(size, 1e-6))))
        self.f_sw = {"kind": kind, "key": key, "sign": 1 if left else -1, "slow": slow,
                     "yaw": self.b["yaw"], "turned": 0.0, "steps": 0, "guard": guard,
                     "ids": set(self.f_ids_now)}
        self.f_look_t = self.t                            # R2-5: only the fighter's own look rounds
        self._cnt_look(kind, "started")

    def _f_end_sweep(self, outcome: str) -> None:
        if self.f_sw is not None:
            self._cnt_look(self.f_sw["kind"], outcome)
        self.f_sw = None
        self.sweep_left = 0

    def _f_sweep_continue(self) -> tuple[str, str, dict[str, int]] | None:
        """R2-6, R2-7 and R3-1: measure the turn from the observation, end on 360 degrees,
        on the guard, on an enemy not in view at the start, or on a hurt. An outside look
        round ends on a hurt only when the attacker is in view or health is under the low
        health mark (R3-1). None when it ended."""
        sw = self.f_sw
        assert sw is not None
        yaw = self.b["yaw"]
        sw["turned"] += wrap_deg(yaw - sw["yaw"]) * sw["sign"]
        sw["yaw"] = yaw
        hurt_ends = self.f_hurt_now and (sw["kind"] != "outside" or self.f_hurt_found
                                         or bool(self.b.get("low_health")))
        outcome = ("ended_by_enemy" if self.f_ids_now - sw["ids"] else
                   "completed" if sw["turned"] >= 360.0 - 1e-6 else
                   "cancelled" if (hurt_ends or sw["steps"] >= sw["guard"]) else None)
        if outcome is not None:
            self._f_end_sweep(outcome)
            return None
        return self._f_sweep_step()

    def _f_sweep_step(self) -> tuple[str, str, dict[str, int]]:
        sw = self.f_sw
        assert sw is not None
        sw["steps"] += 1
        self.sweep_left = max(1, sw["guard"] - sw["steps"])
        if sw["kind"] == "outside":
            self.f_posture, self.why = "sweep_outside", "hit twice by a body seen before and not in view, looking round"
            return "F3A_OUTSIDE_SWEEP", "look_round", {"turn": sw["key"], "move": MOVE_NONE, "aim": 0,
                                                       "pitch": self._level_pitch()}
        self.f_posture, self.why = "sweep_life", "a new life, looking round before anything else"
        return "F3B_LIFE_SWEEP", "look_round", {"turn": sw["key"], "move": MOVE_NONE, "pitch": self._level_pitch()}

    def _f3_search(self, esc: dict[str, int] | None) -> tuple[str, str, dict[str, int]] | None:
        """F3c: before exploring, walk to the nearest recent sighting, with the item go to.
        The sighting is forgotten when its trip starts (R2-8: one trip per sighting)."""
        it = self.intention
        if it is not None and it.get("kind") == "search":
            status = ("target_killed" if it.get("sid") in self.f_kill_now else
                      self._f_route_status() if "path" in it else self._intention_status())   # R5-3
            if status is None:
                self.f_posture, self.why = "search", "searching where an enemy was last seen"
                return "F3C_SEARCH", "search_last_seen", esc or self._go_to(it["pos"])
            self._drop(status)
        if self.intention is not None and self.intention.get("kind") != "explore":
            return None
        me = tuple(self.b["pos"])
        lo, hi = self.params["track_steps"], self.pf["sight_ttl"]
        cands = sorted((math.hypot(v["pos"][0] - me[0], v["pos"][1] - me[1]), k)
                       for k, v in self.f_sight.items() if lo < self.t - v["t"] < hi)
        if not cands:
            return None
        sid = cands[0][1]
        route = None
        if self.sw["search_needs_route"]:                 # R5-3: no route, no trip, nothing forgotten
            route = self._f_search_route(me, self.f_sight[sid]["pos"])
            if route is None:
                return None
        pos = self.f_sight.pop(sid)["pos"]
        self._drop("preempted_by_search") if self.intention is not None else None
        if route is None:
            self._commit("search", pos, sid=sid)
        else:
            self._commit("search", route[0], sid=sid, path=route, wp=0)    # R5-3: the first waypoint
        self._cnt_search_start()                          # R3-4: this trip is counted
        self.f_posture, self.why = "search", "searching where an enemy was last seen"
        return "F3C_SEARCH", "search_last_seen", esc or self._go_to(self.intention["pos"])  # type: ignore[index]

    def _f_search_route(self, me: tuple[float, ...], dst: Any) -> list[tuple[float, float, float]] | None:
        """R5-3: the hint's waypoints from the own position to the sighting, or None when
        there is no hint, it raises, or its answer is not a non empty list of positions."""
        if self.nav is None or dst is None:
            return None
        try:
            r = self.nav.route(me, dst)                   # type: ignore[arg-type]
        except Exception:                                 # a faulty hint must never stop the coach
            self._cnt_route(False)                        # R7-4: counters only
            return None
        path = [_xyz(q) for q in r] if isinstance(r, (list, tuple)) and r else None
        if path is None or any(q is None for q in path):
            self._cnt_route(False)                        # R7-4: counters only
            return None
        self._cnt_route(True)                             # R7-4: counters only
        return path                                       # type: ignore[return-value]

    def _f_route_status(self) -> str | None:
        """R5-3: the status of a search trip on a hinted route. Waypoints are passed as the
        explorer passes them. "reached" only at the last one, within ``item_reach_m``.
        None while the trip goes on, else today's reason word."""
        it, p = self.intention, self.params
        assert it is not None
        me = tuple(self.b["pos"])
        s = self.m(p["cell_m"])
        here = self.cell(me)                              # type: ignore[arg-type]
        path = it["path"]
        while it["wp"] < len(path) - 1:
            q = path[it["wp"]]
            if here == self.cell(q) or math.hypot(q[0] - me[0], q[1] - me[1]) <= 0.35 * s:
                it["wp"] += 1
                it["pos"] = path[it["wp"]]
                it.pop("best_d", None)
            else:
                break
        d = math.hypot(it["pos"][0] - me[0], it["pos"][1] - me[1])
        if it["wp"] >= len(path) - 1 and d <= self.m(p["item_reach_m"]):
            return "reached"
        if self.t - it["since"] > p["nav_timeout_steps"] + 20 * (len(path) - 1):
            return "timeout"
        if "best_d" not in it or d < it["best_d"] - self.m(p["progress_m"]):
            it["best_d"], it["best_t"] = d, self.t
        elif self.t - it["best_t"] > p["progress_steps"]:
            return "no_progress"
        return None

    def _intention_status(self) -> str | None:
        """R7-1, behind ``search_needs_route``: while a routed search trip is active its
        status is always the routed test, whichever rule of the ladder asks (the tracking
        rule right after an enemy is lost included), so a middle waypoint never reads
        "reached". Every other intention, and every other set, is v3's own test."""
        it = self.intention
        if (self.f_on and self.sw["search_needs_route"] and it is not None
                and it.get("kind") == "search" and "path" in it):
            return self._f_route_status()
        return super()._intention_status()

    def _drop(self, reason: str) -> None:
        if self.f_on:
            self._cnt_drop(reason)                        # R3-4, R4-2: counters only
        super()._drop(reason)

    # ------------------------------------------------------------------ the navigation hint (R7-3, R7-4)
    def _f_own_ground_denied(self, b: Mapping[str, Any]) -> bool:
        """R7-3: True when a hint is set, the body is alive and the hint answers exactly
        False to "can a body stand here" for the coach's own position this step. An answer
        of None, any other value, or an exception is no answer, so False. A pure query of
        the hint (``NavHint`` methods are pure). Read by ``_walk_ok`` under ``hint_guard``
        and by the counters."""
        if self.nav is None or not b.get("alive"):
            return False
        try:
            return self.nav.walkable(tuple(b["pos"])) is False   # type: ignore[arg-type]
        except Exception:                                 # a faulty hint is treated as no answer
            return False

    def _f_guarded(self) -> bool:
        """R7-3: on this step the hint's walkable answers are not believed."""
        return self.f_on and self.sw["hint_guard"] and self.f_own_denied

    def _walk_ok(self, pos: Any) -> bool:
        """R7-3: under ``hint_guard``, on a step where the hint denied the ground underfoot,
        only the coach's own hazard cells make a position not walkable. So no move (v3's
        move veto) and no back step (``_back_ok``) is refused because of the hint, and no
        frontier is skipped because of it. Otherwise v3's own test."""
        if self._f_guarded():
            return self.cell(pos) not in self.hazard
        return super()._walk_ok(pos)

    def _safe(self, kw: dict[str, int]) -> dict[str, int]:
        """v3's move veto, unchanged. R7-4: a veto the hint caused is counted."""
        out = super()._safe(kw)
        if self.f_on and out.get("move", MOVE_NONE) != kw.get("move", MOVE_NONE):
            self._cnt_refused(kw)                         # R7-4: counters only
        return out

    def _pick_frontier(self):                             # type: ignore[override]
        """v3's frontier choice, unchanged. R7-4: while it runs the hint is seen through
        ``_RouteCount``, which passes every call and answer through and counts the routes
        asked. With no hint set nothing is wrapped."""
        if not self.f_on or self.nav is None:
            return super()._pick_frontier()
        hint = self.nav
        self.nav = _RouteCount(hint, self._cnt_route)    # type: ignore[assignment]
        try:
            return super()._pick_frontier()
        finally:
            self.nav = hint

    # ------------------------------------------------------------------ F4 to F6 (postures)
    def _f_keepaway(self) -> float:
        k = self.pf["keepaway_m"]
        if self.sw["one_life"] and self.f_death_cost == "costly":
            k *= self.pf["costly_keepaway_x"]             # F2: more room while death is costly
        return k

    def _f_ahead(self, key: int) -> tuple[float, tuple[float, float, float]]:
        """The bearing of move ``key`` from the reported view, and the point ``safe_look_m`` along it."""
        me = tuple(self.b["pos"])
        deg = self.b["yaw"] + _MOVE_OFFSET[key]
        r, d = math.radians(deg), self.m(self.params["safe_look_m"])
        return deg, (me[0] + d * math.cos(r), me[1] + d * math.sin(r), me[2])

    def _f_known_ground(self, key: int) -> bool:
        """F6 after lethal evidence: a cell stood in, or one the navigation hint calls walkable."""
        _, q = self._f_ahead(key)
        c = self.cell(q)
        if c == self.cell(tuple(self.b["pos"])) or self.visits.get(c, 0) > 0:  # type: ignore[arg-type]
            return True
        if self.nav is not None and not self._f_guarded():   # R7-3: not believed on a guarded step
            try:
                return self.nav.walkable(q) is True
            except Exception:                             # a faulty hint is treated as unknown
                return False
        return False

    def _f_stood(self, away_bearing: float) -> bool:
        """R3-3: the cell behind (the point ``_back_ok`` checks) was stood in this episode."""
        me = tuple(self.b["pos"])
        r, d = math.radians(away_bearing), self.m(self.params["safe_look_m"])
        return self.visits.get(self.cell((me[0] + d * math.cos(r), me[1] + d * math.sin(r), me[2])), 0) > 0

    def _f6_choice(self, enemy: Mapping[str, Any]) -> str | None:
        """F6: "advance" on every step while the weapon is not landing and every condition
        of F6 holds. R2-12: no fast start, a progress test per enemy, and no advance within
        ``threat_memory`` steps of a hurt while death is costly. None when F6 does not act."""
        p, pf = self.params, self.pf
        nid = self.f_near
        st = self.f6
        if st is not None and st["id"] == nid and enemy["dist_m"] <= p["backoff_m"]:
            self.f_fw.clear()                             # near range reached: hold there for a fresh window
            self._f_fire_update()
        it = self.intention
        c = self.f_closing.get(nid) if nid is not None else None
        hurt_recently = self.f_death_cost == "costly" and self.t - self.f_hurt_t <= pf["threat_memory"]
        if (nid is not None and nid not in self.f6_gave_up and self.f_fire == "no"
                and c is not None and c <= pf["closing_mps_min"] and enemy["dist_m"] > p["backoff_m"]
                and (it is None or it.get("kind") == "explore") and not hurt_recently):
            pr = self.f6_prog.setdefault(nid, {"best": enemy["dist_m"], "k": 0, "best_k": 0})
            pr["k"] += 1
            if enemy["dist_m"] < pr["best"] - p["progress_m"]:
                pr["best"], pr["best_k"] = enemy["dist_m"], pr["k"]
            elif pr["k"] - pr["best_k"] >= p["progress_steps"]:
                self.f6_gave_up.add(nid)                  # R2-12: the gap does not shrink, given up
                self.f6 = None
                return None
            self.f6 = {"id": nid}
            return "advance"
        self.f6 = None
        return None

    def _f_posture_choice(self, enemy: Mapping[str, Any]) -> str:
        """The posture of the engage rung this step, in the spec's order F5, F6, F4. Called
        only with an enemy perceived and the weapon state ok. "v3" means v3's own engage."""
        sw, pf = self.sw, self.pf
        if sw["posture_back"]:
            c = self.f_closing.get(self.f_near) if self.f_near is not None else None
            if (c is not None and c > pf["closing_mps_min"]
                    and self.params["backoff_m"] <= enemy["dist_m"] < self._f_keepaway()):   # R3-3: the band F5 adds
                away = bearing(tuple(enemy["pos"]), tuple(self.b["pos"]))      # type: ignore[arg-type]
                if (self._move_key(away) not in (MOVE_LEFT, MOVE_RIGHT) and self._back_ok(away)
                        and self._f_stood(away) and not self._back_blocked()):  # R3-3: stood ground only
                    self.f6 = None
                    return "back"
        if sw["posture_close"]:
            r = self._f6_choice(enemy)
            if r is not None:
                return r
        if sw["two_channel"] and not self._f_legs_owned():
            return "travel"
        return "v3"

    def _f_engage(self, posture: str, enemy: Mapping[str, Any]) -> tuple[str, str, dict[str, int]]:
        """The engage rung under the posture chosen by F5 or F6."""
        b, p = self.b, self.params
        self.sweep_left = 0
        me, ep = tuple(b["pos"]), tuple(enemy["pos"])
        if posture == "back":
            self.f_posture = "step_back"
            self.why = self.f_why = "enemy closing and near, stepping back"
            return "R3_ENGAGE", "step_back", {"aim": 1, "move": self._move_key(bearing(ep, me))}  # type: ignore[arg-type]
        self.back_start = None
        key = self._move_key(bearing(me, ep))            # type: ignore[arg-type]
        if not self.lethal_evidence or self._f_known_ground(key):
            self.f_posture = "close_in"
            self.why = self.f_why = "shots are not landing on a still target, closing in"
            return "R3_ENGAGE", "close_in", {"aim": 1, "move": key}
        hold_crouch = 1 if (enemy["dist_m"] >= p["crouch_m"] and self.can["crouch"]) else 0
        self.f_posture = "hold"
        self.why = self.f_why = "shots are not landing but the ground ahead is not known, holding"
        return "R3_ENGAGE", "hold", {"aim": 1, "move": MOVE_NONE, "crouch": hold_crouch}

    # ------------------------------------------------------------------ the rule ladder
    def model(self) -> dict[str, Any]:
        """The game model of spec section 2, JSON serialisable (a pure query)."""
        near = self.f_near if self.b.get("enemy") is not None else None
        c = None if near is None else self.f_closing.get(near)
        sw = self.f_sw
        return {"death_cost": self.f_death_cost, "units_per_m": round(self.upm, 6),
                "unit_m": round(1.0 / self.upm, 6) if self.upm else None,
                "scale_source": self.f_scale_source, "scale_unknown": self.f_scale_unknown,
                "map_clears": self.f_map_clears,
                "hit_from_outside": len(self.f_out_hits),
                "sightings": len(self.f_sight),
                "nearest": near, "closing_mps": None if c is None else round(c, 3),
                "fire_working": self.f_fire, "threat": self.f_threat,
                "advance": None if self.f6 is None else dict(self.f6),
                "look_round": None if sw is None else {"kind": sw["kind"], "turned_deg": round(sw["turned"], 2),
                                                       "steps": sw["steps"], "slow": sw["slow"]}}

    def readings(self, final_obs: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """R3-4 and R4: the coach's own counters for the episode so far (see READINGS in the
        module docstring), with exactly the keys of ``READINGS_KEYS``. An empty dict with
        every switch off. R4-3: ``final_obs``, the last observation of the episode, adds a
        death it shows that the coach has not seen, under the posture of the last decision.
        Calling it changes nothing, so calling it twice never counts twice."""
        if not self.f_on:
            return {}
        rd = json.loads(json.dumps(self.f_rd))
        if self.f_common.final_death(final_obs):
            d = rd["own_deaths_by_posture"]
            d[self.f_posture] = d.get(self.f_posture, 0) + 1
        rd["scale"] = {"source": self.f_scale_source, "units_per_m": round(self.upm, 6),
                       "unknown": self.f_scale_unknown}
        rd["death_cost"] = self.f_death_cost
        rd["common"] = self.f_common.readings(final_obs)
        rd["hint_use"] = {"present": self.nav is not None, **rd["hint_use"]}            # R7-4
        assert set(rd) == set(READINGS_KEYS) and tuple(rd["hint_use"]) == HINT_USE_KEYS
        return {k: rd[k] for k in READINGS_KEYS}

    def act(self, obs: Mapping[str, Any] | None) -> Action:
        a = super().act(obs)
        if self.f_on:
            b = self.b
            self.f_offered = bool(a.aim == 1 and b.get("enemy") is not None and b.get("weapon_state") == "ok")
            self.f_offered_id = self.f_near
            self._cnt_act(obs, a)                          # R3-4, R4: counters only
            self.last_trace["fighter"] = {"switches": self.switches_on(), "model": self.model(),
                                          "posture": self.f_posture,
                                          "why": self.f_why or ("as coach v3: " + (self.why or self.last_trace["rule"]))}
        return a

    def _decide_v3(self) -> tuple[str, str, dict[str, int]]:
        """R2-1: with every switch off, v3's own method. Otherwise the copied ladder, and
        when F4 freed the legs (R2-10) the lower rung's action with aim 1 kept."""
        if not self.f_on:
            return super()._decide_v3()
        self.f_posture, self.f_why, self.f_travel = "v3", "", False
        rule, intention, kw = self._f_ladder()
        if self.f_travel:
            self.f_posture = "travel_aiming"
            self.why = self.f_why = ("enemy in view is no threat and not being hurt, travelling while "
                                     f"aiming ({rule}, {intention})")
            return "R3_ENGAGE", "travel_aiming", {**kw, "aim": 1}
        return rule, intention, kw

    def _f_ladder(self) -> tuple[str, str, dict[str, int]]:
        # A copy of GenericCoachV3._decide_v3. Every added line is marked # [F]; the test
        # test_copied_ladder_matches_v3_source removes them and compares the rest with v3.
        b, p = self.b, self.params
        sw = self.sw                                                                  # [F]
        if not b["alive"]:
            self.intention = None
            self.why = "dead, pressing the respawn keys in rotation"
            return "R0_DEAD_RESPAWN", "respawn", self._respawn_press()

        ws, enemy = b["weapon_state"], b["enemy"]
        can_shoot = ws in ("ok", "fallback", "reload")
        aim = 1 if (enemy is not None and can_shoot) else 0
        if ws != "ok":                                                                # [F]
            self.f6 = None                                                            # [F] F6 needs a usable weapon

        verb = self._weapon_verb()
        if verb is not None:
            return verb
        ws = b["weapon_state"]

        travelling = enemy is None or ws in ("unarmed", "no_ammo", "fallback")
        travelling = travelling or (sw["two_channel"] and enemy is not None             # [F]
                                    and ws == "ok" and not self._f_legs_owned())        # [F]
        if b["stuck"] and travelling and self.slide_left <= 0:
            self._on_blocked()

        # R2H lethal ground under the feet: walk back to where it did not hurt
        if b["on_lethal_ground"] and self.safe_pos is not None:
            me = tuple(b["pos"])
            if math.hypot(self.safe_pos[0] - me[0], self.safe_pos[1] - me[1]) > self.m(p["item_reach_m"]):
                if self.intention is None or self.intention.get("kind") != "retreat":
                    self._drop("preempted_by_hazard") if self.intention is not None else None
                    self._commit("retreat", self.safe_pos)
                if self.t - self.intention["since"] <= p["retreat_steps"]:       # type: ignore[index]
                    self.why = "environment damage here, returning to safe ground"
                    tb = bearing(me, self.safe_pos)             # type: ignore[arg-type]
                    return "R2H_LEAVE_HAZARD", "leave_hazard", {"move": self._move_key(tb), "aim": aim,
                                                                "turn": self._turn_toward(tb)[0],
                                                                "pitch": self._level_pitch()}
        if self.intention is not None and self.intention.get("kind") == "retreat":
            self._drop("retreat_over")

        if sw["awareness"]:                                                           # [F] F3a, F3b
            r = self._f3_sweeps(enemy)                                                # [F]
            if r is not None:                                                         # [F]
                self.f_why = self.why                                                 # [F]
                return r                                                              # [F]
        posture = self._f_posture_choice(enemy) if (enemy is not None and ws == "ok") else None  # [F]
        if posture == "travel":                                                       # [F] F4 (R2-10)
            self.f_travel = True                                                      # [F]
            enemy = None                                                              # [F] the lower ladder runs

        if enemy is not None:
            supply = (ws in ("unarmed", "no_ammo", "fallback") and self.intention is not None
                      and self.intention.get("kind") == "item")
            if self.intention is not None and not supply and not (
                    ws in ("unarmed", "no_ammo", "fallback", "dry") and self.intention.get("kind") == "explore"):
                self._drop("preempted_by_enemy")
            if ws == "unarmed":
                return self._no_weapon("R2U_UNARMED", enemy, self._escape(), 0)  # type: ignore[return-value]
            if ws in ("no_ammo", "fallback"):
                return self._no_weapon("R2A_NO_AMMO", enemy, self._escape(),     # type: ignore[return-value]
                                       1 if ws == "fallback" else 0)
            if ws == "dry":                                    # a search of the weapons is running
                away = bearing(tuple(enemy["pos"]), tuple(b["pos"]))            # type: ignore[arg-type]
                mvkw = ({"move": self._move_key(away)} if enemy["dist_m"] < p["backoff_m"] and self._back_ok(away)
                        else self._strafe())
                self.why = "weapon dry, waiting for the switch"
                rule = "R2_EVADE_LOW_HEALTH" if b["low_health"] else "R1_EMPTY_IN_FIGHT"
                return rule, ("evade" if b["low_health"] else "switch_weapon"), {**mvkw, "turn": TURN_NONE}
            if ws == "reload":
                self.why = "reloading, keeping the view on the enemy"
                return "R1_EMPTY_IN_FIGHT", "reload", {"aim": 1, **self._strafe()}
            if posture not in (None, "v3"):                                           # [F] F5, F6
                return self._f_engage(posture, enemy)                                 # [F]
            # R3 engage, as v2: hold, crouch at range, back away when close. v3: backing
            # only where _back_ok allows it (E4). The in fight swap moved to the preferred
            # weapon (W4), so no next weapon press is sent here.
            self.sweep_left = 0
            crouch = 0
            away = bearing(tuple(enemy["pos"]), tuple(b["pos"]))                # type: ignore[arg-type]
            if enemy["dist_m"] < p["backoff_m"] and not self._back_blocked() and self._back_ok(away):
                mv = MOVE_BACK
            else:
                self.back_start = None
                mv = MOVE_NONE
                if enemy["dist_m"] >= p["crouch_m"] and self.can["crouch"]:
                    crouch = 1
            self.why = "enemy perceived, weapon usable"
            return "R3_ENGAGE", "engage", {"aim": 1, "move": mv, "crouch": crouch}

        self.f6 = None                                                                # [F] no F6 advance here
        self.strafe_left = 0
        esc = self._escape()

        if ws == "unarmed":
            r = self._no_weapon("R2U_UNARMED", None, esc, 0)
            if r is not None:
                return r
        # R2A with no enemy in view: fetch ammunition when one is known, else go on below
        if ws in ("no_ammo", "fallback"):
            r = self._no_weapon("R2A_NO_AMMO", None, esc, 0)
            if r is not None:
                return r

        # R3T, as v2
        if b["last_seen"] is not None:
            self.sweep_left = 0
            ls = self.last_seen["pos"]                          # type: ignore[index]
            turn, _ = self._turn_toward(bearing(tuple(b["pos"]), ls))           # type: ignore[arg-type]
            kind = None if self.intention is None else self.intention.get("kind")
            if kind is None or kind == "explore":
                mv = (esc or self._explore_action())["move"]
            elif self._intention_status() is None:
                mv = self._move_key(bearing(tuple(b["pos"]), self.intention["pos"]))   # type: ignore[index, arg-type]
            else:
                mv = MOVE_NONE
            self.sweep_left = 0
            self.why = "enemy lost from view moments ago"
            return "R3T_TRACK_LAST_SEEN", "track", {"turn": turn, "move": mv, "pitch": self._level_pitch()}

        # R4, as v2, with the use press on a clean step
        if b["low_health"]:
            h = [i for i in self._items if i["health"] and self.item_cooldown.get(i["key"], -1) <= self.t]
            if h:
                if self.intention is None or self.intention.get("key") != h[0]["key"]:
                    self._drop("preempted_by_health")
                    self._commit("item", h[0]["pos"], key=h[0]["key"])
                status = self._intention_status()
                if status is None:
                    self.why = "low health, a health item is known"
                    return "R4_SEEK_HEALTH", "seek_health", self._with_use(esc or self._go_to(self.intention["pos"]), h[0])  # type: ignore[index]
                self._drop(status)

        # R5, as v2. Environment damage never sets hit_unseen (E4).
        if b["threat_bearing"] is not None:
            turn, err = self._turn_toward(b["threat_bearing"])
            if turn != TURN_NONE:
                self.sweep_left = 0
                return "R5_TURN_TO_THREAT", "face_threat", {"turn": turn, "move": MOVE_NONE,
                                                            "pitch": self._level_pitch()}
        if b["hit_unseen"] and self.sweep_left <= 0 and self.can["turn"]:
            self._start_sweep()
            self.sweep_left -= 1
            mv = (self._move_key(bearing(tuple(b["pos"]), self.intention["pos"]))    # type: ignore[arg-type]
                  if self.intention is not None else MOVE_NONE)
            self.why = "hit by something not perceived"
            return "R5_TURN_TO_THREAT", "search", {"turn": self._sweep_turn(), "move": mv,
                                                   "pitch": self._level_pitch()}

        # R7, as v2
        if b["objective"] is not None:
            op = self.objective["pos"]                          # type: ignore[index]
            if self.intention is None or self.intention.get("kind") != "objective" or self.intention["pos"] != op:
                self._drop("preempted_by_objective") if self.intention is not None else None
                self._commit("objective", op)
            status = self._intention_status()
            if status is None:
                self.why = "the game announced an objective position"
                return "R7_FOLLOW_OBJECTIVE", "go_objective", esc or self._go_to(op)
            self._drop(status)
            self.objective = None

        # R8, as v2, with the use press on a clean step
        cands = [i for i in self._items if i["dist"] <= self.m(p["item_range_m"])
                 and self.item_cooldown.get(i["key"], -1) <= self.t]
        if self.intention is not None and self.intention.get("kind") == "item":
            status = self._intention_status()
            if status is None:
                tgt = next((i for i in self._items if i["key"] == self.intention["key"]), None)
                self.why = "walking to a known item"
                return "R8_COLLECT_ITEM", "collect", self._with_use(esc or self._go_to(self.intention["pos"]), tgt)
            self._drop(status)
        if (cands and (self.intention is None or self.intention.get("kind") == "explore")
                and self.t >= self.next_item_t):
            self._drop("preempted_by_item") if self.intention is not None else None
            self._commit("item", cands[0]["pos"], key=cands[0]["key"])
            self.why = "a known item is in range"
            return "R8_COLLECT_ITEM", "collect", self._with_use(esc or self._go_to(cands[0]["pos"]), cands[0])

        if sw["awareness"]:                                                           # [F] F3c, just above exploring
            r = self._f3_search(esc)                                                  # [F]
            if r is not None:                                                         # [F]
                self.f_why = self.why                                                 # [F]
                return r                                                              # [F]

        # R9 explore
        self.why = self.why or "nothing else to do, exploring the nearest frontier"
        return "R9_EXPLORE", "explore", esc or self._explore_action()


class GeneralFighterFirstCheck(GeneralFighter):
    """R3-4: the fighter with ``FIRST_CHECK``, for a driver that accepts only a coach class.
    The two posture switches stay off (R2-13, R3-5)."""

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0,
                 keep_trace: bool = False, nav_hint: NavHint | None = None) -> None:
        super().__init__(caps, seed=seed, keep_trace=keep_trace, nav_hint=nav_hint, switches=FIRST_CHECK)


class GeneralFighterSecondCheck(GeneralFighter):
    """R5 (spec 10.1): the fighter with ``SECOND_CHECK``, for a driver that accepts only a
    coach class. ``FIRST_CHECK`` plus the three R5 switches. The posture switches stay off."""

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0,
                 keep_trace: bool = False, nav_hint: NavHint | None = None) -> None:
        super().__init__(caps, seed=seed, keep_trace=keep_trace, nav_hint=nav_hint, switches=SECOND_CHECK)


class GeneralFighterThirdCheck(GeneralFighter):
    """R7 (spec 15.10): the fighter with ``THIRD_CHECK``, for a driver that accepts only a
    coach class. ``SECOND_CHECK`` plus ``hint_guard``. With no hint set it decides exactly
    as ``SECOND_CHECK``. The posture switches stay off."""

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0,
                 keep_trace: bool = False, nav_hint: NavHint | None = None) -> None:
        super().__init__(caps, seed=seed, keep_trace=keep_trace, nav_hint=nav_hint, switches=THIRD_CHECK)


class GeneralFighterFourthCheck(GeneralFighter):
    """R8 (spec 15.12): the fighter with ``FOURTH_CHECK``, for a driver that accepts only a
    coach class. ``THIRD_CHECK`` plus ``near_by_motion_undeclared`` and
    ``life_look_needs_fast_turn``. The posture switches stay off."""

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0,
                 keep_trace: bool = False, nav_hint: NavHint | None = None) -> None:
        super().__init__(caps, seed=seed, keep_trace=keep_trace, nav_hint=nav_hint, switches=FOURTH_CHECK)
