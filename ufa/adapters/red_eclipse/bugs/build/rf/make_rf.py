r"""make_rf.py (refill red_eclipse RE-RF, 2026-12-15, BRIEF-NEWCAUSES-2026-12-14): writes the refill spec
ufa/adapters/red_eclipse/bugs/armed_set-refill-2026-12-14.json = the freeze7 spec (tag bugs-red_eclipse-freeze7, b9127040e) LOADED as it is,
its 50 causes and 11 support blocks unchanged and in order, plus 6 refill support blocks (RF-*) and 14 refill causes (RE-RF-R01..R07,
RE-RF-RP01..RP07), the build copies pointed at the NEW refill tree, and the armed lists extended. Design: bugs-work/rf/DESIGN-RE-RF-2026-12-14.md.
No new plugin: every gate and oracle type is a freeze7 type (custom_2026_12_07r RQ_KILL, RQ_HITN, RQ_TREL, RQ_PRE, RQ_PTSD; custom_2026_12_03
RE_KILW). usage: python -B make_rf.py [--sha <refill binary sha256>]
"""
import copy, json, subprocess, sys
from pathlib import Path

WT = Path(__file__).resolve().parents[2]
FROZEN_TAG, FROZEN_COMMIT = "bugs-red_eclipse-freeze7", "b9127040e6ed5c3d3e1764814a17ed696e9c3269"
FROZEN_REL = "ufa/adapters/red_eclipse/bugs/armed_set-2026-12-07-final7.json"
OUT_REL = "ufa/adapters/red_eclipse/bugs/armed_set-refill-2026-12-14.json"
RF_WIN = "D:/fps-slr/bugs-2026-12/red_eclipse/refill-2026-12-14/patchedrf/game"
RF_WSL = "/mnt/d/fps-slr/bugs-2026-12/red_eclipse/refill-2026-12-14/patchedrf/game"
SHA = sys.argv[sys.argv.index("--sha") + 1] if "--sha" in sys.argv else None

tc = subprocess.run(["git", "-C", str(WT), "rev-parse", f"{FROZEN_TAG}^{{commit}}"], capture_output=True, text=True, check=True).stdout.strip()
assert tc == FROZEN_COMMIT, tc
FZ = json.loads(subprocess.run(["git", "-C", str(WT), "show", f"{FROZEN_TAG}:{FROZEN_REL}"], capture_output=True, check=True).stdout)
assert len(FZ["causes"]) == 50 and len(FZ["support"]) == 11

K = lambda **kw: dict(type="RQ_KILL", weapons=["smg"], **kw)
HN = lambda n: {"type": "RQ_HITN", "weapons": ["smg"], "n": n}
TR = {"type": "RQ_TREL", "weapons": ["smg"]}
CAT = {"game": "arcade - arena (Xonotic)", "bug_id": 46, "truelove_type": "Event Occurrence", "source": "Truelove et al. 2021",
       "link": "https://arxiv.org/abs/2103.03997"}
CIT_KILL = ("kill credit server.cpp 4399-4403 (v->frags++ for a kill of another client); the agent spawns holding the smg (57 of 57 respawns "
            "and 36 of 36 episode starts on the freeze 6 live streams)")
CIT_DMG = "hostile damage to the agent at the hit site server.cpp 4278-4283 (m->lastpain), every other client is hostile in this free for all mode"
CIT_HIT = "hit damage server.cpp 4278-4283 (realdamage > 0, m != v), one damage_dealt event per hit"
CIT_REL = ("reload of an emptied magazine reloadevent::process server.cpp 4934-4953 needs the clip below capacity (game.h 867) and a store; "
           "the clip empties only by the agent's own shots (server.cpp 760, 4817)")
CIT_SCOPE = ("scope: the epoch since the agent's last spawn on both sides (spawnstate server.cpp 2308 clears the trackers, the gate starts a "
             "new epoch at each respawn step)")
CIT_PTS = "points credit givepoints server.cpp 2887-2894 (ci->points += points, N_POINTS to every client); pointlimit 0 by default (vars.h 301), so no score limit ends the match"

# R links: (name, gate kwargs, words)
LINK = {
    "L1": (dict(prev=100, revenge=15), "a second smg kill within 100 control steps that kills the client that damaged the agent within 15 steps"),
    "L2": (dict(prev=150, revenge=22), "a second smg kill within 150 control steps that kills the client that damaged the agent within 22 steps"),
    "L3": (dict(prev=75, revenge=8), "a second smg kill within 75 control steps that kills the client that damaged the agent within 8 steps"),
    "L4": (dict(third=200, react=15), "a third smg kill within 200 control steps, within 15 steps of hostile damage to the agent"),
    "L5": (dict(third=200, revenge=15), "a third smg kill within 200 control steps that kills the client that damaged the agent within 15 steps"),
    "L6": (dict(prev=100, react=4), "a second smg kill within 100 control steps, within 4 steps of hostile damage to the agent"),
    "L7": (dict(prev=150, burst=[3, 4]), "a second smg kill within 150 control steps that ends a burst of 3 distinct smg hit steps within 4 steps"),
}
# (id, class, link, prefix hit count or None, slot, oracle kind, value)
NEWC = [
    ("RE-RF-R01", "R", "L1", None, 50, "pts", 25),
    ("RE-RF-R02", "R", "L2", None, 51, "pts", 24),
    ("RE-RF-R03", "R", "L3", None, 52, "pts", 26),
    ("RE-RF-R04", "R", "L4", None, 53, "pts", 27),
    ("RE-RF-R05", "R", "L5", None, 54, "pts", 28),
    ("RE-RF-R06", "R", "L6", None, 55, "pts", 7),
    ("RE-RF-R07", "R", "L7", None, 56, "pts", 6),
    ("RE-RF-RP01", "RP", "L1", 3, 57, "kilw", 1 << 24),
    ("RE-RF-RP02", "RP", "L2", 5, 58, "kilw", 1 << 25),
    ("RE-RF-RP03", "RP", "L3", 10, 59, "kilw", 1 << 26),
    ("RE-RF-RP04", "RP", "L4", 3, 60, "kilw", 1 << 27),
    ("RE-RF-RP05", "RP", "L5", 10, 61, "kilw", 1 << 28),
    ("RE-RF-RP06", "RP", "L7", 5, 62, "kilw", 1 << 29),
    ("RE-RF-RP07", "RP", "L6", 8, 63, "pts", 29),
]
NEW = [c[0] for c in NEWC]


def ccond(kw):
    out = []
    if "react" in kw:
        out.append(f"ufa_q_react(cn, {kw['react']})")
    if "revenge" in kw:
        out.append(f"ufa_q_reactby(cn, m->clientnum, {kw['revenge']})")
    if "prev" in kw:
        out.append(f"ufa_q_prevkill(cn, 1) >= 0 && ufa_q_step() - ufa_q_prevkill(cn, 1) <= {kw['prev']}")
    if "third" in kw:
        out.append(f"ufa_q_prevkill(cn, 2) >= 0 && ufa_q_step() - ufa_q_prevkill(cn, 2) <= {kw['third']}")
    if "burst" in kw:
        out.append(f"ufa_q_hitsteps(cn, {kw['burst'][1]}, 0) >= {kw['burst'][0]}")
    return " && ".join(out)


causes = []
for cid, cls, lk, hn, slot, ok, val in NEWC:
    kw, words = LINK[lk]
    rl = K(**kw)
    if cls == "R":
        gate, qpre, title = rl, [], words
    else:
        qpre = [HN(hn), copy.deepcopy(TR)]
        gate = {"type": "chain", "strict": False, "within_s": 0, "links": [{"type": "RQ_PRE", "links": copy.deepcopy(qpre)}, rl]}
        title = f"after {hn} distinct smg hit steps then reloading an emptied smg since spawn, {words}"
    cond = "weap == W_SMG && " + ccond(kw) + (f" && ufa_q_ready({slot}, cn, 2)" if cls == "RP" else "") + f" && ufa_q_once({slot}, cn)"
    if ok == "pts":
        act = f"givepoints(v, (1<<{val}), true, false);"
        oracle = {"type": "RQ_PTSD", "shift": val, "width": 1}
        title += f", awards 2^{val} extra points"
    else:
        act = f"{{ v->frags += {val}; v->totalfrags += {val}; v->localtotalfrags += {val}; }}"
        oracle = {"type": "RE_KILW", "weapons": ["smg"], "dir": "over", "bit": val, "of": {"type": "KIL"}}
        title += f", is credited an extra {val} frags"
    block = (f'                if(ufa_bug("{cid}") && v->actortype == A_PLAYER && v->clientnum >= 0 && v->clientnum < 256)\n'
             f'                {{ int cn = v->clientnum; if({cond}) {act} }}')
    cit = ([CIT_HIT, CIT_REL] if cls == "RP" else []) + [CIT_KILL] + ([CIT_DMG] if ("react" in kw or "revenge" in kw) else []) \
        + ([CIT_HIT] if "burst" in kw and cls == "R" else []) + ([CIT_PTS] if ok == "pts" else []) + [CIT_SCOPE]
    causes.append({"id": cid, "archetype": "KIL", "class": cls, "tier": "C", "title": title, "catalogue": dict(CAT), "gate": gate,
                   "oracle": oracle, "citations": cit,
                   "patch": [{"file": "game/server.cpp", "anchor": "                v->frags++;", "where": "after", "block": block}],
                   "q_slot": slot, "q_prefix": qpre, "origin": "refill-2026-12-14", "class_old": None,
                   "refill_link": lk})

rp = [c for c in NEWC if c[1] == "RP"]
on = " || ".join(f'ufa_bug("{c}")' for c in NEW)
SUP = [
    {"id": "RF-GUARD", "file": "game/ufa_hook.cpp", "anchor": "static int ufa_reset_lastmillis = 0;", "where": "after", "block":
     "// UFA refill RE-RF (2026-12-14 brief, built 2026-12-15): support for the 14 refill causes, written only while one of them is armed.\n"
     "// They read the freeze7 exact step trackers (GUARD-Q: damage, smg hit and smg kill steps since spawn, written while a freeze7 r17\n"
     "// cause is armed, which is always so: the refill armed list is the frozen 33 plus these 14) and use chain and once slots 50..63\n"
     "// of those trackers (freeze7 uses 0..49). The emptied smg reload prefix link is marked at reloadevent in this step\n"
     "// (ufa_rf_relpend, own pending mask) and advances at the step boundary only if the agent is alive there, the freeze7 r18 rule.\n"
     "static int ufa_rf_rp[256];\n"
     "bool ufa_rfon()\n{\n    static int c = -1;\n    if(c < 0) c = (" + on + ") ? 1 : 0;\n    return c == 1;\n}\n"
     "void ufa_rf_relpend(int cn, int weap) { if(cn >= 0 && cn < 256 && weap >= 0 && weap < 30) ufa_rf_rp[cn] |= 1 << weap; }\n"
     "static void ufa_rf_bset() { loopi(256) ufa_rf_rp[i] = 0; }\n"
     "static void ufa_rf_bound()\n{\n    gameent &p = *game::player1;\n    int cn = p.clientnum, a = p.state == CS_ALIVE ? 1 : 0;\n"
     "    if(a && cn >= 0 && cn < 256 && (ufa_rf_rp[cn] & (1 << W_SMG)))\n    {\n"
     + "".join(f'        if(ufa_bug("{c[0]}")) ufa_q_adv({c[4]}, cn, 1);\n' for c in rp) +
     "    }\n    loopi(256) ufa_rf_rp[i] = 0;\n}"},
    {"id": "RF-GUARD-H", "file": "game/game.h", "anchor": "#define MAXNAMELEN 24", "where": "after", "block":
     "extern bool ufa_rfon();\nextern void ufa_rf_relpend(int cn, int weap);"},
    {"id": "RF-GEN", "file": "game/ufa_hook.cpp", "anchor": "                ufa_step_index = 0;", "where": "after", "block":
     "                if(ufa_rfon()) ufa_rf_bset();"},
    {"id": "RF-BOUND", "file": "game/ufa_hook.cpp", "anchor": "                ufa_step_index++;", "where": "before", "block":
     "                if(ufa_rfon()) ufa_rf_bound();"},
    {"id": "RF-HIT", "file": "game/server.cpp",
     "anchor": "        if(smode) smode->dodamage(m, v, realdamage, hurt, weap, realflags, material, hitpush, hitvel, dist);", "where": "before", "block":
     "        if(ufa_rfon() && m != v && realdamage > 0 && hitdealt(realflags) && m->clientnum >= 0 && m->clientnum < 256 && v->clientnum >= 0 && v->clientnum < 256 && v->actortype == A_PLAYER && weap == W_SMG)\n"
     "        {\n            int cn = v->clientnum, hn = ufa_q_hn(cn);\n"
     + "".join(f'            if(ufa_bug("{c[0]}") && hn >= {c[3]}) ufa_q_adv({c[4]}, cn, 0);\n' for c in rp) + "        }"},
    {"id": "RF-REL", "file": "game/server.cpp", "anchor": "        ci->weapload[weap][W_A_CLIP] = diff;", "where": "before", "block":
     "        if(ufa_rfon() && ci->actortype == A_PLAYER && oldammo == 0 && ammoadd > 0 && ci->clientnum >= 0 && ci->clientnum < 256)\n"
     "        {\n            ufa_rf_relpend(ci->clientnum, weap);\n        }"},
]

S = copy.deepcopy(FZ)
S["support"] = FZ["support"] + SUP
S["causes"] = FZ["causes"] + causes
S["armed_frozen"] = copy.deepcopy(FZ["armed"])
S["armed"] = {"R": FZ["armed"]["R"] + [c for c in NEW if "-R0" in c], "P": list(FZ["armed"]["P"]), "RP": FZ["armed"]["RP"] + [c for c in NEW if "-RP" in c]}
S["refill"] = {"date": "2026-12-14 brief, 2026-12-15 build", "base_tag": FROZEN_TAG, "base_commit": FROZEN_COMMIT, "base_spec": FROZEN_REL,
               "new": NEW, "classes": {c[0]: c[1] for c in NEWC}, "design": "bugs-work/rf/DESIGN-RE-RF-2026-12-14.md",
               "launch_order": "armed R, then P, then RP (the freeze7 driver's order); the frozen 33 keep their places inside each class list"}
S["copies"] = {"hook_only": FZ["copies"]["hook_only"], "patched": RF_WIN + "/src", "sabotage": RF_WIN + "/src"}
S["launch"]["builds"]["patched"] = {"game_dir": RF_WSL, "home_dir": RF_WSL.rsplit("/", 1)[0] + "/home"}
S["launch"]["builds"]["sabotage"] = dict(S["launch"]["builds"]["patched"])
S["builds"]["patchedrf"] = {"sha256": SHA, "file": RF_WSL + "/bin/redeclipse_ufa", "game_dir": RF_WSL,
                            "note": "the refill binary (frozen 50 causes plus the 14 RE-RF causes); patched20 above is the frozen freeze7 binary, unchanged"}
S["_note"] = FZ["_note"] + " | REFILL 2026-12-15 (RE-RF): see bugs-work/rf/make_rf.py and DESIGN-RE-RF-2026-12-14.md; copies and launch builds point at the refill tree."
assert S["causes"][:50] == FZ["causes"] and S["support"][:11] == FZ["support"] and S["final"] == FZ["final"]
(WT / OUT_REL).write_text(json.dumps(S, indent=1) + "\n", encoding="utf-8")
sys.path.insert(0, str(WT))
from ufa.bugs.spec import load_armed_set, validate_armed_set   # noqa: E402
a = load_armed_set(WT / OUT_REL, catalogue=r"C:\Users\wasif\Documents\GitHub\thesis-bug-study\catalog\bugs-with-sources.csv")
w = validate_armed_set(a, catalogue=r"C:\Users\wasif\Documents\GitHub\thesis-bug-study\catalog\bugs-with-sources.csv")
print("spec written", OUT_REL, "causes", len(a.causes), "armed", sum(len(v) for v in S["armed"].values()),
      "new warnings", [x for x in w if "RE-RF" in x])
