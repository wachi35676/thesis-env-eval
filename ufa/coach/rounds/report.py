"""The round report (ROUNDS-REGISTRATION.md section 11). Reads stored records only. Not pinned.

Moved out of ``driver.py`` (review P1-13) so that the report can be completed during a round
without touching a pinned file. It starts no game, plays nothing and writes only the report file.
It checks the pins first and prints the pin sheet hash and its commit in the header.

    python -m ufa.coach.rounds.report --round 0
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from pathlib import Path
from typing import Any, Mapping

from . import driver as D
from . import hashing as H
from . import diagnostics as G
from . import judged as J
from .games import GAMES, HELD_OUT, PARKED

ROWS = ("fire_given_los", "discrimination_D", "aim_within_20", "kills_per_episode", "kd_ge_1_groups")
BARS = {"fire_given_los": 0.2, "discrimination_D": 0.2, "aim_within_20": 0.5, "kills_per_episode": 0.5}


def _f(x: Any, nd: int = 3) -> str:
    if x is None:
        return "n/a"
    if isinstance(x, float):
        return "inf" if x == math.inf else f"{x:.{nd}f}"
    return str(x)


def load_predictions(rnd: int, sheet: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Section 26, P1-3. With a pin sheet the predictions are read from the git blob the sheet pins, never
    from the file on disk. ``_changed_after_naming`` says when the file on disk differs."""
    p = D.predictions_path(rnd)
    rec = (sheet or {}).get("prediction_of_record") or {}
    if rec.get("git_blob"):
        r = D.git("cat-file", "-p", rec["git_blob"])
        if r.returncode != 0:
            return {"_error": f"the pinned prediction blob {rec['git_blob']} cannot be read"}
        out = json.loads(r.stdout)
        disk = (D.text_hashes(p) or {}).get("lf")
        out["_changed_after_naming"] = disk != rec.get("lf_sha256")
        return out
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- companion readings (section 11 item 5)
def companions(game_dir: Path, rec: Mapping[str, Any]) -> dict[str, Any]:
    """Readings computed from the stored streams, never in place of a registered row. Fire counted as
    shots (weapon_fired events per applied fire step) and coverage per life (cells per life)."""
    out: dict[str, dict[str, Any]] = {}
    for b in ("coach", "random"):
        fire_steps = shots = lives = 0
        cells_per_life: list[int] = []
        for e in rec["episodes"]:
            if e["arm"] != b:
                continue
            p = game_dir / e["stream"]
            if not p.exists():
                continue
            upm = 1.0
            cells: set = set()
            prev_alive = None
            with gzip.open(p, "rt", encoding="utf-8") as f:
                for i, line in enumerate(f):
                    r = json.loads(line)
                    if i == 0:
                        upm = float((r.get("meta") or {}).get("units_per_m") or 1.0) or 1.0
                        continue
                    if "act" in r:
                        fire_steps += int((r.get("applied") or {}).get("fire") or 0)
                        shots += sum(1 for ev in r.get("events") or [] if isinstance(ev, dict)
                                     and ev.get("type") == "weapon_fired" and ev.get("source") in ("self", None))
                    o = r.get("obs") or r.get("reset_obs") or r.get("final_obs") or {}
                    s = o.get("self") or {}
                    alive = s.get("alive")
                    if prev_alive is True and alive is False:
                        cells_per_life.append(len(cells))
                        cells, lives = set(), lives + 1
                    if alive and s.get("pos"):
                        c = 4.0 * upm
                        cells.add((math.floor(s["pos"][0] / c), math.floor(s["pos"][1] / c)))
                    prev_alive = alive
            cells_per_life.append(len(cells))
            lives += 1
        out[b] = {"shots_per_fire_step": (shots / fire_steps) if fire_steps else None, "fire_steps": fire_steps,
                  "shots": shots, "lives": lives,
                  "coverage_per_life": (sum(cells_per_life) / len(cells_per_life)) if cells_per_life else None}
    out["not_computed"] = {"weapon kills only": "needs the weapon field each adapter puts in its kill events",
                           "deaths the game's own defect caused": "needs a per game definition"}
    return out


def launches_per_body(rec: Mapping[str, Any]) -> dict[str, Any]:
    by: dict[str, dict[str, Any]] = {}
    for e in rec["episodes"]:
        d = by.setdefault(e["arm"], {"launches": set(), "positions": []})
        d["launches"].add(e.get("launch_id"))
        d["positions"].append(e.get("position_in_launch"))
    out = {b: {"launches": len(v["launches"]), "max_position": max([p for p in v["positions"] if p] or [0])}
           for b, v in by.items()}
    counts = {v["launches"] for v in out.values()}
    out["bodies_differ"] = len(counts) > 1
    return out


def skipped_groups(ev: Mapping[str, Any]) -> dict[str, int]:
    """Groups a sign test left out because a body had no value (neither a tie nor a loss)."""
    out = {}
    for k, t in ev["rows"]["coach_gt_random"]["tests"].items():
        out[k] = 6 - (t["wins"] + t["losses"] + t["ties"])
    return out


def sensitivity(game_dir: Path, rec: Mapping[str, Any]) -> Any:
    """Section 6, from the first observation of two random body episodes with different seeds."""
    eps = [e for e in rec["episodes"] if e["arm"] == "random" and e["episode"] == 0][:2]
    if len(eps) < 2:
        return None
    try:
        return D.seed_sensitivity(game_dir / eps[0]["stream"], game_dir / eps[1]["stream"])
    except OSError:
        return None


def margins(ev: Mapping[str, Any]) -> dict[str, Any]:
    out = {}
    for k, bar in BARS.items():
        v = ev["rows"][k]["coach"]
        out[k] = None if v is None else round(v - bar, 4)
    c = ev["rows"]["coverage_ratio_vs_random"].get("ratio")
    out["coverage_ratio_vs_random"] = None if c is None else round(c - 2.0, 4)
    return out


def counted(rec: Mapping[str, Any], ev: Mapping[str, Any], rules: str) -> bool:
    """P1-8 and section 28 item 5. A held, void, provisional, incomplete or not restorable game is never
    counted as accepted."""
    if rec.get("void") or rec.get("held") or rec.get("state_not_restorable") or ev.get("provisional"):
        return False
    if not (ev.get("completeness") or {}).get("complete", True):
        return False
    return ev[rules]["verdict"] == "ACCEPTED"


def held_out_label(rnd: int, game: str) -> str | None:
    """The held out line of a game. From Round 2 on the held out group is released (student, 2026-11-15) and
    is not a category, so no line is printed and no held out tally is made."""
    return "Held out game (section 19)." if rnd < 2 and game in HELD_OUT else None


def held_out_tallies(rnd: int) -> bool:
    return rnd < 2


def game_report(rnd: int, game: str, rec: Mapping[str, Any], preds: Mapping[str, Any],
                sheet_games: Mapping[str, Any] | None = None, diag: Mapping[str, Any] | None = None) -> str:
    sheet_games = sheet_games or {}
    diag = diag or {}
    gdir = D.out_dir(rnd, game)
    ev = rec.get("evaluation") or D.evaluate_game(rec)
    r1, r3 = ev["rules1"], ev["rules3"]
    lines = [f"### {game} (G {GAMES[game].G})", ""]
    if rec.get("void"):
        lines.append(f"**VOID** for this coach version: {rec['void']}. No verdict. The rows are shown as they are.")
    else:
        acc3 = " Accepted only by the walkable share." if r3.get("accepted_only_by_walkable_share") else ""
        lines.append(f"Verdict under rules 1: **{r1['verdict']}**. Verdict under rules 3: **{r3['verdict']}**.{acc3}"
                     " Rules 3 differs from rules 1 in two places, both changed after the census numbers were seen "
                     "(H43 and H44).")
        ir = G.independent_readings(r1)
        lines.append(f"Independent readings passed: {ir['passed']} of {ir['of']} "
                     f"({', '.join(k + (' yes' if v else ' no') for k, v in ir['per_reading'].items())}). The hold "
                     "fire line cannot fail on its own for a body whose trigger only the aim helper pulls (section 27).")
    lim = diag.get("limits") or {}
    lines.append(f"Limits in force: **{lim.get('state')}** (counted steps {lim.get('counted_steps')}, largest turn "
                 f"{lim.get('largest_turn_deg')} against a cap of {lim.get('cap_deg')} degrees, breaches "
                 f"{lim.get('breaches')}, steps with an enemy withheld {lim.get('withheld_steps')}"
                 + (f", known gap: {'; '.join(lim['gaps'])}" if lim.get("gaps") else "") + "). Never changes a grade.")
    cf = G.click_to_fire(game, rnd)
    lines.append(f"Click to fire: {'yes' if cf['click_to_fire'] else 'no'}"
                 + (", so the fire line is harder here (at most every other step)" if cf["click_to_fire"] else "")
                 + f". Coverage cell width: {G.cell_width_m(rec)} metres. One life or respawn: {diag.get('life')} by the "
                 f"static list, a respawn seen in the streams: {diag.get('respawn_seen')}.")
    dd = G.deaths(rec)
    lines.append("Deaths from the alive flag against the game's death events: " + "; ".join(
        f"{b} {v['alive_flag']} against {v['death_events']}" + (" DIFFER BY MORE THAN 20 PERCENT" if v["differ_over_20_percent"]
                                                               else "") for b, v in dd.items()) + ".")
    bm = G.bar_margins(r1)
    if bm:
        lines.append("Bar lines with their standard error: " + "; ".join(
            f"{k} {_f(v['value'])} against {v['bar']}, se {v['se']}"
            + (", within chance of the bar" if v["within_chance_of_the_bar"] else "") for k, v in bm.items()) + ".")
    lines.append(f"Determinism repeat: {G.repeat_reading(gdir, rec)}.")
    need: dict[str, dict[int, int]] = {}
    for a in D._attempt_rows(rnd, game):
        if a.get("result") == "recorded" and not str(a.get("cell", "")).startswith("repeat-"):
            b = str(a["cell"]).split("_g")[0]
            n = int(a.get("attempt") or 1)
            need.setdefault(b, {})[n] = need.setdefault(b, {}).get(n, 0) + 1
    lines.append(f"Episodes by the number of attempts they needed (at most {D.MAX_ATTEMPTS}, section 27): " + "; ".join(
        f"{b} " + ", ".join(f"{n} attempt{'s' if n > 1 else ''} {v}" for n, v in sorted(d.items()))
        for b, d in sorted(need.items())) + ".")
    if game in D.RESULT_NOTES:
        lines.append(f"Beside this result (section 25): {D.RESULT_NOTES[game]}.")
    if ev.get("provisional"):
        lines.append("Provisional, a playability failure of the shipped game. Not counted as accepted.")
    comp = ev["completeness"]
    lines.append(f"Episodes per body {comp['per_body']} of {comp['needed']}, duplicates {comp.get('duplicates')}, "
                 f"extra records {comp.get('extra_records')}.")
    if held_out_label(rnd, game):
        lines.append(held_out_label(rnd, game))
    if game in PARKED:
        lines.append("Parked game (section 19.5).")
    lines.append("")
    pg = (preds.get("games") or {}).get(game, {})
    mg = margins(r1)
    lines.append("| row | coach | random | bar | margin | rules 1 | rules 3 | prediction |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for k in ROWS:
        a, b = r1["rows"][k], r3["rows"][k]
        p = pg.get(k)
        held = "" if p is None else (f"{p}, held" if p == b["status"] else f"{p}, did not hold")
        lines.append(f"| {k} | {_f(a['coach'])} | {_f(a['random'])} | {a['threshold']} | {_f(mg.get(k))} | "
                     f"{a['status']} | {b['status']} | {held} |")
    c1, c3 = r1["rows"]["coverage_ratio_vs_random"], r3["rows"]["coverage_ratio_vs_random"]
    wr = c3["walkable_reading"]
    wtxt = (f"walkable share {_f(wr.get('coach_share'))}" if wr["status"] != "N/A"
            else f"walkable share N/A, {wr['reason']}")
    p = pg.get("coverage_ratio_vs_random")
    lines.append(f"| coverage, ratio first | {_f(c1['coach'], 1)} cells, ratio {_f(c1.get('ratio'), 2)}, {wtxt} | "
                 f"{_f(c1['random'], 1)} | {c3['threshold']} | {_f(mg['coverage_ratio_vs_random'])} | {c1['status']} | "
                 f"{c3['status']} ({c3['passed_by']}) | {'' if p is None else p} |")
    j1, j3 = r1["rows"]["coach_gt_random"], r3["rows"]["coach_gt_random"]
    sk = skipped_groups(r1)
    for k, t in j1["tests"].items():
        lines.append(f"| coach > random, {k} | {t['wins']} wins, {t['losses']} losses, {t['ties']} ties, "
                     f"{sk[k]} groups left out | | p < 0.05 | | p = {t['p']:.4f} {t['status']} | | |")
    p = pg.get("coach_gt_random")
    lines.append(f"| joint row | | | all five | | {j1['status']} | {j3['status']} (coverage part by "
                 f"{j3['coverage_component']['how']}, sign test alone {j3['status_sign_test_alone']}) | "
                 f"{'' if p is None else p} |")
    lines.append("")
    for body in ("coach", "random"):
        lines.append(f"Per group values, {body}. " + "; ".join(
            f"{g}: fire {_f(v['fire_given_los'])}, D {_f(v['discrimination_D'])}, aim {_f(v['aim_within_20'])}, "
            f"kills/ep {_f(v['kills_per_episode'])}, K/D {_f(v['kd'])}, cells {_f(v['coverage'], 1)}"
            for g, v in r1["per_group"][body].items()))
        lines.append("")
    comp2 = companions(gdir, rec)
    lines.append("Companion readings, never a registered row. " + "; ".join(
        f"{b}: shots per fire step {_f(comp2[b]['shots_per_fire_step'])}, coverage per life "
        f"{_f(comp2[b]['coverage_per_life'], 1)} over {comp2[b]['lives']} lives" for b in ("coach", "random"))
        + f". Fire given a perceived enemy, coach {_f(r1['descriptive']['fire_given_perceived_coach'])}, random "
        f"{_f(r1['descriptive']['fire_given_perceived_random'])}. Not computed: "
        + "; ".join(f"{k} ({v})" for k, v in comp2["not_computed"].items()) + ".")
    lines.append("")
    lp = launches_per_body(rec)
    lines.append("Launches per body " + ", ".join(f"{b} {v['launches']}" for b, v in lp.items() if b != "bodies_differ")
                 + (". The two bodies had different launch histories." if lp.get("bodies_differ") else ".")
                 + f" Seed sensitivity, the seed echo left out (section 27): {G.seed_sensitivity(gdir, rec)}.")
    ends: dict[str, int] = {}
    for e in rec["episodes"]:
        k = f"{e['arm']} {e.get('done_reason')}"
        ends[k] = ends.get(k, 0) + 1
    lines.append("Episode ends " + ", ".join(f"{k} {v}" for k, v in sorted(ends.items())) + ".")
    faults = []
    if GAMES[game].trigger and rnd == 0:
        faults.append("the held trigger of layer 1.0 (TRIGGER-FIX-NOTE.md)")
    faults += list((preds.get("known_faults") or {}).get(game, []))
    lines.append("Known faults left in on purpose: " + ("; ".join(faults) if faults else "none recorded") + ".")
    att = D._attempt_rows(rnd, game)
    # section 24.3. Every rerun cell individually, with the kind of each failed attempt. A fault is told
    # from the adapter, the process and the machine, never from an episode's outcome fields.
    fails: dict[str, list[str]] = {}
    for a in att:
        if a.get("result") == "failed":
            fails.setdefault(a["cell"], []).append(f"attempt {a.get('attempt')} {a.get('kind')}")
    missing = {m["cell"] for m in rec.get("missing", [])}
    if fails:
        lines.append("Cells rerun or missing, one by one: " + "; ".join(
            f"{c} ({', '.join(k)}){' MISSING' if c in missing else ', rerun on the same seed and recorded'}"
            for c, k in sorted(fails.items())) + ".")
    else:
        lines.append("No cell had a failed attempt.")
    if rec.get("superseded"):
        lines.append("Superseded cells, one by one: " + "; ".join(str(x) for x in rec["superseded"]) + ".")
    own = sorted({x for c in rec.get("state_changes", []) for x in c.get("written_by_game_itself", [])})
    other = [c for c in rec.get("state_changes", []) if c.get("other")]
    vol = sheet_games.get(game, {}).get("written_by_game") or {}
    rs = rec.get("restores") or []
    lines.append(f"State restored before every launch to snapshot {sheet_games.get(game, {}).get('state_snapshot')}: "
                 f"{len(rs)} restores, {sum(1 for x in rs if x.get('ok'))} reached it, files put back "
                 f"{sum(sum((x.get('restored') or {}).values()) for x in rs)}, files removed "
                 f"{sum(sum((x.get('removed') or {}).values()) for x in rs)} (section 26).")
    pe = rec.get("process_exits_after_normal_end") or []
    per_body: dict[str, int] = {}
    for x in pe:
        b = x["cell"].split("_g")[0]
        per_body[b] = per_body.get(b, 0) + 1
    lines.append(f"Game process gone after a normal end, per body: {per_body or 'none'}. Cells classed as a crash: "
                 f"{', '.join(rec.get('crash_cells') or []) or 'none'}"
                 + (f". HELD for a ruling: {rec['held']['why']}" if rec.get("held") else "") + ".")
    lines.append("Paths the game itself wrote in its smoke (pin sheet, closure N1): "
                 + ("; ".join(f"{f}: {len(v.get('files', []))} files in {v.get('dirs', [])}" for f, v in vol.items())
                    or "none") + f". Changed during the round among them: {', '.join(own[:20]) or 'none'}. "
                 f"Other state changes: {len(other)}"
                 + ("" if not other else " (" + "; ".join(f"{c['folder']} {c['on_change']} {c['other'][:5]}"
                                                        for c in other) + ")") + ".")
    # section 35 items 8, 9 and 14: machine load, timing class and fire per weapon, reported beside every row
    for body in ("coach", "random"):
        eb = [e for e in rec.get("episodes") or [] if e.get("arm") == body]
        loads = [e["timing"]["machine_cpu_load"] for e in eb if (e.get("timing") or {}).get("machine_cpu_load") is not None]
        p95 = [e["timing"]["step_wall_s_p95"] for e in eb if (e.get("timing") or {}).get("step_wall_s_p95") is not None]
        fw: dict[str, dict[str, int]] = {}
        for e in eb:
            for w, v in (e.get("fire_by_weapon") or {}).items():
                t = fw.setdefault(w, {"steps": 0, "trigger_steps": 0, "shots": 0})
                for k in t:
                    t[k] += int(v.get(k) or 0)
        lines.append(f"Machine, {body}: CPU load mean {_f(sum(loads) / len(loads)) if loads else 'n/a'}, max "
                     f"{_f(max(loads)) if loads else 'n/a'}, step wall time p95 mean "
                     f"{_f(sum(p95) / len(p95), 4) if p95 else 'n/a'} s, timing class "
                     f"{(eb[0].get('timing_class') if eb else None) or 'n/a'}. Fire per weapon (reported only): "
                     + ("; ".join(f"{w} {v['trigger_steps']} trigger steps, {v['shots']} shots in {v['steps']} steps"
                                  for w, v in sorted(fw.items())) or "none") + ".")
    rd = sorted({d for l in rec.get("launches", []) for d in (l.get("reported_differences") or [])})
    if rd:
        lines.append("Unpinned code that differed from the pin sheet at a launch (reported, never VOID, N4): "
                     + "; ".join(rd) + ".")
    lines.append("")
    return "\n".join(lines)


JUDGED_LEDGER = D.ROUNDS_DOCS / "JUDGED-ROUNDS.json"


def judged_block(rnd: int, ledger: Path | None = None) -> list[str]:
    """R2D 10.5 and 10.6. The table of judged rounds in every report from Round 2 on, and the called off
    report when this round was stopped by the go rule (record ``GO-RULE.json`` in the round's folder)."""
    if rnd < 2:
        return []
    out = ["", "### Judged rounds (R2D 10.6)", ""]
    rows = J.load(ledger or JUDGED_LEDGER)
    if not any(r["round"] == rnd for r in rows):
        out.append(f"**Round {rnd} is not in the ledger of judged rounds.** A round with no opening commit is not "
                   "a judged round and its numbers are exploratory.")
    out.append(J.table(rows) if rows else "The ledger of judged rounds is empty.")
    gp = D.round_docs(rnd) / "GO-RULE.json"
    if gp.exists():
        g = json.loads(gp.read_text(encoding="utf-8"))
        if g.get("stop"):
            out += ["", J.called_off_report(rnd, g.get("regression_set") or {}, g.get("regressions") or {},
                                            g.get("per_group"), g.get("empty_gun_share"))]
    return out


def report(rnd: int) -> str:
    plan = D.load_plan(rnd)
    if plan.get("outing"):
        # review P2-2: an outing record is a diagnostic record, never a round report
        raise D.Refused(f"round {rnd} is an outing; its only output is the fault table (outing table)")
    head = [f"# Round {rnd} report", ""]
    sheet = None
    if D.pinsheet_path(rnd).exists():
        sheet = json.loads(D.pinsheet_path(rnd).read_text(encoding="utf-8"))
    preds = load_predictions(rnd, sheet)
    if preds.get("_changed_after_naming"):
        head.append("**The prediction file changed after naming.** The predictions are scored from the blob the "
                    "pin sheet names.")
    nv = D.no_verdict(rnd, plan)
    head.append(f"Games: {len(plan['games'])} of {len(plan['games'])} in this round. No verdict: "
                + ("; ".join(f"{g} ({k})" for g, k in sorted(nv.items())) or "none")
                + ". A game without a verdict is never counted as accepted and never left out of the count.")
    if D.pinsheet_path(rnd).exists():
        bad = D.check_pins(sheet, plan, rnd)
        head.append(f"Pin sheet sha256 `{H.sha256_file(D.pinsheet_path(rnd))}`, named at commit `{sheet.get('commit')}`."
                    + (" Pins equal the pin sheet." if not bad else f" PINS DIFFER: {bad[:5]}"))
    else:
        head.append("No pin sheet. This report reads records of a round that was never named.")
    ap = D.addendum_path(rnd)
    if ap.exists():
        # section 34.8 items 3.4 and 3.6: a separate block. The pin line above is the frozen sheet's, read from the
        # code this report runs, and it speaks for the other games only
        add = json.loads(ap.read_text(encoding="utf-8"))
        g = add.get("game")
        seeds = (add.get("launch_seeds") or {})
        head += ["", f"### {g}, run under a pin sheet addendum (section 34.8)", "",
                 f"{g} alone ran under the addendum `{D.rel(ap)}`, sha256 `{H.sha256_file(ap)}`. The round's driver "
                 f"state is `{add.get('driver_state_old')}`, and {g} ran under `{add.get('driver_state_new')}`. The pin "
                 f"line above does not speak for {g}. Every other game ran under the frozen pin sheet alone.",
                 f"Launch seeds by the registered rule: {seeds.get('by_body')}. Earlier uses of them, from the launch "
                 "ledger:"]
        for u in seeds.get("earlier_uses") or []:
            head.append(f"- {u.get('at')} launch `{u.get('launch_id')}`, body {u.get('body')}, "
                        f"{u.get('episodes_recorded')} episodes recorded, attempt rows {u.get('attempt_rows')}")
        if not seeds.get("earlier_uses"):
            head.append("- none")
        head.append("")
    if preds and sheet and (sheet.get("reported_files") or {}).get("predictions") != (D.text_hashes(D.predictions_path(rnd)) or {}).get("lf"):
        head.append("The prediction file differs from its pin.")
    head += ["", "Rules 1 is `ufa/coach/acceptance_rules.json` and rules 3 `ufa/coach/acceptance_rules_v3.json`. No "
             "walkable denominator is pinned in this round, so the rules 3 verdict equals the rules 1 verdict in every "
             "game and the driver asserts it. Each body is meant to run in one launch, and every game whose bodies "
             "had different launch histories says so below.", ""]
    rows = []
    diags: dict[str, Any] = {}
    lkp = D.ROUNDS_DOCS / "LIFE-KIND.json"
    lkg = (json.loads(lkp.read_text(encoding="utf-8")).get("games") if lkp.exists() else {}) or {}

    def life_of(g: str) -> str:
        # sixth review: the committed LIFE-KIND.json is the only source; no guess from adapter text
        return lkg.get(g) or "not in LIFE-KIND.json"
    homes = sorted(g for g, gp in plan["games"].items()
                   if any(f["on_change"] == "void" and not str(f.get("why", "")).startswith("hook only root")
                          for f in D.state_folders(gp)))
    head.append(f"Games that name a home or a prefix, whose written files there are restored before every launch: "
                f"{len(homes)} of {len(plan['games'])} ({', '.join(homes) or 'none'}). For every other game only its "
                "hook only root is restored, and what a game writes to a default profile folder is not seen "
                "(section 26.1 item 7). The snapshot is taken once per round, after the earlier launches of other "
                "work, so a Round 1 snapshot holds what Round 0's last launch left. Both points are the same for the "
                "coach and the random body, so they do not bias a round, but they weaken a comparison of Round 0 "
                "with Round 1 (section 28).")
    for g in plan["games"]:
        p = D.out_dir(rnd, g) / "episodes.json"
        if not p.exists():
            rows.append((g, None, None, f"### {g}\n\nNot run." + (f" Waits: {'; '.join(plan['games'][g]['waits'])}"
                                                                  if plan["games"][g].get("waits") else "") + "\n"))
            continue
        rec = json.loads(p.read_text(encoding="utf-8"))
        ev = rec.get("evaluation") or D.evaluate_game(rec)
        rec = dict(rec, evaluation=ev)
        gdir = D.out_dir(rnd, g)
        diag = {"limits": G.limits_in_force(g, gdir, rec), "life": life_of(g),
                "respawn_seen": G.observed_respawn(gdir, rec)}
        diags[g] = diag
        rows.append((g, rec, ev, game_report(rnd, g, rec, preds, (sheet or {}).get("games") or {}, diag)))

    def tally(sel) -> str:
        n = [r for r in rows if sel(r[0])]
        done = [r for r in n if r[1] is not None]
        return (f"accepted under rules 1 {sum(counted(r[1], r[2], 'rules1') for r in done)}, under rules 3 "
                f"{sum(counted(r[1], r[2], 'rules3') for r in done)}, of them only through the walkable share "
                f"{sum(bool(r[2]['rules3'].get('accepted_only_by_walkable_share')) for r in done)}, incomplete "
                f"{sum(r[2]['rules3']['verdict'] == 'INCOMPLETE' for r in done)}, void "
                f"{sum(bool(r[1].get('void')) for r in done)}, provisional {sum(bool(r[2].get('provisional')) for r in done)}, "
                f"not run {len(n) - len(done)}, of {len(n)}")
    run_nv = {}
    for g, rec, ev, _t in rows:
        if rec is None:
            run_nv[g] = nv.get(g, "not run")
        elif rec.get("void"):
            run_nv[g] = "void"
        elif rec.get("state_not_restorable"):
            run_nv[g] = "no verdict, state not restorable"
        elif rec.get("held"):
            run_nv[g] = "held for a ruling (crash cells)"
        elif ev["rules3"]["verdict"] == "INCOMPLETE":
            run_nv[g] = "incomplete"
    head.append(f"No verdict in the round, of {len(rows)}: " + ("; ".join(f"{g} ({k})" for g, k in sorted(run_nv.items()))
                                                                 or "none") + ".")
    head.append(f"All games: {tally(lambda g: True)}.")
    if held_out_tallies(rnd):
        head.append(f"The 12 held out games: {tally(lambda g: g in HELD_OUT)}.")
        head.append(f"The other games: {tally(lambda g: g not in HELD_OUT)}.")
    head.append(f"The parked games: {tally(lambda g: g in PARKED)}.")
    lk = D.ROUNDS_DOCS / "LIFE-KIND.json"
    kinds = dict((json.loads(lk.read_text(encoding="utf-8")).get("games") if lk.exists() else None) or {})
    for g in plan["games"]:
        kinds.setdefault(g, "not in LIFE-KIND.json")
    head.append(f"One life games, by the static list of section 27: {tally(lambda g: kinds[g] == 'one life')}.")
    head.append(f"Respawn games: {tally(lambda g: kinds[g] == 'respawn')}.")
    head.append(f"Games with the limits shown in force: {tally(lambda g: (diags.get(g) or {}).get('limits', {}).get('state') == 'limits shown in force')}.")
    head.append(f"Games without the limits shown: {tally(lambda g: (diags.get(g) or {}).get('limits', {}).get('state') != 'limits shown in force')}.")
    head.append("The card has seven lines and about four independent readings (section 27): aim macro convergence, "
                "kills, kills against deaths, coverage. " + G.SMALLEST_EFFECT)
    bs = D.ROUNDS_DOCS / "BREADTH-SAMPLE.json"
    if bs.exists():
        names = set(json.loads(bs.read_text(encoding="utf-8")).get("games") or [])
        head.append(f"The {len(names)} games of the breadth sample: {tally(lambda g: g in names)}.")
    else:
        head.append("The breadth sample counts need `rounds/BREADTH-SAMPLE.json` (a list of game names), not supplied.")
    head.append("Void and provisional games are never counted as accepted. The census reading of 2 in 59 is a census "
                "reading.")
    head += judged_block(rnd)
    if rnd == 1:
        rp = D.round_docs(1) / "REPLAY-PROOF.json"
        head.append("The 44 games Round 1 does not play stand on the replay proof " +
                    (f"`{rp.name}`." if rp.exists() else "which has not run yet."))
    head.append("")
    return "\n".join(head + [r[3] for r in rows])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.coach.rounds.report")
    ap.add_argument("--round", type=int, required=True)
    a = ap.parse_args(argv)
    txt = report(a.round)
    p = D.out_dir(a.round) / "REPORT.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(txt, encoding="utf-8")
    print(txt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
