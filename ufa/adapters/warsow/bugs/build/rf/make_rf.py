"""make_rf.py (warsow refill WS8-RF, 2026-12-14): write the refill patched source tree and the refill spec.

  python make_rf.py tree      copy the FROZEN patched tree (D:/fps-slr/bugs-2026-12/warsow/trees8/patched, game/ and gameshared/,
                              built file ufa_hook.cpp sha256 93ad28d5..., libgame 8f4d9037) to
                              D:/fps-slr/bugs-2026-12/warsow/refill-2026-12-14/tree (refuses if it exists), insert the three
                              guarded refill blocks into game/ufa_hook.cpp, run the strip check (the file minus every
                              "// WS8RF-BEGIN" .. "// WS8RF-END" block equals the frozen file byte for byte; every other file equal),
                              write tree.build.json beside the tree.
  python make_rf.py spec      write ufa/adapters/warsow/bugs/armed_set-refill-2026-12-14.json: the frozen spec of tag
                              bugs-warsow-freeze1 with its 31 causes UNCHANGED (asserted), plus the 14 refill causes; armed = the 24
                              frozen armed ids (frozen order) followed by the 14 refill ids; loaded back with the catalogue check on.

The C predicates (CPRED) are a line by line port of custom_2026_12_14_refill.SPEC over the frozen feature struct ws8_f_t and the score
(the value state_json prints as self.score). No header is changed (the frozen build script refuses header changes).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RWT = HERE.parents[1]                                             # D:/wt/bugs-warsow-refill
sys.path.insert(0, str(RWT))
sys.dont_write_bytecode = True
from ufa.adapters.warsow.bugs import custom_2026_12_14_refill as RF   # noqa: E402
from ufa.adapters.warsow.bugs import custom_2026_12_08 as XC          # noqa: E402

FROZEN_TREE = Path("D:/fps-slr/bugs-2026-12/warsow/trees8/patched")
FROZEN_HOOK_SHA = "93ad28d54e528064137360ae2c45b461e742c2e9f172b29e94a3f6deefff8ecc"
OUT_ROOT = Path("D:/fps-slr/bugs-2026-12/warsow/refill-2026-12-14")
TREE = OUT_ROOT / "tree"
FROZEN_TAG = "bugs-warsow-freeze1"
FROZEN_SPEC_REL = "ufa/adapters/warsow/bugs/armed_set-2026-12-08.json"
SPEC_REL = "ufa/adapters/warsow/bugs/armed_set-refill-2026-12-14.json"
CATALOGUE = r"C:\Users\wasif\Documents\GitHub\thesis-bug-study\catalog\bugs-with-sources.csv"

CPRED = {
    "WS8-RF-P01": "S2",
    "WS8-RF-P02": "K2",
    "WS8-RF-P03": "S3",
    "WS8-RF-RP01": "S2 && f->hs >= 300.0 && f->react",
    "WS8-RF-RP02": "S2 && f->hs >= 250.0 && f->vz >= 30.0",
    "WS8-RF-RP03": "S2 && f->hs >= 250.0 && f->kd >= 400.0",
    "WS8-RF-RP04": "S2 && f->Kg && f->react && f->vmoveg >= 30.0",
    "WS8-RF-RP05": "S2 && f->vz >= 30.0",
    "WS8-RF-RP06": "K2 && f->hs >= 250.0 && f->vz >= 30.0",
    "WS8-RF-RP07": "K2 && f->Kg && f->hs >= 300.0 && f->vmoveg >= 30.0",
    "WS8-RF-RP08": "K2 && f->Kg && f->react && f->vmoveg >= 30.0",
    "WS8-RF-RP09": "S3 && f->hs >= 250.0 && f->vz >= 30.0",
    "WS8-RF-RP10": "S2 && f->hs >= 250.0 && f->react",
    "WS8-RF-RP11": "S2 && f->hs >= 300.0 && f->kd >= 400.0",
}
assert list(CPRED) == [c for c, _k in RF.CAUSES]

ANCHOR_SUPPORT = "static void ws8_end_step( void ) {\n"
ANCHOR_EVAL = "\tws8_code = ws8_probe ? ws8_probe_word( ws8s.t, &f ) : ( ws8_causes( &f ) & ws8_armed_mask );\n"
ANCHOR_ARM = "// WS8-END ARM\n"


def support_block() -> str:
    ids = ", ".join(f'"{c}"' for c, _k in RF.CAUSES)
    lines = [
        "// WS8RF-BEGIN RF-SUPPORT",
        "// WS8-RF refill set (2026-12-14): the refill causes, a line by line port of custom_2026_12_14_refill.SPEC over the frozen",
        "// feature struct ws8_f_t and the agent's match score (the value state_json prints as self.score). An armed refill cause sets",
        "// its bit (31 and up) of ws8_code; with no refill id in UFA_BUGS ws8rf_armed is 0 and no bit can be set. Nothing in the game",
        "// reads these values.",
        f"#define WS8RF_N {len(RF.CAUSES)}",
        f"#define WS8RF_FIRST {RF.FIRST_BIT}",
        f"static const char *ws8rf_ids[WS8RF_N] = {{ {ids} }};",
        "static uint64_t ws8rf_armed = 0;",
        "static void ws8rf_arm_from_env( void ) {",
        "\tconst char *e = getenv( \"UFA_BUGS\" );",
        "\tchar buf[2048], *tok, *save = NULL;",
        "\tws8rf_armed = 0;",
        "\tif( !e || !*e ) { fprintf( stderr, \"[ws8rf] armed none\\n\" ); return; }",
        "\tsnprintf( buf, sizeof( buf ), \"%s\", e );",
        "\tfor( tok = strtok_r( buf, \", ;\", &save ); tok; tok = strtok_r( NULL, \", ;\", &save ) )",
        "\t\tfor( int i = 0; i < WS8RF_N; i++ )",
        "\t\t\tif( !strcmp( tok, ws8rf_ids[i] ) ) ws8rf_armed |= (uint64_t)1 << ( WS8RF_FIRST + i );",
        "\tfprintf( stderr, \"[ws8rf] armed mask %012llx\\n\", (unsigned long long)ws8rf_armed );",
        "}",
        "static int ws8rf_score( void ) {",
        "\tedict_t *a = U.agent;",
        "\tif( a && a->r.inuse ) return (int)a->r.client->ps.stats[STAT_SCORE];",
        "\treturn 0;",
        "}",
        "static uint64_t ws8rf_causes( const ws8_f_t *f, int score ) {",
        "\tuint64_t code = 0;",
        "\tif( !f->A ) return 0;",
        "\tint S2 = f->K && score >= 2, S3 = f->K && score >= 3, K2 = f->K && f->lifekills >= 2;",
    ]
    for cid, _k in RF.CAUSES:
        b = RF.BIT[cid]
        lines.append(f"\tif( ( ( ws8rf_armed >> {b} ) & 1 ) && ( {CPRED[cid]} ) ) code |= (uint64_t)1 << {b};   // {cid}")
    lines += ["\treturn code;", "}", "// WS8RF-END RF-SUPPORT"]
    return "\n".join(lines) + "\n"


EVAL_BLOCK = ("// WS8RF-BEGIN RF-EVAL\n"
              "\tif( !ws8_probe ) ws8_code |= ws8rf_causes( &f, ws8rf_score() ) & ws8rf_armed;\n"
              "// WS8RF-END RF-EVAL\n")
ARM_BLOCK = ("// WS8RF-BEGIN RF-ARM\n"
             "\tws8rf_arm_from_env();\n"
             "// WS8RF-END RF-ARM\n")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def strip(text: str) -> str:
    out, skip = [], False
    for ln in text.splitlines(keepends=True):
        if ln.startswith("// WS8RF-BEGIN "):
            assert not skip
            skip = True
            continue
        if ln.startswith("// WS8RF-END "):
            assert skip
            skip = False
            continue
        if not skip:
            out.append(ln)
    assert not skip
    return "".join(out)


def tree_sha(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in root.rglob("*") if x.is_file()):
        h.update(str(p.relative_to(root)).replace("\\", "/").encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def make_tree() -> None:
    hook0 = (FROZEN_TREE / "game" / "ufa_hook.cpp").read_bytes()
    assert sha(hook0) == FROZEN_HOOK_SHA, sha(hook0)
    if TREE.exists():
        raise SystemExit(f"{TREE} exists (never overwrite a build tree)")
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    for d in ("game", "gameshared"):
        shutil.copytree(FROZEN_TREE / d, TREE / d)
    t = hook0.decode("ascii")
    for anchor in (ANCHOR_SUPPORT, ANCHOR_EVAL, ANCHOR_ARM):
        assert t.count(anchor) == 1, anchor
    t = t.replace(ANCHOR_SUPPORT, support_block() + ANCHOR_SUPPORT)
    t = t.replace(ANCHOR_EVAL, ANCHOR_EVAL + EVAL_BLOCK)
    t = t.replace(ANCHOR_ARM, ANCHOR_ARM + ARM_BLOCK)
    (TREE / "game" / "ufa_hook.cpp").write_bytes(t.encode("ascii"))
    strip_ok = strip(t).encode("ascii") == hook0
    others = []
    for p in sorted(x for x in (FROZEN_TREE).rglob("*") if x.is_file() and x.parts[len(FROZEN_TREE.parts)] in ("game", "gameshared")):
        rel = p.relative_to(FROZEN_TREE)
        if rel.as_posix() == "game/ufa_hook.cpp":
            continue
        q = TREE / rel
        if not q.exists() or q.read_bytes() != p.read_bytes():
            others.append(rel.as_posix())
    extra = [x.relative_to(TREE).as_posix() for x in TREE.rglob("*") if x.is_file() and not (FROZEN_TREE / x.relative_to(TREE)).exists()]
    rec = {"name": "refill tree", "made_by": "bugs-work/rf/make_rf.py tree", "frozen_tree": str(FROZEN_TREE),
           "frozen_hook_sha256": FROZEN_HOOK_SHA, "hook_sha256": sha(t.encode("ascii")), "strip_check_pass": strip_ok,
           "other_files_equal": not others and not extra, "differing": others, "extra": extra,
           "tree_sha256": tree_sha(TREE), "frozen_tree_sha256": tree_sha(FROZEN_TREE), "refill_ids": [c for c, _k in RF.CAUSES],
           "bits": RF.BIT, "cpred": CPRED,
           "plugin_sha256": sha((RWT / "ufa/adapters/warsow/bugs/custom_2026_12_14_refill.py").read_bytes())}
    (OUT_ROOT / "tree.build.json").write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: rec[k] for k in ("hook_sha256", "strip_check_pass", "other_files_equal", "tree_sha256")}))
    if not (strip_ok and rec["other_files_equal"]):
        raise SystemExit("strip check FAILED")


# ------------------------------------------------------------------ the spec
CAT = None  # taken from a frozen cause (identical row)
SRC = {
    "frag": "a frag by the agent: level.stats.frags++ (game/g_combat.cpp:194, inside G_Killed); the gametype sets the match score to "
            "frags minus suicides at every death (progs/gametypes/dm.as GT_PlayerKilled lines 41-45), and the hook prints it as "
            "self.score = ps.stats[STAT_SCORE] = level.stats.score (game/p_hud.cpp:423); the score is not reset at death or respawn",
    "streak": "a kill of this life: the game counts frags of a life in awardInfo.frag_count (game/g_awards.cpp:387, called from "
              "game/g_combat.cpp:191-196), cleared at death (game/p_client.cpp:472) and respawn (p_client.cpp:530)",
}
REFLEX = {
    "run300": "own motion: horizontal speed 300 or more",
    "run250": "own motion: horizontal speed 250 or more",
    "air": "own motion: |vertical speed| 30 or more (airborne)",
    "react": "reaction window: damage from an enemy in this life at most 7 steps (0.93 s) before",
    "moving": "target motion: the (gunblade) victim moved 30 units or more horizontally in the step before its death",
    "k400": "distance bound: victim at 400 units or more at the kill step",
}
META = {
    "WS8-RF-P01": ("second frag of the match (match score 2 or more at a kill)", ["frag", "frag"], []),
    "WS8-RF-P02": ("second kill of one life", ["streak", "streak"], []),
    "WS8-RF-P03": ("third frag of the match (match score 3 or more at a kill)", ["frag", "frag", "frag"], []),
    "WS8-RF-RP01": ("kill at match score 2 or more, running fast within 0.9 s of enemy damage", ["frag", "frag"], ["run300", "react"]),
    "WS8-RF-RP02": ("kill at match score 2 or more, running and airborne", ["frag", "frag"], ["run250", "air"]),
    "WS8-RF-RP03": ("kill at match score 2 or more, running, victim at 400 units or more", ["frag", "frag"], ["run250", "k400"]),
    "WS8-RF-RP04": ("gunblade kill at match score 2 or more of a moving victim within 0.9 s of enemy damage", ["frag", "frag"], ["react", "moving"]),
    "WS8-RF-RP05": ("airborne kill at match score 2 or more", ["frag", "frag"], ["air"]),
    "WS8-RF-RP06": ("second kill of one life, running and airborne", ["streak", "streak"], ["run250", "air"]),
    "WS8-RF-RP07": ("second gunblade kill of one life, running fast, of a moving victim", ["streak", "streak"], ["run300", "moving"]),
    "WS8-RF-RP08": ("second gunblade kill of one life, of a moving victim within 0.9 s of enemy damage", ["streak", "streak"], ["react", "moving"]),
    "WS8-RF-RP09": ("kill at match score 3 or more, running and airborne", ["frag", "frag", "frag"], ["run250", "air"]),
    "WS8-RF-RP10": ("kill at match score 2 or more, running within 0.9 s of enemy damage", ["frag", "frag"], ["run250", "react"]),
    "WS8-RF-RP11": ("kill at match score 2 or more, running fast, victim at 400 units or more", ["frag", "frag"], ["run300", "k400"]),
}


def label(steps, reflex):
    n = len(steps)
    if n >= 2 and not reflex:
        return "P", ("C" if n >= 3 else "S"), f"game enforced chain of {n} dependent steps (counter reading), no reflex step"
    if n >= 2 and reflex:
        pre = n - 1
        return "RP", ("C" if pre >= 2 else "S"), f"chain of {n} steps (counter reading), the last one reflex; P prefix of {pre} step(s)"
    raise SystemExit("unexpected structure")


def spec() -> None:
    fz = json.loads(subprocess.run(["git", "-C", str(RWT), "show", f"{FROZEN_TAG}:{FROZEN_SPEC_REL}"], capture_output=True, check=True).stdout)
    cat = dict(fz["causes"][0]["catalogue"])
    assert all(c["catalogue"] == cat for c in fz["causes"])
    new = []
    for cid, kind, tier, _p in RF.SPEC:
        title, steps, reflex = META[cid]
        k2, t2, why = label(steps, reflex)
        assert (k2, t2) == (kind, tier), (cid, k2, t2, kind, tier)
        gate = {"type": "WS8RF", "id": cid, "predicate_c": CPRED[cid]}
        if kind == "RP":
            gate = {"type": "chain", "id": cid, "predicate_c": CPRED[cid],
                    "links": [{"type": "WS8RF_PART", "id": cid, "part": "prefix"}, {"type": "WS8RF", "id": cid}],
                    "parts_analysis_only": {"prefix": {"type": "WS8RF_PART", "id": cid, "part": "prefix"},
                                            "link": {"type": "WS8RF_PART", "id": cid, "part": "link"}}}
        new.append({
            "id": cid, "class": kind, "tier": "complex" if tier == "C" else "simple", "tier_as_designed": "complex" if tier == "C" else "simple",
            "archetype": "KIL", "custom_archetype": "WS8RF", "title": title, "label_rule": why, "audit": "",
            "refill": "added by refill 2026-12-14 (BRIEF-NEWCAUSES-2026-12-14, D164, D167(d), D169); design bugs-work/rf/DESIGN-WS8-RF-2026-12-14.md",
            "chain": [SRC[s] for s in steps], "reflex": [REFLEX[r] for r in reflex],
            "catalogue": dict(cat), "gate": gate, "oracle": {"type": "WS8RF_BIT", "id": cid, "bit": RF.BIT[cid]},
            "symptom": "the hook's state line prints every actor name with the step's code word (#w8 and 12 hex digits) with this "
                       "cause's bit set, for that one step; nothing the game, the bodies, the layer or the aim helper read",
            "patch": [{"file": "game/ufa_hook.cpp", "anchor": "inside ws8rf_causes of block WS8RF-BEGIN RF-SUPPORT", "where": "after",
                       "comment": "//", "block": f"\tif( ( ( ws8rf_armed >> {RF.BIT[cid]} ) & 1 ) && ( {CPRED[cid]} ) ) code |= (uint64_t)1 << {RF.BIT[cid]};   // {cid}"}],
        })
    rec = dict(fz)
    rec.update({
        "set": "WS8 + WS8-RF (refill)", "written": "2026-12-14", "status": "refill v1 (frozen causes unchanged, 14 added)",
        "frozen_from": {"tag": FROZEN_TAG, "spec": FROZEN_SPEC_REL, "armed": list(fz["armed"])},
        "tracker": fz["tracker"] + "; refill causes: ufa/adapters/warsow/bugs/custom_2026_12_14_refill.py (RFTracker, SPEC)",
        "plugins": list(fz["plugins"]) + ["ufa.adapters.warsow.bugs.custom_2026_12_14_refill"],
        "copies": {**fz["copies"], "refill": "D:/fps-slr/bugs-2026-12/warsow/refill-2026-12-14/tree"},
        "refill_design_table": "bugs-work/rf/DESIGN-WS8-RF-2026-12-14.md",
        "refill_support": "blocks WS8RF-BEGIN RF-SUPPORT, RF-EVAL, RF-ARM in game/ufa_hook.cpp, written by bugs-work/rf/make_rf.py",
        "causes": list(fz["causes"]) + new,
        "armed": list(fz["armed"]) + [c for c, _k in RF.CAUSES],
        "refill_counts": {k: sum(1 for c in new if c["class"] == k) for k in ("R", "P", "RP")},
    })
    bfile = OUT_ROOT / "build.json"
    if bfile.exists():
        rec["refill_builds"] = json.loads(bfile.read_text())
    assert rec["causes"][:31] == fz["causes"]
    out = RWT / SPEC_REL
    out.write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
    from ufa.bugs.spec import load_armed_set
    a = load_armed_set(out, catalogue=CATALOGUE, check_catalogue=True)
    print(out, len(a.causes), "armed", len(rec["armed"]), rec["refill_counts"], "sha256", sha(out.read_bytes()))


if __name__ == "__main__":
    {"tree": make_tree, "spec": spec}[sys.argv[1]]()
