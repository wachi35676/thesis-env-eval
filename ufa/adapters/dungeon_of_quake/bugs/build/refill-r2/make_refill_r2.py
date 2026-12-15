"""Write the ROUND 2 refill spec ufa/adapters/dungeon_of_quake/bugs/armed_set-refill2-2026-12-15.json (D173): the round 1 refill spec of tag
bugs-dungeon_of_quake-refill-v1-2026-12-14 with every support block and cause UNCHANGED, plus four DQ8RF2 support blocks and the 17
DQ8-RF2-* causes. Armed = frozen 12 + round 1 11 + round 2 17 = 40 ids (no confirmed spare exists for this game).

  python bugs-work/refill-r2/make_refill_r2.py [--build-sha <sha256 UFAHK.dll> --source-sha <sha256 ufahk.c>]
"""
import argparse
import copy
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TAG = "bugs-dungeon_of_quake-refill-v1-2026-12-14"
R1_REL = "ufa/adapters/dungeon_of_quake/bugs/armed_set-refill-2026-12-14.json"
OUT_REL = "ufa/adapters/dungeon_of_quake/bugs/armed_set-refill2-2026-12-15.json"
GEN = "bugs-work/refill-r2/make_refill_r2.py"
DESIGN = "bugs-work/refill-r2/DESIGN-DQ8-RF2-2026-12-15.md"
R2_ROOT = "/root/ufa-R00105/rf1215r2"
WIN = "D:/fps-slr/bugs-2026-12/dungeon_of_quake/refill-2026-12-15-r2"

EVALFN = r"""/* DQ8RF2 round 2 refill set (D173, 2026-12-15): the same definition as custom_refill2_2026_12_15.py. Runs BEFORE ufa8rf_eval and
   ufa8_eval, so the step's facts (ufa8_sh, ufa8_sk, ufa8_nk, ufa8_np, ufa8_dmg, ufa8_end) are still set and the frozen histories
   (ufa8_pk, ufa8_rpk, ufa8_le, ufa8_lk) hold earlier steps only. Reads the state send_state prints. Writes nothing of the game except the
   high bits of framespassed of armed causes whose gate passed, for the printing of this step's state only (DQ8RF2-CLEAR). */
static int ufa8rf2_h1, ufa8rf2_h2, ufa8rf2_up;                       /* step ends in a row: machinegun carry, laser carry, upper platform */
static int ufa8rf2_fallm, ufa8rf2_falll, ufa8rf2_up5l;               /* life flags, earlier steps */
static int ufa8rf2_ca, ufa8rf2_cb, ufa8rf2_cc, ufa8rf2_cd;           /* the conditions of P01 to P04 held at an earlier step of this life */
static int ufa8rf2_p[17], ufa8rf2_mark;
static void ufa8rf2_life(void) {
    ufa8rf2_h1 = ufa8rf2_h2 = ufa8rf2_up = 0;
    ufa8rf2_fallm = ufa8rf2_falll = ufa8rf2_up5l = 0;
    ufa8rf2_ca = ufa8rf2_cb = ufa8rf2_cc = ufa8rf2_cd = 0;
}
static void ufa8rf2_reset(void) { ufa8rf2_life(); memset(ufa8rf2_p, 0, sizeof ufa8rf2_p); }
static void ufa8rf2_eval(void) {
    int *am = PTR(int, V_AMMO);
    memset(ufa8rf2_p, 0, sizeof ufa8rf2_p);
    if (ufa8_end) { ufa8rf2_life(); return; }
    int gun = (int)AT(int64_t, V_GUN), ground = AT(uint8_t, V_GROUND) & 1;
    int hit = 0, k40 = 0, k60 = 0;
    for (int i = 0; i < U8N; i++) {
        if (ufa8_sh[i]) hit = 1;
        if (ufa8_sk[i]) { long long d2 = ufa8_d2(i); if (d2 >= U8D40) k40 = 1; if (d2 >= U8D60) k60 = 1; }
    }
    ufa8rf2_h1 = gun == 1 && am[1] > 0 ? ufa8rf2_h1 + 1 : 0;
    ufa8rf2_h2 = gun == 2 && am[2] > 0 ? ufa8rf2_h2 + 1 : 0;
    ufa8rf2_up = ground && ufa8_fix(PTR(V3, V_POS)->y, 5) > 0 ? ufa8rf2_up + 1 : 0;
    int a = ufa8_pk[1] && ufa8rf2_h1 >= 15;
    int b = ufa8rf2_fallm && am[1] >= 128;
    int c = ufa8_pk[2] && ufa8rf2_h2 >= 15;
    int d = ufa8_pk[1] && ufa8rf2_up >= 15;
    int nk = ufa8_nk >= 1;
    int kf15 = nk && ufa8_within(ufa8_le, 15), kf8 = nk && ufa8_within(ufa8_le, 8), k2 = nk && ufa8_within(ufa8_lk, 30);
    int hair = hit && !ground && ufa8_within(ufa8_le, 15);
    ufa8rf2_p[0] = a;                                                          /* DQ8-RF2-P01 */
    ufa8rf2_p[1] = b;                                                          /* DQ8-RF2-P02 */
    ufa8rf2_p[2] = c;                                                          /* DQ8-RF2-P03 */
    ufa8rf2_p[3] = d;                                                          /* DQ8-RF2-P04 */
    ufa8rf2_p[4] = ufa8rf2_up5l && am[2] >= 18;                                /* DQ8-RF2-P05 */
    ufa8rf2_p[5] = (ufa8_rpk[1] || ufa8_rpk[2]) && (ufa8rf2_h1 >= 15 || ufa8rf2_h2 >= 15);   /* DQ8-RF2-P06 */
    ufa8rf2_p[6] = ufa8rf2_falll && ufa8rf2_h2 >= 15;                          /* DQ8-RF2-P07 */
    ufa8rf2_p[7] = ufa8_pk[1] && am[0] >= 32;                                  /* DQ8-RF2-P08 */
    ufa8rf2_p[8] = ufa8rf2_ca && k60;                                          /* DQ8-RF2-RP01 */
    ufa8rf2_p[9] = ufa8rf2_ca && nk && !ground;                                /* DQ8-RF2-RP02 */
    ufa8rf2_p[10] = ufa8rf2_cb && kf15;                                        /* DQ8-RF2-RP03 */
    ufa8rf2_p[11] = ufa8rf2_cb && k2;                                          /* DQ8-RF2-RP04 */
    ufa8rf2_p[12] = ufa8rf2_cc && kf8;                                         /* DQ8-RF2-RP05 */
    ufa8rf2_p[13] = ufa8rf2_cc && hair;                                        /* DQ8-RF2-RP06 */
    ufa8rf2_p[14] = ufa8rf2_cc && k2;                                          /* DQ8-RF2-RP07 */
    ufa8rf2_p[15] = ufa8rf2_cd && kf15;                                        /* DQ8-RF2-RP08 */
    ufa8rf2_p[16] = ufa8rf2_cd && k40;                                         /* DQ8-RF2-RP09 */
    /* history, after the evaluation of the step */
    ufa8rf2_ca |= a; ufa8rf2_cb |= b; ufa8rf2_cc |= c; ufa8rf2_cd |= d;
    if (ufa8_dmg & 2) { ufa8rf2_fallm |= ufa8_pk[1]; ufa8rf2_falll |= ufa8_pk[2]; }
    if (ufa8_pk[2] && ufa8rf2_up >= 5) ufa8rf2_up5l = 1;
}
static void ufa8rf2_set(int i) { AT(int64_t, V_FRAMES) |= 1LL << (32 + i); ufa8rf2_mark = 1; }"""
RESET = "    ufa8rf2_reset();"
EVAL = "    ufa8rf2_eval();"
CLEAR = "    if (ufa8rf2_mark) { AT(int64_t, V_FRAMES) &= 0xFFFFFFFFLL; ufa8rf2_mark = 0; }"
STATE = "    yaw_rate = pitch_rate = 0;\n    send_state();"

A = "after the agent carried the machinegun with ammunition at 15 step ends in a row in the life it picked it up"
B = "after a fall return survived with the machinegun's full load of 128, in the life the machinegun was picked up"
C = "after the agent carried the laser rifle with ammunition at 15 step ends in a row in the life it picked it up"
D = "after the agent, machinegun picked up, stood on the upper platform at 15 step ends in a row, same life"
# id, class, tier, archetype, family, title
NEW = [
    ("DQ8-RF2-P01", "P", "simple", "WSW", "machinegun carried",
     "the machinegun, picked up in this life, is in hand with ammunition at 15 step ends in a row"),
    ("DQ8-RF2-P02", "P", "complex", "PKR", "fall return with the full machinegun load",
     "after the machinegun pickup and a later fall below the map with its return, the machinegun still holds its full 128, same life"),
    ("DQ8-RF2-P03", "P", "simple", "WSW", "laser rifle carried",
     "the laser rifle, picked up in this life, is in hand with ammunition at 15 step ends in a row"),
    ("DQ8-RF2-P04", "P", "complex", "PKR", "machinegun brought to the upper platform",
     "after the machinegun pickup the agent stands on the upper platform at 15 step ends in a row, same life"),
    ("DQ8-RF2-P05", "P", "complex", "PKR", "laser rifle kept full on the upper platform",
     "after the laser rifle pickup and then 5 step ends in a row on the upper platform, the laser rifle still holds its full 18, same life"),
    ("DQ8-RF2-P06", "P", "complex", "WSW", "re-armed after a death",
     "in a life after one in which a machinegun or laser rifle was picked up, one of the two is in hand with ammunition at 15 step ends in a row"),
    ("DQ8-RF2-P07", "P", "complex", "WSW", "laser rifle carried after a fall return",
     "after the laser rifle pickup and a later fall return, the laser rifle is in hand with ammunition at 15 step ends in a row, same life"),
    ("DQ8-RF2-P08", "P", "simple", "PKR", "machinegun taken with the shotgun load untouched",
     "after the machinegun pickup the shotgun still holds its starting 32, same life"),
    ("DQ8-RF2-RP01", "RP", "complex", "KIL", "machinegun carried, then a long range kill", A + ", an own kill at 60 units or more"),
    ("DQ8-RF2-RP02", "RP", "complex", "KIL", "machinegun carried, then an airborne kill", A + ", an own kill while the agent is off the ground"),
    ("DQ8-RF2-RP03", "RP", "complex", "KIL", "full load fall return, then a kill under fire",
     B + ", an own kill within 15 steps after enemy attack damage"),
    ("DQ8-RF2-RP04", "RP", "complex", "KIL", "full load fall return, then a quick second kill", B + ", an own kill within 30 steps after another"),
    ("DQ8-RF2-RP05", "RP", "complex", "KIL", "laser carried, then an immediate return kill",
     C + ", an own kill within 8 steps after enemy attack damage"),
    ("DQ8-RF2-RP06", "RP", "complex", "DMG", "laser carried, then an airborne hit under fire",
     C + ", an own hit while off the ground within 15 steps after enemy attack damage"),
    ("DQ8-RF2-RP07", "RP", "complex", "KIL", "laser carried, then a quick second kill", C + ", an own kill within 30 steps after another"),
    ("DQ8-RF2-RP08", "RP", "complex", "KIL", "upper platform, then a kill under fire", D + ", an own kill within 15 steps after enemy attack damage"),
    ("DQ8-RF2-RP09", "RP", "complex", "KIL", "upper platform, then a ranged kill", D + ", an own kill at 40 units or more"),
]
PREFIX_OF = {"DQ8-RF2-RP01": "DQ8-RF2-P01", "DQ8-RF2-RP02": "DQ8-RF2-P01", "DQ8-RF2-RP03": "DQ8-RF2-P02", "DQ8-RF2-RP04": "DQ8-RF2-P02",
             "DQ8-RF2-RP05": "DQ8-RF2-P03", "DQ8-RF2-RP06": "DQ8-RF2-P03", "DQ8-RF2-RP07": "DQ8-RF2-P03", "DQ8-RF2-RP08": "DQ8-RF2-P04",
             "DQ8-RF2-RP09": "DQ8-RF2-P04"}
P_KIND = {
    "DQ8-RF2-P01": ["counter", "pickup, then the gun kept in hand for 15 step ends in a row"],
    "DQ8-RF2-P02": ["other", "pickup, then a fall below the map survived, then the gun's load found untouched"],
    "DQ8-RF2-P03": ["counter", "pickup, then the gun kept in hand for 15 step ends in a row"],
    "DQ8-RF2-P04": ["counter", "pickup, then 15 step ends in a row standing in the upper zone"],
    "DQ8-RF2-P05": ["other", "pickup, then a short stay (5 step ends) in the upper zone, then the gun's load found untouched"],
    "DQ8-RF2-P06": ["other", "an armed life lost, then a gun picked up again and kept in hand for 15 step ends in a row"],
    "DQ8-RF2-P07": ["other", "pickup, then a fall below the map survived, then the gun kept in hand for 15 step ends in a row"],
    "DQ8-RF2-P08": ["other", "pickup reached with the other gun's load untouched"],
}
P_KIND.update({rp: [P_KIND[p][0], "prefix " + p + ": " + P_KIND[p][1]] for rp, p in PREFIX_OF.items()})
SRC = ("DQ8RF2 evaluator over the step's own hook events and the step end state (custom_refill2_2026_12_15.py, ufahk.c support DQ8RF2-EVALFN, "
       "run before the round 1 and frozen evaluators); windows and counts in control steps; design " + DESIGN)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-sha")
    ap.add_argument("--source-sha")
    a = ap.parse_args()
    spec = json.loads(subprocess.run(["git", "-C", str(ROOT), "show", f"{TAG}:{R1_REL}"], capture_output=True, check=True).stdout)
    r1 = copy.deepcopy(spec)
    assert len(r1["armed"]) == 23 and len(NEW) == 17 and set(P_KIND) == {n[0] for n in NEW}
    spec["date"] = "2026-12-15 ROUND 2 REFILL (D173): the round 1 refill set (tag " + TAG + ", unchanged) plus 17 new causes DQ8-RF2-*"
    spec["refill2"] = {"brief": r"D:\wt\core-reflex\analysis\bugfix-2026-12-13\refill (BRIEF-NEWCAUSES-2026-12-14.md and the round 2 addendum)",
                       "design": DESIGN, "generator": GEN, "round1_spec": f"{TAG}:{R1_REL}", "round1_armed": list(r1["armed"]),
                       "new": [n[0] for n in NEW], "engine_frames_bits": {n[0]: 32 + i for i, n in enumerate(NEW)},
                       "p_kind": {k: v[0] for k, v in P_KIND.items()}, "p_kind_why": {k: v[1] for k, v in P_KIND.items()},
                       "note": "the round 2 source minus the DQ8RF2 and DQ8-RF2 blocks equals the round 1 refill source (sha256 79f84161...)"}
    spec["plugins"] = list(spec["plugins"]) + ["ufa.adapters.dungeon_of_quake.bugs.custom_refill2_2026_12_15"]
    spec["build"] = {"cmd": ["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c",
                             "sed 's/\\r$//' /mnt/d/wt/bugs-dungeon_of_quake-refill/bugs-work/refill-r2/build_tree_refill_r2.sh | bash -s -- \"$0\"",
                             "{tree}"], "cwd": "{tree}"}
    spec["copies"] = {"hook_only": r1["copies"]["hook_only"], "patched": f"{WIN}/tree/patched"}
    spec["launch"]["builds"]["patched"] = {"game_dir": f"{R2_ROOT}/patched/game", "wine_prefix": "/root/ufa-R00105/bugs1203/wp"}
    spec["round1_builds"] = r1["builds"]
    spec["builds"] = {"hook_only": r1["builds"]["hook_only"],
                      "patched": {"sha256": a.build_sha, "file": f"{R2_ROOT}/patched/game/UFAHK.dll", "game_dir": f"{R2_ROOT}/patched/game",
                                  "dq_ufa_exe_sha256": r1["builds"]["patched"]["dq_ufa_exe_sha256"], "source_sha256": a.source_sha,
                                  "source": f"{WIN}/tree/patched/ufahk.c", "windows_copy": f"{WIN}/UFAHK.dll"}}
    spec["armed"] = list(r1["armed"]) + [n[0] for n in NEW]
    assert len(",".join(spec["armed"])) < 1000                     # the hook's guard list holds 1022 characters
    spec["support"] = list(spec["support"]) + [
        {"id": "DQ8RF2-EVALFN", "file": "ufahk.c", "anchor": "static char sb[1 << 17];", "where": "before", "block": EVALFN},
        {"id": "DQ8RF2-RESET", "file": "ufahk.c", "anchor": '    strcpy(last_id, "unknown"); last_src = "unknown";', "where": "after",
         "block": RESET},
        {"id": "DQ8RF2-EVAL", "file": "ufahk.c", "anchor": "    if (--frames_left > 0) { apply_frame(); return TRUE; }", "where": "after",
         "block": EVAL},
        {"id": "DQ8RF2-CLEAR", "file": "ufahk.c", "anchor": STATE, "where": "after", "block": CLEAR},
    ]
    cat = copy.deepcopy(spec["causes"][0]["catalogue"])
    for i, (cid, k, tier, arch, fam, title) in enumerate(NEW):
        gate = {"type": "DQ8RF2", "cause": cid, "source": SRC}
        if k == "RP":
            gate = {"type": "chain", "links": [{"type": "DQ8RF2", "cause": cid, "part": "prefix"}, {"type": "DQ8RF2", "cause": cid}],
                    "r_link": {"type": "DQ8RF2", "cause": cid, "part": "r"}, "source": SRC}
        c = {
            "id": cid, "archetype": arch, "family": fam, "class": k, "tier": tier, "refill": True, "refill_round": 2,
            "title": f"{title}: the printed frame counter carries bit {32 + i}",
            "adapter_side": True, "catalogue": cat, "gate": gate,
            "oracle": {"type": "DQ8RF2_BIT", "idx": i,
                       "source": f"extra.engine_frames bit {32 + i}: the hook sets it in framespassed just before it prints the step's state and "
                                 "removes it just after; the game's own count stays below 2**32"},
            "patch": [{"file": "ufahk.c", "anchor": STATE, "where": "before",
                       "block": f"    if (ufa8_armed(\"{cid}\") && ufa8rf2_p[{i}]) ufa8rf2_set({i});"}],
            "p_kind": P_KIND[cid][0], "p_kind_why": P_KIND[cid][1],
        }
        if k == "RP":
            c["prefix_cause"] = PREFIX_OF[cid]
        spec["causes"].append(c)
    for key in ("causes", "support"):
        assert spec[key][:len(r1[key])] == r1[key]
    (ROOT / OUT_REL).write_text(json.dumps(spec, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", OUT_REL, "armed", len(spec["armed"]), "chars", len(",".join(spec["armed"])))


if __name__ == "__main__":
    main()
