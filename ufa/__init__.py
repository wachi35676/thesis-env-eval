"""Universal FPS Adapter (UFA): one canonical contract for every FPS game.

Spec: docs/fps-expansion/ADAPTER-DESIGN.md. Start with ufa/README.md.

Modules (standard library only unless noted):
  contract   canonical Action, observation validator, cadence constants
  base       abstract Adapter + ProcessGroup, JsonLineChannel, Xvfb, ports, RealTimeStepper
  humanlike  generic human-like layer (frustum, LOS, 2-step delay, 400 deg/s turn and look cap)
  aim        AimMacro: resolves Action.aim into a capped look toward a perceivable target
  replay     combat determinism check: python -m ufa.replay <adapter> --out replay.json
  smoke      common smoke harness: python -m ufa.smoke <adapter> --out smoke.json
  registry   discover ufa/adapters/*/adapter.py
  env        UfaEnv (gymnasium + numpy, imported only by this module)
"""
CONTRACT_VERSION = "1.2"
# 1.1: aim field (Discrete 9600) and continuous look
# 1.2 (2026-11-05): the aim macro decides fire on the start-of-step view, not the post-turn view
