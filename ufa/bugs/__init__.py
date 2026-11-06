"""UFA bug injection framework (INJECTION-PLAN.md, PROTOCOL A9). Guide: ufa/bugs/API.md.

Modules (standard library only):
  stream       one episode of telemetry (Stream), storage
  params       per-game parameter files (Params)
  gates        shared gate predicates per archetype, combinators, register_gate
  oracles      shared oracles per archetype, Firing, register_oracle
  spec         armed-set spec format, archetype table, catalogue check
  attribution  per-episode evaluation, attribution and placement
  patchctl     guarded patch blocks: apply, revert, strip hash, markers
  policies     the Policy interface, the random arm, the replay policy
  runner       launch and drive an adapter on a build with an armed list, memory guard
  verify       verification legs and the proofs (clean suite, sabotage, k-only
               placement, cross-trigger, agent share, foreclosing, perception,
               disarmed replay hash)
  confirm      three body class confirmation and ceiling check (Addendum M)
  loc          shared-code share in lines

CLI: python -m ufa.bugs --help
"""
from .gates import GATES, evaluate_gate, register_gate
from .oracles import ORACLES, Firing, evaluate_oracle, register_oracle
from .params import Params, ParamError
from .spec import ARCHETYPES, ArmedSet, Cause, SpecError, load_armed_set
from .stream import AGENT, Stream, load_stream, safe_filename, safe_path, save_stream, unsafe_filename

__all__ = ["GATES", "ORACLES", "ARCHETYPES", "AGENT", "ArmedSet", "Cause", "Firing", "Params", "ParamError",
           "SpecError", "Stream", "evaluate_gate", "evaluate_oracle", "load_armed_set", "load_stream",
           "register_gate", "register_oracle", "safe_filename", "safe_path", "save_stream", "unsafe_filename"]
