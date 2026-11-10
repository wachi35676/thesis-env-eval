"""The ET-DMG-01 measurement copy (ruling E1, 2026-11-09). Applied ONLY to a separate copy of the
hook tree (rollout-2026-11-08\\meas), never to the hook, patched or sabotage copies, and never used
for a proof. It sets ufa_meas_bf to ThesisCtl_PerpSpeed(attacker, target) at the site where the
ET-DMG-01 guarded block sits (Bullet_Fire_Extended, just before G_DamageExt) and resets it to -2
after the call, so each damage call record of apply_obs_dmgcall.py carries the helper's value at
the patch site beside its exact value at the damage tap.

    python apply_meas_dmg.py <tree>
"""
from __future__ import annotations

import sys
from pathlib import Path

MARK = "rollout 2026-11-09 measurement copy only (ET-DMG-01, E1)"
CALL = "\t\tG_DamageExt(traceEnt, attacker, attacker, dir, tr.endpos, damage, (distance_falloff ? DAMAGE_DISTANCEFALLOFF : 0), mod, &hitType);"


def main(tree: Path) -> int:
    p = tree / "src/game/g_weapon.c"
    t = p.read_bytes().decode("latin-1")
    if MARK in t:
        print("already applied")
        return 0
    nl = "\r\n" if "\r\n" in t else "\n"
    old = CALL + nl
    if t.count(old) != 1:
        raise SystemExit(f"anchor found {t.count(old)} times")
    new = ("\t\tufa_meas_bf = ThesisCtl_PerpSpeed(attacker->s.number, traceEnt->s.number);   /* " + MARK + " */" + nl
           + old + "\t\tufa_meas_bf = -2.f;   /* " + MARK + " */" + nl)
    p.write_bytes(t.replace(old, new).encode("latin-1"))
    print("applied")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
