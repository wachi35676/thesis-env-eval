"""Write the REFILL spec ufa/adapters/dungeon_of_quake/bugs/armed_set-refill-2026-12-14.json (refill by adding, D164, brief
BRIEF-NEWCAUSES-2026-12-14.md): the frozen spec armed_set_2026-12-08.json of tag bugs-dungeon_of_quake-freeze2 with every frozen support
block and cause UNCHANGED, plus four refill support blocks and 11 refill causes DQ8-RF-*. Armed = the frozen 12 + the 11 new ids.
Build paths point at NEW folders (never the frozen b1208 builds or the trees/patched8 copy).

  python bugs-work/refill/make_refill.py [--build-sha <sha256 of the refill UFAHK.dll> --source-sha <sha256 of the refill ufahk.c>]
"""
import argparse
import copy
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TAG = "bugs-dungeon_of_quake-freeze2"
FROZEN_REL = "ufa/adapters/dungeon_of_quake/bugs/armed_set_2026-12-08.json"
OUT_REL = "ufa/adapters/dungeon_of_quake/bugs/armed_set-refill-2026-12-14.json"
GEN = "bugs-work/refill/make_refill.py"
DESIGN = "bugs-work/refill/DESIGN-DQ8-RF-2026-12-14.md"
RF_ROOT = "/root/ufa-R00105/rf1214"
WIN = "D:/fps-slr/bugs-2026-12/dungeon_of_quake/refill-2026-12-14"

DEFS = r"""/* DQ8RF refill set (refill by adding, D164, 2026-12-14/15). State of the refill evaluator, beside the frozen DQ8 one (whose blocks
   are unchanged). Reads only what the frozen recorder and evaluator keep plus the gun of each own kill per enemy; writes nothing of
   the game except the deadCount bits of armed refill causes whose gate passed. No allocation, no random, no clock. */
static unsigned char ufa8rf_skg[U8N];      /* this step: own kills per enemy, one bit per gun (1 shotgun, 2 machinegun, 4 laser) */
static int ufa8rf_mgh, ufa8rf_lzam;        /* life: an own machinegun hit after the machinegun pickup; a laser pickup after it */
static int ufa8rf_p[23];                   /* gate result per bit index b (deadCount bit 8 + b); only refill indexes are set */
static void ufa8rf_rec(const char *t, const char *src, const char *tgt, double amt, const char *d) {
    (void)amt;
    if (!strcmp(src, "player") && !strcmp(t, "kill")) {
        int i = ufa8_idx(tgt);
        if (i >= 0) ufa8rf_skg[i] |= 1 << ufa8_gun(d);
    }
}"""

REC = "    ufa8rf_rec(t, src, tgt, amt, detail);"

EVALFN = r"""/* DQ8RF: a new run at every episode reset */
static void ufa8rf_reset(void) {
    memset(ufa8rf_skg, 0, sizeof ufa8rf_skg);
    ufa8rf_mgh = ufa8rf_lzam = 0;
    memset(ufa8rf_p, 0, sizeof ufa8rf_p);
}
/* DQ8RF step end evaluator, the same definition as custom_refill_2026_12_14.py. Runs BEFORE ufa8_eval, so the step's facts
   (ufa8_sh, ufa8_nk, ufa8_kg, ufa8_nh, ufa8_np, ufa8_end) are still set and the frozen life history (ufa8_le, ufa8_pk, ufa8_pk2,
   ufa8_ht, ufa8_pam) holds earlier steps only. */
static void ufa8rf_eval(void) {
    int *am = PTR(int, V_AMMO);
    memset(ufa8rf_p, 0, sizeof ufa8rf_p);
    if (ufa8_end) {
        ufa8rf_mgh = ufa8rf_lzam = 0;
    } else {
        int nh = 0, mgh = 0, lzh = 0, sgtrack = 0;
        for (int i = 0; i < U8N; i++) {
            if (ufa8_sh[i]) { nh++; if (ufa8_sh[i] & 2) mgh = 1; if (ufa8_sh[i] & 4) lzh = 1; }
            if ((ufa8rf_skg[i] & 1) && ufa8_ht[i][1] >= tick - 15) sgtrack = 1;
        }
        int r01 = (ufa8_kg & 1) && ufa8_within(ufa8_le, 15);
        int r03 = ufa8_nh && ufa8_within(ufa8_le, 15);
        int fr01 = nh >= 2 && ufa8_nk >= 1;
        int p01 = ufa8_pk[1] && mgh;
        ufa8rf_p[15] = r01;                          /* DQ8-RF-R01 */
        ufa8rf_p[16] = sgtrack;                      /* DQ8-RF-R02 */
        ufa8rf_p[17] = r03;                          /* DQ8-RF-R03 */
        ufa8rf_p[18] = p01;                          /* DQ8-RF-P01 */
        ufa8rf_p[19] = ufa8_pk2 && mgh;              /* DQ8-RF-P02 */
        ufa8rf_p[20] = ufa8_pk[2] && lzh;            /* DQ8-RF-P03 */
        ufa8rf_p[21] = ufa8rf_lzam && mgh;           /* DQ8-RF-P04 */
        ufa8rf_p[22] = ufa8rf_mgh && r01;            /* DQ8-RF-RP01 */
        ufa8rf_p[4] = ufa8rf_mgh && fr01;            /* DQ8-RF-RP02 */
        ufa8rf_p[9] = ufa8rf_mgh && r03;             /* DQ8-RF-RP03 */
        ufa8rf_p[10] = ufa8rf_mgh && sgtrack;        /* DQ8-RF-RP04 */
        /* history, after the evaluation of the step */
        if (p01) ufa8rf_mgh = 1;
        if (ufa8_np && am[2] > ufa8_pam[2] && ufa8_pk[1]) ufa8rf_lzam = 1;
    }
    memset(ufa8rf_skg, 0, sizeof ufa8rf_skg);
}"""

RESET = "    ufa8rf_reset();"
EVAL = "    ufa8rf_eval();"

# id, b, class, tier, archetype, family, title
NEW = [
    ("DQ8-RF-R01", 15, "R", "simple", "KIL", "shotgun kill under fire",
     "an agent shotgun kill within 15 control steps after an enemy attack hurt the agent"),
    ("DQ8-RF-R02", 16, "R", "complex", "KIL", "shotgun kill after sustained tracking",
     "an agent shotgun kill of an enemy it also hit in two earlier distinct steps, the older within 15 control steps"),
    ("DQ8-RF-R03", 17, "R", "simple", "PKR", "health pickup under fire",
     "an agent health pickup within 15 control steps after an enemy attack hurt the agent"),
    ("DQ8-RF-P01", 18, "P", "simple", "DMG", "machinegun hit",
     "an agent machinegun hit after the machinegun pickup in the same life"),
    ("DQ8-RF-P02", 19, "P", "complex", "DMG", "machinegun re-armed after death, hit",
     "an agent machinegun hit in a life where the machinegun was picked up after it had been picked up in an earlier life"),
    ("DQ8-RF-P03", 20, "P", "simple", "DMG", "laser rifle hit",
     "an agent laser rifle hit after the laser rifle pickup in the same life"),
    ("DQ8-RF-P04", 21, "P", "complex", "WSW", "machinegun back in hand after the laser pickup",
     "an agent machinegun hit after a laser rifle pickup that followed the machinegun pickup in the same life"),
    ("DQ8-RF-RP01", 22, "RP", "complex", "KIL", "machinegun hit, then a shotgun kill under fire",
     "after an agent machinegun hit that followed the machinegun pickup, a shotgun kill within 15 control steps after enemy attack damage, same life"),
    ("DQ8-RF-RP02", 4, "RP", "complex", "KIL", "machinegun hit, then a multi target kill step",
     "after an agent machinegun hit that followed the machinegun pickup, a step that hits two or more distinct enemies and kills one, same life"),
    ("DQ8-RF-RP03", 9, "RP", "complex", "PKR", "machinegun hit, then a health pickup under fire",
     "after an agent machinegun hit that followed the machinegun pickup, a health pickup within 15 control steps after enemy attack damage, same life"),
    ("DQ8-RF-RP04", 10, "RP", "complex", "KIL", "machinegun hit, then a shotgun kill after sustained tracking",
     "after an agent machinegun hit that followed the machinegun pickup, a shotgun kill of an enemy hit in two earlier distinct steps within 15 control steps, same life"),
]
R_LINK_OF = {"DQ8-RF-RP01": "DQ8-RF-R01", "DQ8-RF-RP02": "DQ8-R01", "DQ8-RF-RP03": "DQ8-RF-R03", "DQ8-RF-RP04": "DQ8-RF-R02"}
SRC = ("DQ8RF evaluator over the step's own hook events and the step end state (custom_refill_2026_12_14.py, ufahk.c support "
       "DQ8RF-EVALFN, run before the frozen DQ8 evaluator); windows in control steps (the hook's tick); design table " + DESIGN)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-sha")
    ap.add_argument("--source-sha")
    a = ap.parse_args()
    spec = json.loads(subprocess.run(["git", "-C", str(ROOT), "show", f"{TAG}:{FROZEN_REL}"], capture_output=True, check=True).stdout)
    fro = copy.deepcopy(spec)
    frozen_armed = list(spec["armed"])
    assert len(frozen_armed) == 12
    spec["date"] = "2026-12-14/15 REFILL (D164): the frozen DQ8 set (tag bugs-dungeon_of_quake-freeze2, unchanged) plus 11 new causes DQ8-RF-*"
    spec["refill"] = {"brief": r"D:\wt\core-reflex\analysis\bugfix-2026-12-13\refill\BRIEF-NEWCAUSES-2026-12-14.md", "design": DESIGN,
                      "generator": GEN, "frozen_spec": f"{TAG}:{FROZEN_REL}", "frozen_armed": frozen_armed,
                      "new": [n[0] for n in NEW], "bits": {n[0]: 8 + n[1] for n in NEW},
                      "note": "frozen support blocks and causes are byte for byte the frozen ones; the refill source minus the DQ8RF and "
                              "DQ8-RF blocks equals the frozen patched8 source (sha256 ffed7528...)"}
    spec["plugins"] = list(spec["plugins"]) + ["ufa.adapters.dungeon_of_quake.bugs.custom_refill_2026_12_14"]
    spec["build"] = {"cmd": ["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c",
                             "sed 's/\\r$//' /mnt/d/wt/bugs-dungeon_of_quake-refill/bugs-work/refill/build_tree_refill.sh | bash -s -- \"$0\"",
                             "{tree}"], "cwd": "{tree}"}
    spec["copies"] = {"hook_only": "D:/fps-slr/bugs-2026-12/dungeon_of_quake/trees/hook_only", "patched": f"{WIN}/tree/patched"}
    spec["launch"]["builds"]["patched"] = {"game_dir": f"{RF_ROOT}/patched/game", "wine_prefix": "/root/ufa-R00105/bugs1203/wp"}
    frozen_builds = spec.pop("builds")
    spec["frozen_builds"] = frozen_builds
    spec["builds"] = {"hook_only": frozen_builds["hook_only"],
                      "patched": {"sha256": a.build_sha, "file": f"{RF_ROOT}/patched/game/UFAHK.dll", "game_dir": f"{RF_ROOT}/patched/game",
                                  "dq_ufa_exe_sha256": frozen_builds["patched"]["dq_ufa_exe_sha256"], "source_sha256": a.source_sha,
                                  "source": f"{WIN}/tree/patched/ufahk.c", "windows_copy": f"{WIN}/UFAHK.dll"}}
    spec["armed"] = frozen_armed + [n[0] for n in NEW]
    spec["support"] = list(spec["support"]) + [
        {"id": "DQ8RF-DEFS", "file": "ufahk.c", "anchor": "static void add_ev(const char *t, ", "where": "before", "block": DEFS},
        {"id": "DQ8RF-REC", "file": "ufahk.c", "anchor": "    if (evn + 256 > sizeof(ev)) return;", "where": "after", "block": REC},
        {"id": "DQ8RF-EVALFN", "file": "ufahk.c", "anchor": "static char sb[1 << 17];", "where": "before", "block": EVALFN},
        {"id": "DQ8RF-RESET", "file": "ufahk.c", "anchor": '    strcpy(last_id, "unknown"); last_src = "unknown";', "where": "after",
         "block": RESET},
        {"id": "DQ8RF-EVAL", "file": "ufahk.c", "anchor": "    if (--frames_left > 0) { apply_frame(); return TRUE; }", "where": "after",
         "block": EVAL},
    ]
    cat = copy.deepcopy(spec["causes"][0]["catalogue"])
    for cid, b, k, tier, arch, fam, title in NEW:
        gate = {"type": "DQ8RF", "cause": cid, "source": SRC}
        if k == "RP":
            gate = {"type": "chain", "links": [{"type": "DQ8RF", "cause": cid, "part": "prefix"}, {"type": "DQ8RF", "cause": cid}],
                    "r_link": {"type": "DQ8RF", "cause": cid, "part": "r"}, "source": SRC}
        spec["causes"].append({
            "id": cid, "archetype": arch, "family": fam, "class": k, "tier": tier, "refill": True,
            "title": f"{title} sets bit {8 + b} of the kill count",
            "adapter_side": True, "catalogue": cat, "gate": gate,
            "oracle": {"type": "DQ8RF_BIT", "bit": b,
                       "source": f"extra.dead_enemies bit {8 + b}: the hook ORs it into the game's deadCount after the last frame of a step "
                                 "whose gate passed; the game keeps deadCount at 0 to 9 on ARENA and recounts it every frame"},
            "patch": [{"file": "ufahk.c", "anchor": "    yaw_rate = pitch_rate = 0;\n    send_state();", "where": "before",
                       "block": f"    if (ufa8_armed(\"{cid}\") && ufa8rf_p[{b}]) *PTR(int, V_DEAD) |= 1 << {8 + b};"}],
        })
        if k == "RP":
            spec["causes"][-1]["r_link_cause"] = R_LINK_OF[cid]
    # the frozen part must be unchanged
    for key in ("causes", "support"):
        assert spec[key][:len(fro[key])] == fro[key]
    assert [c["id"] for c in spec["causes"]][:len(fro["causes"])] == [c["id"] for c in fro["causes"]]
    (ROOT / OUT_REL).write_text(json.dumps(spec, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", OUT_REL, "armed", len(spec["armed"]))


if __name__ == "__main__":
    main()
