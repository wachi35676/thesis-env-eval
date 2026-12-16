"""IC10 every step decode (irr_chung). For every episode of a live run root (the stream named by each episodes.jsonl row), the
Python gate (ic10_gate.gates, the source of truth) gives the gate steps of every cause and the private channel extra.ufa_chan gives
the act steps; per ARMED cause: acts off gate (an act at a step where the gate did not pass) and silent gate passes (a gate pass
with no act), both directions. Any channel value of an UNARMED cause, an unknown number or a malformed channel is counted too.
A crash row (an "error" event, the adapter's copy of the last observation) is left out of the decode: no game step was completed
there, and the Python gate passes no cause on it (checked: counted under crash_row_gate_passes).

usage: eval_ic10.py <run_root> [<run_root> ...] --out <json>
Also writes, per body, the episodes with a gate pass of every cause (reach), the crash table and the arming read back.
"""
import argparse
import gzip
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ic10_gate as G  # noqa: E402

IDS = G.IDS


def episodes(root):
    for body_dir in sorted(Path(root).iterdir()):
        jl = body_dir / "episodes.jsonl"
        if not body_dir.is_dir() or not jl.exists():
            continue
        last = {}
        for ln in jl.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                r = json.loads(ln)
                last[(r["group"], r["episode"])] = r
        for key in sorted(last):
            yield body_dir.name, key, last[key]


def decode(rows, armed):
    gates = G.gates(rows)
    arm_n = {IDS.index(c) + 1 for c in armed}
    acts = {c: set() for c in IDS}
    bad, unarmed, crash_rows, chan_values = 0, 0, [], 0
    for t, r in enumerate(rows):
        o = r["obs"]
        if any(e.get("type") == "error" for e in (o.get("events") or [])):
            crash_rows.append(t)
            continue
        ch = (o.get("extra") or {}).get("ufa_chan")
        if not isinstance(ch, list):
            bad += 1
            continue
        for n in ch:
            chan_values += 1
            if not isinstance(n, int) or n < 1 or n > len(IDS):
                bad += 1
                continue
            if n not in arm_n:
                unarmed += 1
            acts[IDS[n - 1]].add(t)
    per = {}
    crash_gate = sum(1 for c in IDS for t in gates[c] if t in crash_rows)
    for c in IDS:
        gs = set(gates[c]) - set(crash_rows)
        if c in armed:
            per[c] = {"gate": len(gs), "acts": len(acts[c]), "off": len(acts[c] - gs), "silent": len(gs - acts[c]),
                      "off_steps": sorted(acts[c] - gs)[:5], "silent_steps": sorted(gs - acts[c])[:5]}
        else:
            per[c] = {"gate": len(gs), "acts": len(acts[c])}
    return gates, per, {"malformed": bad, "unarmed_acts": unarmed, "crash_rows": crash_rows, "channel_values": chan_values,
                        "crash_row_gate_passes": crash_gate}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    tot = {c: {"gate": 0, "acts": 0, "off": 0, "silent": 0} for c in IDS}
    reach = {}
    eps = 0
    summary = {"malformed": 0, "unarmed_acts": 0, "channel_values": 0, "crash_row_gate_passes": 0, "arming_bad": 0,
               "missing_streams": 0}
    crashes, armed_sets, per_ep = [], set(), []
    for root in a.roots:
        for body, key, er in episodes(root):
            sp = Path(er["stream_file"])
            if not sp.exists():
                summary["missing_streams"] += 1
                continue
            rows_all = [json.loads(l) for l in gzip.open(sp, "rt")]
            meta = rows_all[0].get("meta", {})
            rows = [r for r in rows_all if "obs" in r]
            armed = list(meta.get("ufa_bugs") or [])
            armed_sets.add(tuple(armed))
            gates, per, info = decode(rows, armed)
            eps += 1
            if not er.get("arming_ok", False):
                summary["arming_bad"] += 1
            for k in ("malformed", "unarmed_acts", "channel_values", "crash_row_gate_passes"):
                summary[k] += info[k]
            if er.get("done_reason") == "game_crash" or info["crash_rows"]:
                crashes.append({"root": str(root), "body": body, "group": key[0], "episode": key[1], "steps": er.get("steps"),
                                "crash_rows": info["crash_rows"], "weapon_last": rows[-1]["obs"]["self"].get("weapon")})
            for c in IDS:
                if c in armed:
                    for f in ("gate", "acts", "off", "silent"):
                        tot[c][f] += per[c][f]
                else:
                    tot[c]["acts"] += per[c]["acts"]
                if gates[c]:
                    reach.setdefault(body, {}).setdefault(c, []).append([key[0], key[1], len(gates[c])])
            per_ep.append({"root": str(root), "body": body, "group": key[0], "episode": key[1], "armed_n": len(armed),
                           "passes": {c: gates[c] for c in IDS if gates[c]},
                           "off": {c: per[c]["off_steps"] for c in armed if per[c]["off"]},
                           "silent": {c: per[c]["silent_steps"] for c in armed if per[c]["silent"]}})
    res = {"roots": a.roots, "episodes": eps, "armed_sets": [list(s) for s in sorted(armed_sets)], **summary,
           "off_total": sum(v["off"] for v in tot.values()), "silent_total": sum(v["silent"] for v in tot.values()),
           "acts_total": sum(v["acts"] for v in tot.values()), "per_cause": tot, "crashes": crashes,
           "reach_episodes": {b: {c: len(v) for c, v in d.items()} for b, d in reach.items()}, "reach": reach, "per_episode": per_ep}
    Path(a.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("episodes", "armed_sets", "malformed", "unarmed_acts", "channel_values",
                                          "crash_row_gate_passes", "arming_bad", "missing_streams", "off_total",
                                          "silent_total", "acts_total")}))
    print("crashes", len(crashes), [(c["body"], c["group"], c["episode"], c["steps"]) for c in crashes])
    print("reach", json.dumps(res["reach_episodes"]))


if __name__ == "__main__":
    main()
