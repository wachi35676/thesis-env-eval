"""R-1f, one reflex network per game with a staged budget, 2026-11-25 (design ``R1F-DESIGN-2026-11-25.md``, an addendum
to ``R1E-DESIGN-R2-2026-11-25.md``; decision rows H448 and H449).

A copy of ``ufa/r1e`` (which is not edited). Changed: ``plan_f`` (seeds, rungs, units, go rule text, disclosure),
``recipe_f`` (only the learning rate decay denominator: the per network plan), ``driver_f`` (one checkpoint per game
per lane, frozen rung copies, the rung scheduler, game locks busy under r1e or r1f), ``analysis_f`` (the one decision
function, the per game per rung analysis), ``smoke_f``, ``launch_f`` (texts), ``machine``, ``slotlaunch`` and
``seeds`` (process markers and paths). Byte identical to R-1e apart from their relative import lines (tested):
``reward_f``, ``episode_f``, ``harness``, ``view_f``, ``bodies_f``, ``streams``, ``actionlog``, ``replay``,
``crash_rule``, ``episodes``, ``pidkill``. Their docstrings therefore still say R-1e and name the ``_e`` modules;
the code is the recipe R-1f keeps. The RNG stream names ``r1e-wander-``, ``r1e-view-`` and ``r1e-random-`` are kept
on purpose, so every body meets R-1e's wander, noise and random streams.
"""
