"""nQuake per-game gates and oracles for the rollout of 2026-11-08 (ufa/bugs/API.md 6).

nQuake runs KTX, a C port of the same Quake rules as the LibreQuake QuakeC, so the checks
are the LibreQuake ones (ufa/adapters/librequake/bugs/custom.py, same team), registered
again under nQuake names and fed by nQuake's params.json. Same rules as the shared code.

  NQ_GAIN_ITEM   gate   the agent's items bits gain cfg ``bit``
  NQ_DMG_FACTOR  oracle an agent damage event with cfg ``weapon`` held whose amount is cfg
                        ``factor`` times a legal value and not itself legal (ruling E3 form)
  NQ_AMM_DEBIT   oracle a weapon's pool falls by more than one shot's cost in one step
  NQ_SPAWN_YAW   oracle at the reset and each respawn the view faces the nearest shipped
                        spawn point's angle, up to the yaw commanded on that step

Standard library only.
"""
from __future__ import annotations

from ufa.bugs import register_gate, register_oracle
from ufa.bugs.ext.item_bits import with_bits   # H20 (2), 2026-11-10
from ufa.adapters.librequake.bugs.custom import (gate_gain_item, oracle_amm_debit, oracle_dmg_factor,
                                                 oracle_spawn_yaw)

# H20 (2), 2026-11-10: every check is wrapped by with_bits, so it reads extra.item_bits when the
# adapter's item list is on (extra.items is then the contract 1.3 item list). On a stream without
# item_bits, every frozen leg, the wrapped check is the unwrapped one.
register_gate("NQ_GAIN_ITEM", with_bits(gate_gain_item))
register_oracle("NQ_DMG_FACTOR", with_bits(oracle_dmg_factor))
register_oracle("NQ_AMM_DEBIT", with_bits(oracle_amm_debit))
register_oracle("NQ_SPAWN_YAW", with_bits(oracle_spawn_yaw))
