"""Make the inexor REFILL spec armed_set-refill-2026-12-14.json (refill by adding, D164, D167(d), D169; brief
D:/wt/core-reflex/analysis/bugfix-2026-12-13/refill/BRIEF-NEWCAUSES-2026-12-14.md).

Read from the FREEZE TAG bugs-inexor-freeze3 (217428342): the frozen spec armed_set-2026-12-10-freeze3.json. Kept byte for byte
(asserted): the 15 frozen causes (ids, class, gate, oracle, patch, catalogue, archetype, titles), params, the frozen support blocks
GUARD, IX7, IX7-EV, IX7-RESET, IX7-STEP (same text, same order, first), ignore, build, spares, dropped, adapter, game, rules.
Added: three NEW causes IXN-RF-R01, IXN-RF-R02, IXN-RF-R03 (class R, designed in bugs-work/refill/DESIGN-REFILL-2026-12-14.md before any
run), the support blocks IX8 (the evaluator, bugs-work/refill/ix8_eval.cpp.txt), IX8-EV, IX8-RESET, IX8-STEP after the frozen ones, the
plugin ufa.adapters.inexor.bugs.custom_2026_12_14 (gate IXN8_PHITX), armed = frozen armed + the three new ids. Changed: copies.patched and
launch.builds.patched point at the NEW tree and build folder; builds.patched is the new build (filled by --build-sha after the build;
"pending" before it); the frozen build record is kept as builds.patched_freeze3. The C gate table ix8_g is asserted against the gate JSON.

usage: python -B make_armed_set_refill.py [--build-sha <client sha256> --server-sha <server sha256>]
"""
import copy
import json
import re
import subprocess
import sys

WT_FROZEN = r"D:\wt\bugs-inexor"
WT = r"D:\wt\bugs-inexor-refill"
TAG = "bugs-inexor-freeze3"
TAG_COMMIT = "217428342e9dee75fd7963ff8550452d0e4ca260"
REL = "ufa/adapters/inexor/bugs/armed_set-2026-12-10-freeze3.json"
OUT = WT + r"\ufa\adapters\inexor\bugs\armed_set-refill-2026-12-14.json"
IX8 = WT + r"\bugs-work\refill\ix8_eval.cpp.txt"
TREE = "D:/fps-slr/bugs-2026-12/inexor/refill-2026-12-14/patched_rf1/src"
BIN = "/root/bugs-inexor/ns_patched_rf1/bin"
SERVER_CLEAN = "76215d61957a2104632ffbfbf74882bc474ec4acbfea96585b150e3a87563306"
HOOK = "inexor/hookc/ufa_hook.cpp"
ACT_ANCHOR = "            ufa_send(state_json());"

args = sys.argv[1:]
bsha = args[args.index("--build-sha") + 1] if "--build-sha" in args else None
ssha = args[args.index("--server-sha") + 1] if "--server-sha" in args else None

tc = subprocess.run(["git", "-C", WT, "rev-parse", f"{TAG}^{{commit}}"], capture_output=True, text=True, check=True).stdout.strip()
assert tc == TAG_COMMIT, tc
raw = subprocess.run(["git", "-C", WT, "show", f"{TAG}:{REL}"], capture_output=True, check=True).stdout
old = json.loads(raw.decode("utf-8"))
assert len(old["causes"]) == 15 and old["armed"] == [c["id"] for c in old["causes"]]
assert [s["id"] for s in old["support"]] == ["GUARD", "IX7", "IX7-EV", "IX7-RESET", "IX7-STEP"]
assert not {b for b in (int(c["oracle"]["bit"]) for c in old["causes"])} & {65536, 131072, 262144}

CAT_SRC = "Truelove et al. 2021, \"We'll Fix It in Post\" (ICSE)"
CAT_LINK = "https://arxiv.org/abs/2103.03997"
FIST_SRC = ("the fist's ammunition count (extra.ammo_all[0]) must not rise within a life: respawn() sets it to 1 (fpsstate.hpp:119 to "
            "120), no shot lowers gun 0 (weapon.cpp:957), no pickup raises it (fpsstate.hpp:103, items 8 to 13 feed guns 1 to 6). Every "
            "IX7 and IX8 cause adds its own power of two at most once per step; the oracle reads bit {bit} of the per step rise, which "
            "only this cause sets")
NEW = [
    # id, archetype, catalogue (game, bug_id, truelove_type), bit, index in ix8_g, gate JSON (without source), gate source text
    ("IXN-RF-R01", "DMG", ("arcade - arena (Xonotic)", 7, "Value"), 65536, 0,
     {"type": "IXN8_PHITX", "min_lat_speed": 50, "min_count": 3, "window_s": 3.0},
     "own pistol hits each taken while moving ACROSS the line to the hit target at 50 or more units per second (strafing while "
     "shooting), 3 within 3 s, alive and holding the pistol at both ends of each step"),
    ("IXN-RF-R02", "FIR", ("arcade - arena (Xonotic)", 43, "Exploit"), 131072, 1,
     {"type": "IXN8_PHITX", "min_lat_speed": 75, "min_count": 2, "window_s": 2.0},
     "own pistol hits each taken while moving ACROSS the line to the hit target at 75 or more units per second (strafing while "
     "shooting), 2 within 2 s, alive and holding the pistol at both ends of each step"),
    ("IXN-RF-R03", "KIL", ("arcade - arena (Xonotic)", 9, "Value"), 262144, 2,
     {"type": "IXN8_PHITX", "min_self_speed": 50, "min_target_speed": 50, "min_count": 3, "window_s": 4.0},
     "own pistol hits at step speed 50 or more on a target that itself moves at 50 or more units per second over the step, 3 within "
     "4 s, alive and holding the pistol at both ends of each step"),
]

ix8_text = open(IX8, encoding="utf-8").read().replace("\r\n", "\n")
m = re.search(r"static ix8_g_t ix8_g\[3\] = \{[^\n]*\n(.*?)\};", ix8_text, re.S)
cells = re.findall(r"\{([^{}]*)\{\}\}", m.group(1))
assert len(cells) == 3, cells
for (bid, _a, _c, _bit, i, g, _s) in NEW:
    f = [x.strip() for x in cells[i].split(",") if x.strip()]
    want = [float(g.get("min_self_speed", 0)), "min_lat_speed" in g, float(g.get("min_lat_speed", 0)), "min_target_speed" in g,
            float(g.get("min_target_speed", 0)), int(g["min_count"]), "window_s" in g, float(g.get("window_s", 0))]
    got = [float(f[0]), f[1] == "true", float(f[2]), f[3] == "true", float(f[4]), int(f[5]), f[6] == "true", float(f[7])]
    assert got == want, (bid, got, want)
assert re.search(r'ix8_ids\[3\] = \{"IXN-RF-R01", "IXN-RF-R02", "IXN-RF-R03"\}', ix8_text)

new_causes = []
for (bid, arch, (cg, cid, ctype), bit, i, g, src) in NEW:
    new_causes.append({
        "id": bid, "archetype": arch, "class": "R",
        "catalogue": {"game": cg, "bug_id": cid, "truelove_type": ctype, "source": CAT_SRC, "link": CAT_LINK},
        "title": f"{src}: the agent's fist ammunition count rises by {bit} on that step (refill 2026-12-14)",
        "gate": {**g, "source": src},
        "oracle": {"type": "IXN6_FISTBIT", "bit": bit, "source": FIST_SRC.format(bit=bit)},
        "patch": [{"file": HOOK, "anchor": ACT_ANCHOR, "where": "before",
                   "block": f"            if(ufa_bug(\"{bid}\") && ix8_pass_[{i}]) ix7_fist({bit});"}],
        "refill_2026_12_14": {"decision": "D164, D167(d), D169 (refill by adding, new cause, new id)",
                              "design": "bugs-work/refill/DESIGN-REFILL-2026-12-14.md",
                              "evaluator": "IX8 (bugs-work/refill/ix8_eval.cpp.txt), ix8_g[%d]" % i},
    })

support_new = [
    {"id": "IX8", "file": HOOK, "anchor": "// ------------------------------------------------------------------ io", "where": "before",
     "block": ix8_text.rstrip("\n")},
    {"id": "IX8-EV", "file": HOOK, "anchor": "    if(!ufa_events.empty()) ufa_events += \",\";", "where": "before",
     "block": "    if(ix8_on > 0) ix8_rec(type, source, target, detail);   // IX8: the step's events, as the stream will hold them"},
    {"id": "IX8-RESET", "file": HOOK, "anchor": "            const char *err = do_reset(seed, mode, nb, sk, map, atoi(enetstr));",
     "block": "            if(!err && ix8_active()) ix8_reset();   // IX8: the reset observation is step 0"},
    {"id": "IX8-STEP", "file": HOOK, "anchor": "            do_step(mv, st, dy, dp, fire, jump, weap, ar, re, ly, lp);",
     "block": "            if(ix8_active()) ix8_eval();   // IX8: end of the step, before the observation is printed"},
]

out = {}
for k, v in copy.deepcopy(old).items():
    out[k] = v
out["freeze"] = {
    "tag": "bugs-inexor-refill-v1-2026-12-14",
    "made_from": f"{REL} at tag {TAG} ({TAG_COMMIT}) by bugs-work/refill/make_armed_set_refill.py",
    "decision": "refill by adding (D164, D167(d), D169), brief BRIEF-NEWCAUSES-2026-12-14.md",
    "frozen_unchanged": "the 15 frozen causes byte for byte (gate, oracle, patch, class, catalogue), the frozen support blocks in their "
                        "order, params, spares, dropped; frozen labels stay the frozen labels",
    "added": "causes IXN-RF-R01, IXN-RF-R02, IXN-RF-R03 (class R as designed, to be confirmed under section 9 on RL2), support blocks "
             "IX8, IX8-EV, IX8-RESET, IX8-STEP, plugin custom_2026_12_14 (gate IXN8_PHITX)",
    "supersedes": "nothing: the freeze3 spec and its tag stay as they are",
}
out["causes"] = old["causes"] + new_causes
out["armed"] = old["armed"] + [c["id"] for c in new_causes]
out["support"] = old["support"] + support_new
out["plugins"] = old["plugins"] + ["ufa.adapters.inexor.bugs.custom_2026_12_14"]
out["copies"] = {**old["copies"], "patched": TREE}
out["launch"] = copy.deepcopy(old["launch"])
out["launch"]["builds"]["patched"] = {"bin_dir": BIN}
out["builds"] = {
    "patched": ({"sha256": bsha, "kind": "file", "file": BIN + "/inexor-core-client", "bin_dir": BIN, "rel": "inexor-core-client",
                 "server_sha256": ssha,
                 "note": "the refill build (frozen IX7 blocks plus IX8 and the three new act lines), pinned by its client file as freeze3 "
                         "was; source tree " + TREE + ". The server in bin is the clean CORE server pin (copied from /root/ufa_build/R01045/run): the "
                         "rebuilt server differs from it only in .comment (compiler package 13.3.0-6ubuntu2~24.04.2, upgraded in WSL after "
                         "2026-12-09) and the build id derived from it, 21 bytes; hookc is not part of the server (bugs-work/refill/hashlog.txt)"}
                if bsha else {"status": "pending: not built yet", "bin_dir": BIN}),
    "patched_freeze3": old["builds"]["patched"],
    "clean_pin": old["builds"]["clean_pin"],
}
if bsha:
    assert ssha == SERVER_CLEAN, ssha
out["labels"] = {**old["labels"], "refill_designed": {c["id"]: "R" for c in new_causes}}
out["date"] = "2026-12-14"
for k in ("params", "ignore", "build", "spares", "dropped", "adapter", "game", "rules"):
    assert out[k] == old[k], k
assert out["causes"][:15] == old["causes"] and out["support"][:5] == old["support"] and out["armed"][:15] == old["armed"]
assert len({int(c["oracle"]["bit"]) for c in out["causes"]}) == 18
txt = json.dumps(out, indent=1, ensure_ascii=False) + "\n"
open(OUT, "w", encoding="utf-8", newline="\n").write(txt)
print("wrote", OUT, len(txt), "build", bsha)
