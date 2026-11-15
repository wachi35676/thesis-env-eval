"""Experiment R-1 (docs/fps-expansion/reflex-explore/JUDGEMENT-2026-11-15.md section 4).

NEW package, 2026-11-15. Built and tested offline only. No module here is imported by any
pinned file (``ufa/aim.py``, ``ufa/humanlike.py``, ``ufa/humanlike_v1_1.py``, ``ufa/coach``,
the acceptance files, the adapters), and nothing here edits one.

  aim_v2     the aim helper version 2.0 (constant speed lead), selected by an explicit key
  debounce   the one key debounce every R-1 body and arm acts through
  track      the track mode action interface, features, return and PPO trainer
  bodies     every body and arm of R-1, each behind the shared debounce
  measure    per step streams, episode readings, the exact permutation test
  machine    the machine reading and the yield decision (third party beside two supervisors)
  r1_plan    the plan of R-1 and its pass rule, fixed before any run
  r1         the command line: plan, verify-seeds, launch, loop, worker, analyse, status, dry-run
  standin    the stand in environment for the dry run (NOT a game, never a result)
"""
