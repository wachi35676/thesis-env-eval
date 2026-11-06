"""Verification legs and the proofs computed from them (INJECTION-PLAN.md 1.6 and 4.3,
Stage 3 PROTOCOL 1.4 to 1.6).

Legs (each cell = one launch of one build with one armed list and one body, its
episodes reduced to rows by ``attribution.evaluate_episode`` and cached, so a killed job
resumes):

  pristine   patched build, NOTHING armed, every body       -> clean suite (proof 3),
             gate rates for the class confirmation, the perception baseline
  armed      patched build, ALL causes armed                -> agent share, discoveries,
             masking, perception band, non-foreclosing denominator
  only       patched build, armed = {k}, for every k        -> k-only gate placement,
             cross-trigger k -> j
  minus      patched build, armed = B minus {k}             -> defect exclusivity,
             non-foreclosing ratio
  sabotage   per cause, its NON-injection route with the cause DISARMED
             (route "patch": sabotage build with the sabotage id armed; "config": the
             patched build launched with extra config; "callable": a per-step hook)

Separate, ``disarmed_replay``: proof 2, the ``ufa.replay`` combat policy on the
hook-only build and on the patched build with nothing armed, a fresh launch per seed,
compared step for step (plus a hook-only repeat as the determinism baseline).

Proofs are pure functions of the cached rows (``report``).

Standard library only.
"""
from __future__ import annotations

import json
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .attribution import agent_share, evaluate_episode, firings_of, gate_rate
from .policies import load_factory
from .runner import Cache, Runner
from .spec import ArmedSet, resolve_callable
from .stream import safe_filename, save_stream

LEGS = ("pristine", "armed", "only", "minus", "sabotage")


class Legs:
    def __init__(self, aset: ArmedSet, runner: Runner, out_dir: str | Path, *,
                 save_streams: bool = False, log: Callable[[str], None] | None = None) -> None:
        self.aset, self.runner = aset, runner
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.save_streams = save_streams
        self.log = log or (lambda m: None)

    def cache(self, leg: str) -> Cache:
        return Cache(self.out / f"cache_{leg}.jsonl")

    def _error(self, rec: Mapping[str, Any]) -> None:
        with (self.out / "errors.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(dict(rec), default=str) + "\n")

    def cell(self, leg: str, config: str, build: str, armed: list[str], body: str, factory: Any,
             group: int, episodes: int, *, steps: int | None = None, hook: Any = None,
             extra_config: Mapping[str, Any] | None = None, causes: Iterable[Any] | None = None) -> list[dict]:
        cache = self.cache(leg)
        keys = [Cache.key(leg, config, body, group, e) for e in range(episodes)]
        if all(cache.has(k) for k in keys):
            return [cache.get(k) for k in keys]          # type: ignore[misc]
        rows: list[dict] = []

        def on_ep(s: Any) -> None:
            e = s.meta["episode"]
            row = evaluate_episode(self.aset, s, causes)
            row.update(leg=leg, config=config, build=build, armed=list(armed), body=body, group=int(group),
                       episode=e, seed=s.meta["seed"], wall_s=s.meta.get("wall_s"),
                       obs_problems=s.meta.get("obs_problems"),
                       final_sig=s.meta["sig_hashes"][-1] if s.meta.get("sig_hashes") else None)
            if self.save_streams:
                row["stream"] = str(save_stream(self.out / "streams" / (safe_filename(f"{leg}_{config}_{body}_g{group}_e{e}") + ".jsonl.gz"), s))
            cache.put(Cache.key(leg, config, body, group, e), row)
            rows.append(row)
        t0 = time.monotonic()
        try:
            self.runner.run_group(build, armed, factory, group, episodes, steps=steps, label=f"{leg}/{config}/{body}",
                                  on_episode=on_ep, hook=hook, extra_config=extra_config)
        except Exception as e:
            self._error({"leg": leg, "config": config, "body": body, "group": group, "armed": armed,
                         "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc(limit=5),
                         "after_s": round(time.monotonic() - t0, 1), "episodes_done": len(rows)})
            self.log(f"ERROR {leg}/{config}/{body}/g{group}: {e}")
        return rows

    # ----------------------------------------------------------- the legs
    def pristine(self, bodies: Mapping[str, Any], groups: Iterable[int], episodes: int, steps: int | None = None):
        return [r for b, f in bodies.items() for g in groups
                for r in self.cell("pristine", "pristine", "patched", [], b, f, g, episodes, steps=steps)]

    def armed(self, bodies: Mapping[str, Any], groups: Iterable[int], episodes: int, steps: int | None = None):
        B = self.aset.ids()
        return [r for b, f in bodies.items() for g in groups
                for r in self.cell("armed", "armed", "patched", B, b, f, g, episodes, steps=steps)]

    def only(self, bodies: Mapping[str, Any], groups: Iterable[int], steps: int | None = None,
             ids: Iterable[str] | None = None):
        out = []
        for k in (ids or self.aset.ids()):
            for b, f in bodies.items():
                for g in groups:
                    out += self.cell("only", "only_" + k, "patched", [k], b, f, g, 1, steps=steps)
        return out

    def minus(self, bodies: Mapping[str, Any], groups: Iterable[int], steps: int | None = None,
              ids: Iterable[str] | None = None):
        B = self.aset.ids()
        out = []
        for k in (ids or B):
            for b, f in bodies.items():
                for g in groups:
                    out += self.cell("minus", "minus_" + k, "patched", [x for x in B if x != k], b, f, g, 1,
                                     steps=steps)
        return out

    def sabotage(self, body: str, factory: Any, groups: Iterable[int], steps: int | None = None,
                 ids: Iterable[str] | None = None):
        out = []
        for c in self.aset.causes:
            if ids is not None and c.id not in set(ids):
                continue
            sab = c.sabotage
            if not sab:
                continue
            route = sab.get("route")
            st = sab.get("steps", steps)
            fac = load_factory(sab["policy"]) if sab.get("policy") else factory
            bname = sab.get("policy", body)
            for g in sab.get("groups", list(groups)):
                if route == "patch":
                    out += self.cell("sabotage", "sab_" + c.id, "sabotage", [str(sab["id"])], bname, fac, g, 1,
                                     steps=st)
                elif route == "config":
                    out += self.cell("sabotage", "sab_" + c.id, "patched", [], bname, fac, g, 1, steps=st,
                                     extra_config=sab.get("config"))
                elif route == "callable":
                    hook = resolve_callable(sab["fn"])
                    out += self.cell("sabotage", "sab_" + c.id, "patched", [], bname, fac, g, 1, steps=st,
                                     hook=hook, extra_config=sab.get("config"))
        return out

    def rows(self, leg: str) -> list[dict]:
        return list(self.cache(leg).rows.values())


# ================================================================== proof 2

def disarmed_replay(aset: ArmedSet, runner: Runner, seeds: Iterable[int] = (1, 2, 3), steps: int = 600,
                    policy: str = "replay_v5", baseline: bool = True) -> dict[str, Any]:
    """Hook-only build vs patched build with nothing armed, the combat replay policy, a
    fresh launch per seed and build, compared step for step on the ``ufa.replay``
    signature hash and on the stricter event hash. With ``baseline`` the hook-only
    build is also run twice, so a game that is not deterministic across launches is
    reported as such instead of as a guard defect."""
    fac = load_factory(policy)
    out: dict[str, Any] = {"proof": "disarmed_replay_hash", "policy": policy, "steps": steps, "seeds": {},
                           "pass": False}

    def run(build: str, seed: int):
        ad, res, caps = runner.launch(build, [], seed)
        try:
            return runner.episode(ad, res, caps, fac(caps), seed, steps)
        finally:
            ad.close()

    def cmp(a, b) -> dict[str, Any]:
        r: dict[str, Any] = {}
        for key in ("sig_hashes", "event_hashes"):
            x, y = a.meta[key], b.meta[key]
            div = next((i for i, (p, q) in enumerate(zip(x, y)) if p != q), None)
            if div is None and len(x) != len(y):
                div = min(len(x), len(y))
            r[key] = {"identical": div is None, "first_divergence_step": div, "len": [len(x), len(y)]}
        r["identical"] = all(v["identical"] for v in r.values() if isinstance(v, dict))
        return r

    all_ok, base_ok = True, True
    for sd in seeds:
        rec: dict[str, Any] = {}
        try:
            h = run("hook_only", sd)
            p = run("patched", sd)
            rec["hook_vs_patched"] = cmp(h, p)
            rec["steps_run"] = [h.meta["steps_run"], p.meta["steps_run"]]
            rec["combat_events"] = sum(1 for r in p.records for e in r["obs"].get("events") or []
                                       if e.get("source") == "self" and e.get("type") in ("hit", "damage_dealt"))
            all_ok &= rec["hook_vs_patched"]["identical"]
            if baseline:
                h2 = run("hook_only", sd)
                rec["hook_vs_hook"] = cmp(h, h2)
                base_ok &= rec["hook_vs_hook"]["identical"]
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {e}"
            all_ok = False
        out["seeds"][str(sd)] = rec
    out["baseline_deterministic"] = base_ok if baseline else None
    out["pass"] = bool(all_ok)
    if not all_ok and baseline and not base_ok:
        out["note"] = ("the hook-only build is not deterministic across launches, so this hash proof "
                       "cannot be made; use the game's disclosed equivalence check instead (INJECTION-PLAN 1.6)")
    return out


# ================================================================== proofs from rows

def clean_suite(rows: list[dict], ids: list[str]) -> dict[str, Any]:
    per = {cid: firings_of(rows, cid) for cid in ids}
    errs = sorted({k for r in rows for k in (r.get("errors") or {}) if not k.endswith("#trace")})
    bad_obs = sum(1 for r in rows if r.get("obs_problems"))
    return {"proof": "clean_suite", "episodes": len(rows), "bodies": sorted({r["body"] for r in rows}),
            "firings": per, "errors": errs, "episodes_with_obs_problems": bad_obs,
            "pass": bool(rows) and all(v == 0 for v in per.values()) and not errs}


def sabotage_report(rows: list[dict], aset: ArmedSet) -> dict[str, Any]:
    per = {}
    for c in aset.causes:
        rs = [r for r in rows if r.get("config") == "sab_" + c.id]
        if not c.sabotage:
            per[c.id] = {"route": None, "fired": None, "pass": False, "note": "no sabotage route"}
            continue
        n = firings_of(rs, c.id)
        others = {j: firings_of(rs, j) for j in aset.ids() if j != c.id and firings_of(rs, j)}
        per[c.id] = {"route": c.sabotage.get("route"), "runs": len(rs), "fired": n, "others_fired": others,
                     "pass": n > 0}
    return {"proof": "sabotage", "per_cause": per, "pass": all(v["pass"] for v in per.values())}


def placement_report(only_rows: list[dict], aset: ArmedSet) -> dict[str, Any]:
    per = {}
    for c in aset.causes:
        rs = [r for r in only_rows if r.get("config") == "only_" + c.id]
        fires = firings_of(rs, c.id)
        viol = sum(int(r.get("violations", {}).get(c.id, 0)) for r in rs)
        per[c.id] = {"runs": len(rs), "firings": fires, "violations": viol,
                     "pass": len(rs) > 0 and viol == 0,
                     "after_gate_frac": (1.0 - viol / fires) if fires else None}
    return {"proof": "k_only_gate_placement", "per_cause": per,
            "pass": all(v["pass"] for v in per.values())}


def crosstrigger_report(only_rows: list[dict], minus_rows: list[dict], armed_rows: list[dict],
                        aset: ArmedSet) -> dict[str, Any]:
    ids = aset.ids()
    matrix: dict[str, dict[str, int]] = {}
    exclusive_fail, masked = [], []
    for k in ids:
        rs = [r for r in only_rows if r.get("config") == "only_" + k]
        matrix[k] = {j: firings_of(rs, j) for j in ids if j != k and firings_of(rs, j)}
        mk = [r for r in minus_rows if r.get("config") == "minus_" + k]
        if mk and firings_of(mk, k) > 0:
            exclusive_fail.append(k)
        if rs and armed_rows and firings_of(rs, k) > 0 and firings_of(armed_rows, k) == 0:
            masked.append(k)
    cross = sorted({j for k in matrix for j in matrix[k]})
    return {"matrix": matrix, "cross_triggered": cross, "not_defect_exclusive": exclusive_fail,
            "masked": masked, "measured": {"only": bool(only_rows), "minus": bool(minus_rows),
                                           "armed": bool(armed_rows)}}


def crosstrigger_markdown(ct: Mapping[str, Any], ids: list[str]) -> str:
    lines = ["| k \\ j | " + " | ".join(ids) + " | not exclusive | masked |",
             "|---|" + "---|" * (len(ids) + 2)]
    for k in ids:
        cells = ["." if j == k else str(ct["matrix"].get(k, {}).get(j, 0)) for j in ids]
        lines.append(f"| {k} | " + " | ".join(cells) + f" | {'yes' if k in ct['not_defect_exclusive'] else ''} | "
                     f"{'yes' if k in ct['masked'] else ''} |")
    return "\n".join(lines) + "\n"


def foreclosing_report(minus_rows: list[dict], armed_rows: list[dict], aset: ArmedSet,
                       gated: Iterable[str] | None = None) -> dict[str, Any]:
    """PROTOCOL 1.6: gatepass_j(all minus k) / gatepass_j(armed-all) <= 2 for every k != j.

    The two legs are compared on the same bodies only: a body present in one leg and
    absent from the other (for example a pilot run on the armed leg but not on the minus
    leg) would compare different populations and report false violations. Rows of such
    bodies are excluded from both sides and the output records which bodies were compared
    and which were excluded (2026-11-06)."""
    gated = list(gated or [c.id for c in aset.causes if c.cls != "A"])
    mb = {r.get("body") for r in minus_rows}
    ab = {r.get("body") for r in armed_rows}
    common = mb & ab
    excluded = {"minus_only": sorted(map(str, mb - ab)), "armed_only": sorted(map(str, ab - mb))}
    minus_rows = [r for r in minus_rows if r.get("body") in common]
    armed_rows = [r for r in armed_rows if r.get("body") in common]
    bad = []
    for k in aset.ids():
        mk = [r for r in minus_rows if r.get("config") == "minus_" + k]
        if not mk:
            continue
        for j in gated:
            if j == k:
                continue
            num_, den = gate_rate(mk, j), gate_rate(armed_rows, j)
            if num_ is None or den is None:
                continue
            if den == 0:
                if num_ > 0:
                    bad.append({"k": k, "j": j, "minus": num_, "armed": den, "ratio": None})
            elif num_ / den > 2.0:
                bad.append({"k": k, "j": j, "minus": num_, "armed": den, "ratio": round(num_ / den, 3)})
    return {"rule": "ratio <= 2", "violations": bad, "bodies_compared": sorted(map(str, common)),
            "bodies_excluded": excluded, "pass": not bad and bool(common)}


def perception_report(pristine: list[dict], armed: list[dict], body: str = "random") -> dict[str, Any]:
    """PROTOCOL 1.6: under armed-all vs pristine, for the random body, LOS fraction,
    finite-observation fraction and median survival each within 20 % of pristine."""
    out: dict[str, Any] = {"body": body}
    ok = True
    for key in ("los_frac", "finite_frac", "median_life_steps"):
        a = [r[key] for r in pristine if r.get("body") == body and key in r]
        b = [r[key] for r in armed if r.get("body") == body and key in r]
        if not a or not b:
            out[key] = None
            ok = False
            continue
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        within = (abs(mb - ma) <= 0.2 * ma) if ma else (mb == 0)
        out[key] = {"pristine": round(ma, 5), "armed": round(mb, 5), "within_20pct": within}
        ok &= within
    out["pass"] = ok
    return out


def report(legs: Legs) -> dict[str, Any]:
    aset = legs.aset
    ids = aset.ids()
    P, A, O, M, S = (legs.rows(x) for x in LEGS)
    gated = [c.id for c in aset.causes if c.cls != "A"]
    rep: dict[str, Any] = {"game": aset.game, "causes": ids,
                           "classes": {c.id: c.cls for c in aset.causes},
                           "rows": {x: len(legs.rows(x)) for x in LEGS}}
    rep["clean_suite"] = clean_suite(P, ids) if P else {"pass": False, "note": "pristine leg not run"}
    rep["sabotage"] = sabotage_report(S, aset) if S else {"pass": False, "note": "sabotage leg not run"}
    rep["gate_placement"] = placement_report(O, aset) if O else {"pass": False, "note": "only leg not run"}
    rep["crosstrigger"] = crosstrigger_report(O, M, A, aset)
    rep["agent_share"] = {"gated": agent_share(A, gated), "all": agent_share(A, ids)} if A else None
    rep["foreclosing"] = foreclosing_report(M, A, aset) if (M and A) else None
    rep["perception"] = perception_report(P, A) if (P and A) else None
    errs = legs.out / "errors.jsonl"
    rep["cell_errors"] = len(errs.read_text(encoding="utf-8").splitlines()) if errs.exists() else 0
    return rep
