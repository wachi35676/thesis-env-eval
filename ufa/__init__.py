"""Universal FPS Adapter (UFA): one canonical contract for every FPS game.

Spec: docs/fps-expansion/ADAPTER-DESIGN.md. Start with ufa/README.md.

Modules (standard library only unless noted):
  contract   canonical Action, observation validator, cadence constants
  base       abstract Adapter + ProcessGroup, JsonLineChannel, Xvfb, ports, RealTimeStepper
  humanlike  generic human-like layer (frustum, LOS, 2-step delay, 400 deg/s turn cap)
  smoke      common smoke harness: python -m ufa.smoke <adapter> --out smoke.json
  registry   discover ufa/adapters/*/adapter.py
  env        UfaEnv (gymnasium + numpy, imported only by this module)
"""
CONTRACT_VERSION = "1.0"
