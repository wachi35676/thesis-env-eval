"""Coach acceptance on pristine games: PROTOCOL section 4 common rows, as fixed in
``ufa/coach/acceptance_rules.json`` (hashed before any number is read).

    python -m ufa.coach.acceptance run --game openarena --out D:/fps-slr/pilot/acceptance
    python -m ufa.coach.acceptance batch --games openarena red_eclipse ... --out D:/fps-slr/pilot/acceptance
    python -m ufa.coach.acceptance report --out D:/fps-slr/pilot/acceptance --md docs/fps-expansion/pilot/COACH-ACCEPTANCE.md

``run`` writes ``<out>/<game>/episodes.json`` (one record per episode and arm, resumable:
episodes already on disk are not rerun) and ``<out>/<game>/traces/coach_g<group>_e<k>.jsonl.gz``
(the coach's per-step trace). ``evaluate`` is a pure function of the episode records
and the rules, so the verdict can be recomputed from the files at any time.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from ..aim import AimMacro
from ..bugs.stream import safe_filename, safe_path
from ..contract import wrap_deg
from .coach import COACH_VERSION, GenericCoach, RandomBody, coach_fingerprint

HERE = Path(__file__).resolve().parent
RULES_PATH = HERE / "acceptance_rules.json"
REPO = HERE.parents[1]


def rules_hash(path: Path = RULES_PATH) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_rules(path: Path = RULES_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


# ======================================================================= per step metrics

def contact_actors(obs: Mapping[str, Any], pool_key: str = "actors") -> list[dict[str, Any]]:
    pool = obs.get(pool_key) or []
    return [a for a in pool if isinstance(a, dict) and a.get("pos") is not None and a.get("alive") is True
            and a.get("los") is True and a.get("hostile") is not False]


def aim_error_deg(obs: Mapping[str, Any], geo: AimMacro) -> float | None:
    """Angle from the view to the nearest contact actor's aim point (authoritative actors)."""
    o = {k: v for k, v in obs.items() if k != "perceived"}
    tgt = geo.select(o)
    if tgt is None:
        return None
    s = obs["self"]
    return math.hypot(wrap_deg(tgt["yaw_deg"] - float(s["yaw_deg"])), tgt["pitch_deg"] - float(s["pitch_deg"]))


class EpisodeMeter:
    """Accumulates the section 4 quantities for one episode."""

    def __init__(self, geo: AimMacro, units_per_m: float, cell_m: float = 4.0) -> None:
        self.geo, self.upm, self.cell_m = geo, units_per_m, cell_m
        self.n = dict(steps=0, alive_steps=0, contact=0, fire_contact=0, nocontact=0, fire_nocontact=0,
                      pcontact=0, fire_pcontact=0, aim20=0, aim_measured=0, kills=0, deaths=0,
                      death_events=0, hits=0, damage_dealt=0.0, fire_steps=0, friendly_kills=0)
        self.cells: set[tuple[int, int]] = set()
        self.prev_alive: bool | None = None

    def before(self, obs: Mapping[str, Any], applied_fire: int) -> None:
        """Account the step whose acting observation is ``obs`` and whose applied fire is given."""
        s = obs.get("self") or {}
        self.n["steps"] += 1
        self.n["fire_steps"] += applied_fire
        if s.get("alive") is False:
            return
        self.n["alive_steps"] += 1
        p = s.get("pos")
        c = self.cell_m * self.upm
        self.cells.add((math.floor(p[0] / c), math.floor(p[1] / c)))
        if contact_actors(obs):
            self.n["contact"] += 1
            self.n["fire_contact"] += applied_fire
            err = aim_error_deg(obs, self.geo)
            if err is not None:
                self.n["aim_measured"] += 1
                self.n["aim20"] += int(err <= 20.0)
        else:
            self.n["nocontact"] += 1
            self.n["fire_nocontact"] += applied_fire
        if obs.get("perceived") is not None and contact_actors(obs, "perceived"):
            self.n["pcontact"] += 1
            self.n["fire_pcontact"] += applied_fire

    def after(self, obs: Mapping[str, Any]) -> None:
        """Account the events and the alive transition of the observation a step produced."""
        alive = (obs.get("self") or {}).get("alive")
        if self.prev_alive is True and alive is False:
            self.n["deaths"] += 1
        self.prev_alive = alive
        for e in obs.get("events") or []:
            t = e.get("type")
            if t == "kill" and e.get("source") == "self":
                if isinstance(e.get("detail"), dict) and e["detail"].get("friendly"):
                    self.n["friendly_kills"] += 1
                else:
                    self.n["kills"] += 1
            elif t == "death":
                self.n["death_events"] += 1
            elif t == "hit" and e.get("source") == "self":
                self.n["hits"] += 1
            elif t == "damage_dealt" and e.get("source") == "self":
                self.n["damage_dealt"] += float(e.get("amount") or 0.0)

    def result(self) -> dict[str, Any]:
        return {**self.n, "coverage_cells": len(self.cells)}


# ======================================================================= running

def make_body(arm: str, caps: Mapping[str, Any], seed: int) -> Any:
    if arm == "coach":
        return GenericCoach(caps, seed=seed, keep_trace=True)
    if arm == "random":
        return RandomBody(caps, seed=seed)
    raise ValueError(arm)


def run_episode(layer: Any, body: Any, ep_seed: int, max_steps: int, geo: AimMacro,
                units_per_m: float, trace_path: Path | None = None) -> dict[str, Any]:
    t0 = time.time()
    body.reset(ep_seed)
    obs = layer.reset(ep_seed)
    meter = EpisodeMeter(geo, units_per_m)
    meter.prev_alive = (obs.get("self") or {}).get("alive")
    rules: dict[str, int] = {}
    done_reason = None
    tf = gzip.open(safe_path(trace_path), "wt", encoding="utf-8") if trace_path else None
    try:
        for _ in range(max_steps):
            act = body(obs)
            nobs, _ = layer.step(act)
            applied = getattr(layer, "last_applied", None) or act
            meter.before(obs, int(applied.fire))
            meter.after(nobs)
            if tf is not None and getattr(body, "last_trace", None):
                tr = dict(body.last_trace)
                tr["applied"] = applied.to_dict()
                tf.write(json.dumps(tr, default=str) + "\n")
                body.trace.clear()
            r = getattr(body, "last_trace", {}).get("rule")
            if r:
                rules[r] = rules.get(r, 0) + 1
            obs = nobs
            ep = obs.get("episode") or {}
            if ep.get("done"):
                done_reason = ep.get("reason") or "done"
                break
    finally:
        if tf is not None:
            tf.close()
    res = meter.result()
    res.update(ep_seed=ep_seed, done_reason=done_reason, wall_s=round(time.time() - t0, 2),
               rules_fired=rules, humanlike=dict(getattr(layer, "counters", {}) or {}),
               drops=dict(getattr(body, "drops", {}) or {}))
    return res


def run_game(game: str, out_root: Path, rules: Mapping[str, Any], log: Callable[[str], None] = print,
             arms: tuple[str, ...] = ("coach", "random")) -> Path:
    """Resumable: an (arm, group, episode) already recorded is not rerun."""
    from ..humanlike import HumanLikeLayer
    from ..pilot.memcheck import wait_for_memory
    from ..registry import load_adapter_class

    d = rules["design"]
    out = out_root / game
    (out / "traces").mkdir(parents=True, exist_ok=True)
    path = out / "episodes.json"
    rec = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "game": game, "rules_sha256": rules_hash(), "coach_sha256": coach_fingerprint(),
        "coach_version": COACH_VERSION, "episodes": []}
    if rec["rules_sha256"] != rules_hash() or rec["coach_sha256"] != coach_fingerprint():
        raise SystemExit(f"{path}: rules or coach changed since this record began; start a new out dir")
    done = {(e["arm"], e["group"], e["episode"]) for e in rec["episodes"]}
    cls = load_adapter_class(str(REPO / "ufa" / "adapters" / game / "adapter.py"))
    for arm in arms:
        todo = [(g, k) for g in d["seed_groups"] for k in range(d["episodes_per_group"])
                if (arm, g, k) not in done]
        if not todo:
            continue
        mem = wait_for_memory(log=log)
        log(f"[{game}/{arm}] memory gate {mem}")
        if not mem["passed"]:
            raise SystemExit(f"memory gate failed before launching {game}: {mem}")
        layer = HumanLikeLayer(cls(), aim_seed=d["launch_seed"])
        t_launch = time.time()
        try:
            layer.launch(d["launch_seed"], {})
            caps = layer.capabilities()
            upm = caps.get("units_per_m")
            upm = float(upm) if isinstance(upm, (int, float)) and upm > 0 else 1.0
            geo = AimMacro().configure(caps)
            rec.setdefault("launches", []).append({"arm": arm, "wall_s": round(time.time() - t_launch, 1),
                                                   "memory": mem, "units_per_m": upm,
                                                   "humanlike_active": layer.supported,
                                                   "humanlike_reason": layer.reason})
            for g, k in todo:
                ep_seed = g * 10 + k
                body = make_body(arm, caps, ep_seed)
                tp = out / "traces" / (safe_filename(f"{arm}_g{g}_e{k}") + ".jsonl.gz") if arm == "coach" else None
                r = run_episode(layer, body, ep_seed, d["max_steps"], geo, upm, tp)
                r.update(arm=arm, group=g, episode=k)
                rec["episodes"].append(r)
                path.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
                log(f"[{game}/{arm}] g{g} e{k} steps={r['steps']} kills={r['kills']} deaths={r['deaths']} "
                    f"contact={r['contact']} fireC={r['fire_contact']} cov={r['coverage_cells']} "
                    f"done={r['done_reason']} {r['wall_s']}s")
        finally:
            try:
                layer.close()
            except Exception as e:                      # close never raises by contract
                log(f"close error {e!r}")
    rec["evaluation"] = evaluate(rec["episodes"], rules)
    path.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    return path


# ======================================================================= evaluation (pure)

def sign_test_p(wins: int, losses: int) -> float:
    """One sided exact sign test: P(X >= wins) for X ~ Bin(wins + losses, 1/2)."""
    n = wins + losses
    if n == 0:
        return 1.0
    return sum(math.comb(n, i) for i in range(wins, n + 1)) / 2 ** n


def group_values(eps: list[dict[str, Any]], arm: str, groups: list[int]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for g in groups:
        es = [e for e in eps if e["arm"] == arm and e["group"] == g]
        if not es:
            continue
        S = {k: sum(e[k] for e in es) for k in ("contact", "fire_contact", "nocontact", "fire_nocontact",
                                                 "pcontact", "fire_pcontact", "aim20", "aim_measured",
                                                 "kills", "deaths")}
        fgl = S["fire_contact"] / S["contact"] if S["contact"] else None
        fnl = S["fire_nocontact"] / S["nocontact"] if S["nocontact"] else 0.0
        out[g] = {
            "episodes": len(es),
            "contact_steps": S["contact"],
            "fire_given_los": fgl,
            "fire_without_los": fnl,
            "discrimination_D": None if fgl is None else fgl - fnl,
            "fire_given_perceived": S["fire_pcontact"] / S["pcontact"] if S["pcontact"] else None,
            "perceived_contact_steps": S["pcontact"],
            "aim_within_20": S["aim20"] / S["aim_measured"] if S["aim_measured"] else None,
            "kills": S["kills"], "deaths": S["deaths"],
            "kills_per_episode": S["kills"] / len(es),
            "kd": (S["kills"] / S["deaths"]) if S["deaths"] else (math.inf if S["kills"] else None),
            "kd_test_statistic": S["kills"] / max(S["deaths"], 1),
            "coverage": sum(e["coverage_cells"] for e in es) / len(es),
        }
    return out


def _mean(vals: list[float | None]) -> float | None:
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def evaluate(eps: list[dict[str, Any]], rules: Mapping[str, Any]) -> dict[str, Any]:
    d, th = rules["design"], rules["thresholds"]
    groups = list(d["seed_groups"])
    gv = {arm: group_values(eps, arm, groups) for arm in ("coach", "random")}
    C, R = gv["coach"], gv["random"]
    rows: dict[str, Any] = {}

    def row(name: str, key: str) -> None:
        val = _mean([C[g][key] for g in C])
        rval = _mean([R[g][key] for g in R]) if R else None
        t = th[name]["value"]
        rows[name] = {"coach": val, "random": rval, "threshold": f">= {t}",
                      "per_group": {g: C[g][key] for g in C},
                      "status": "UNDETERMINED" if val is None else ("PASS" if val >= t else "FAIL")}

    row("fire_given_los", "fire_given_los")
    row("discrimination_D", "discrimination_D")
    row("aim_within_20", "aim_within_20")
    kpe = _mean([C[g]["kills_per_episode"] for g in C])
    with_kill = sum(1 for g in C if C[g]["kills"] >= 1)
    need = th["kills_per_episode"]["and_groups_with_a_kill_at_least"]
    rows["kills_per_episode"] = {"coach": kpe, "random": _mean([R[g]["kills_per_episode"] for g in R]),
                                 "groups_with_a_kill": with_kill, "threshold": f">= 0.5 and >= {need} of 6 groups",
                                 "per_group": {g: C[g]["kills_per_episode"] for g in C},
                                 "status": "PASS" if (kpe is not None and kpe >= th["kills_per_episode"]["value"]
                                                      and with_kill >= need) else "FAIL"}
    kd_ok = sum(1 for g in C if C[g]["kd"] is not None and C[g]["kd"] >= 1.0)
    rows["kd_ge_1_groups"] = {"coach": kd_ok, "random": sum(1 for g in R if R[g]["kd"] is not None and R[g]["kd"] >= 1.0),
                              "threshold": f">= {th['kd_ge_1_groups']['value']} of 6 groups",
                              "per_group": {g: (None if C[g]["kd"] is None else
                                                ("inf" if C[g]["kd"] == math.inf else C[g]["kd"])) for g in C},
                              "status": "PASS" if kd_ok >= th["kd_ge_1_groups"]["value"] else "FAIL"}
    cc, rc = _mean([C[g]["coverage"] for g in C]), _mean([R[g]["coverage"] for g in R])
    ratio = (cc / rc) if (cc is not None and rc) else None
    rows["coverage_ratio_vs_random"] = {"coach": cc, "random": rc, "ratio": ratio,
                                        "threshold": ">= 2.0 x random (60 percent grid alternative N/A)",
                                        "status": "UNDETERMINED" if ratio is None else
                                        ("PASS" if ratio >= th["coverage_ratio_vs_random"]["value"] else "FAIL")}
    tests = {}
    for key in th["coach_gt_random"]["on"]:
        k2 = "coverage" if key == "coverage" else key
        w = l = ties = 0
        for g in groups:
            a = C.get(g, {}).get(k2)
            b = R.get(g, {}).get(k2)
            if a is None or b is None:
                continue
            if a > b:
                w += 1
            elif a < b:
                l += 1
            else:
                ties += 1
        p = sign_test_p(w, l)
        tests[key] = {"wins": w, "losses": l, "ties": ties, "p": p, "status": "PASS" if p < 0.05 else "FAIL"}
    rows["coach_gt_random"] = {"tests": tests,
                               "status": "PASS" if all(t["status"] == "PASS" for t in tests.values()) else "FAIL"}
    failing = [k for k, v in rows.items() if v["status"] != "PASS"]
    complete = all(len(gv[a]) == len(groups) for a in ("coach", "random"))
    return {"rules_sha256": rules_hash(), "complete": complete, "rows": rows,
            "per_group": {a: {str(g): v for g, v in gv[a].items()} for a in gv},
            "descriptive": {"fire_given_perceived_coach": _mean([C[g]["fire_given_perceived"] for g in C]),
                            "fire_given_perceived_random": _mean([R[g]["fire_given_perceived"] for g in R])},
            "failing_rows": failing,
            "verdict": ("ACCEPTED" if not failing else "NOT ACCEPTED, failing rows disclosed") if complete
            else "INCOMPLETE"}


# ======================================================================= report

def _f(x: Any, nd: int = 3) -> str:
    if x is None:
        return "n/a"
    if isinstance(x, float):
        return "inf" if x == math.inf else f"{x:.{nd}f}"
    return str(x)


def report(out_root: Path, games: list[str]) -> str:
    lines = []
    for g in games:
        p = out_root / g / "episodes.json"
        if not p.exists():
            lines.append(f"### {g}\n\nNot measured yet.\n")
            continue
        rec = json.loads(p.read_text(encoding="utf-8"))
        ev = rec.get("evaluation") or evaluate(rec["episodes"], load_rules())
        rows = ev["rows"]
        lines.append(f"### {g}\n")
        lines.append(f"Verdict: **{ev['verdict']}**. Episodes recorded: {len(rec['episodes'])}. "
                     f"Rules sha256 `{rec['rules_sha256'][:12]}`, coach sha256 `{rec['coach_sha256'][:12]}`.\n")
        lines.append("| row | coach | random | bar | status |\n|---|---|---|---|---|")
        for k in ("fire_given_los", "discrimination_D", "aim_within_20"):
            r = rows[k]
            lines.append(f"| {k} | {_f(r['coach'])} | {_f(r['random'])} | {r['threshold']} | {r['status']} |")
        r = rows["kills_per_episode"]
        lines.append(f"| kills_per_episode (groups with a kill) | {_f(r['coach'])} ({r['groups_with_a_kill']}) | "
                     f"{_f(r['random'])} | {r['threshold']} | {r['status']} |")
        r = rows["kd_ge_1_groups"]
        lines.append(f"| groups with K/D >= 1 | {r['coach']} | {r['random']} | {r['threshold']} | {r['status']} |")
        r = rows["coverage_ratio_vs_random"]
        lines.append(f"| coverage cells per episode (ratio) | {_f(r['coach'], 1)} ({_f(r['ratio'], 2)}) | "
                     f"{_f(r['random'], 1)} | {r['threshold']} | {r['status']} |")
        for k, t in rows["coach_gt_random"]["tests"].items():
            lines.append(f"| coach > random, {k} | {t['wins']} wins, {t['losses']} losses, {t['ties']} ties | | "
                         f"p < 0.05 | p = {t['p']:.4f} {t['status']} |")
        lines.append(f"\nDescriptive, not a registered row: fire given a PERCEIVED enemy, coach "
                     f"{_f(ev['descriptive']['fire_given_perceived_coach'])}, random "
                     f"{_f(ev['descriptive']['fire_given_perceived_random'])}.\n")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.coach.acceptance")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--game", required=True)
    r.add_argument("--out", required=True)
    b = sub.add_parser("batch")
    b.add_argument("--games", nargs="+", required=True)
    b.add_argument("--out", required=True)
    rp = sub.add_parser("report")
    rp.add_argument("--games", nargs="+", required=True)
    rp.add_argument("--out", required=True)
    h = sub.add_parser("hash")
    a = ap.parse_args(argv)
    if a.cmd == "hash":
        print(json.dumps({"rules": str(RULES_PATH), "rules_sha256": rules_hash(),
                          "coach_sha256": coach_fingerprint()}, indent=1))
        return 0
    out = Path(a.out)
    rules = load_rules()

    def log(msg: str) -> None:
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    if a.cmd == "run":
        run_game(a.game, out, rules, log)
    elif a.cmd == "batch":
        for g in a.games:                         # one game at a time (memory rule)
            try:
                run_game(g, out, rules, log)
            except BaseException as e:            # record and continue with the next game
                log(f"[{g}] FAILED {type(e).__name__}: {e}")
                (out / g).mkdir(parents=True, exist_ok=True)
                (out / g / "error.txt").write_text(f"{time.ctime()} {type(e).__name__}: {e}\n", encoding="utf-8")
    else:
        print(report(out, a.games))
    return 0


if __name__ == "__main__":
    sys.exit(main())
