"""The per-game neural pilot for the injection pilot (TRAINING-PLAN.md section 2, Stage 3 Addendum M).

``ufa.pilot.ppo`` trains it, ``ufa.pilot.policy`` loads a checkpoint as a policy object
(``reset(seed)`` and ``obs -> Action``), ``ufa.pilot.sequence`` runs games one at a time
as a detached, resumable job. Only ``ppo`` and ``policy`` import torch and numpy.
"""
