"""Live check for the astra_floor handicap fix ``shop_ammo`` (2026-11-15). NOT RUN by the job that wrote it.

Starts the game, so only the orchestrator schedules it. It runs the frozen coach v3 through the
human-like layer, with the adapter's default hook only tree and ``{"shop_ammo": True}``, on
development seeds, and at every wave change reads only keys every run already publishes
(``extra.cash``, ``extra.wave``, ``self.ammo_mag``, ``self.ammo_reserve``) to confirm that the
shop bought the refill:

    bridges/piqueserver/.venv/Scripts/python.exe -m ufa.adapters.astra_floor.live_check_shop_ammo \
        --seeds 305900 305901 305902 --max-steps 1500 --out <scratch dir>

Pass when at least one episode reaches wave 2 and every wave change shows the pistol reserve
back at 48 and the magazine at 10 to 12 (a shot may leave on the first step of the new wave).
Cash before and after is printed beside it, with the game's clear bonus of 250 + 50 * wave. The script prints one line per wave change and a verdict line, writes
``shop_ammo_check.json`` in ``--out`` and exits 0 on pass, 1 when no episode reached wave 2,
2 on a failed check.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ufa.adapters.astra_floor.adapter import AstraFloorAdapter, PORT_BLOCK

PISTOL_MAG, PISTOL_RESERVE, AMMO_PRICE = 12, 48, 100


def clear_bonus(wave: int) -> int:
    """lib/game.ts finish(): cash += 250 + wave * 50 when a wave is cleared."""
    return 250 + wave * 50


def check_transition(prev: dict, nobs: dict) -> dict:
    """One wave change, from the last playing step of wave w to the first step of wave w + 1."""
    w = int(prev["extra"]["wave"])
    cash_before = int(prev["extra"]["cash"])
    cash_after = int(nobs["extra"]["cash"])
    want = cash_before + clear_bonus(w) - AMMO_PRICE
    s = nobs["self"]
    row = {"from_wave": w, "to_wave": int(nobs["extra"]["wave"]), "cash_before": cash_before,
           "cash_after": cash_after, "cash_expected_if_no_kill_reward": want, "ammo_mag": s["ammo_mag"],
           "ammo_reserve": s["ammo_reserve"], "weapon": s["weapon"]}
    # The refill is the proof: finish() never restores ammunition, only buy('ammo') does. The new
    # wave's first step runs 8 frames after the shop, so a shot may already have left the magazine.
    # Cash is recorded for the reader (kill rewards on the clearing step also land in it).
    row["ok"] = s["ammo_reserve"] == PISTOL_RESERVE and PISTOL_MAG - 2 <= s["ammo_mag"] <= PISTOL_MAG
    return row


def main(argv: list[str] | None = None) -> int:
    from ufa.aim import AimMacro  # noqa: F401  (the layer resolves aim itself)
    from ufa.coach.coach_v3 import GenericCoachV3
    from ufa.humanlike import HumanLikeLayer

    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", nargs="+", type=int, required=True)
    ap.add_argument("--max-steps", type=int, default=1500)
    ap.add_argument("--out", required=True)
    ap.add_argument("--port-lo", type=int, default=PORT_BLOCK[0])
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    layer = HumanLikeLayer(AstraFloorAdapter(), aim_seed=a.seeds[0])
    rows, reached = [], 0
    layer.launch(a.seeds[0], {"shop_ammo": True, "port_block": [a.port_lo, a.port_lo + 19],
                              "log_dir": str(out / "logs")})
    try:
        caps = layer.capabilities()
        assert caps.get("handicap_fixes", {}).get("keys") == {"shop_ammo": True}, caps.get("handicap_fixes")
        for seed in a.seeds:
            body = GenericCoachV3(caps, seed=seed)
            body.reset(seed)
            obs = layer.reset(seed)
            for _ in range(a.max_steps):
                nobs, _ = layer.step(body(obs))
                if int(nobs["extra"]["wave"]) > int(obs["extra"]["wave"]):
                    r = check_transition(obs, nobs)
                    r["seed"] = seed
                    rows.append(r)
                    reached += 1
                    print(json.dumps(r))
                obs = nobs
                if (obs.get("episode") or {}).get("done"):
                    break
    finally:
        layer.close()
    bad = [r for r in rows if not r["ok"]]
    verdict = "FAIL" if bad else ("PASS" if reached else "NO_WAVE_2")
    (out / "shop_ammo_check.json").write_text(json.dumps({"verdict": verdict, "rows": rows}, indent=1),
                                              encoding="utf-8")
    print(f"verdict {verdict}: {reached} wave changes, {len(bad)} failed")
    return 2 if bad else (0 if reached else 1)


if __name__ == "__main__":
    sys.exit(main())
