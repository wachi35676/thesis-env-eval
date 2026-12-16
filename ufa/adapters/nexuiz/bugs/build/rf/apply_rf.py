"""apply_rf.py (nexuiz refill NX10-RF, 2026-12-15): insert the NX10-RF guarded blocks into a COPY of the frozen NX10 patched engine source
(sv_main.c that already carries the frozen UFA-BUG NX10 block, written by the frozen bugs-work/more10/engine/apply10.py), and strip them again.
Every refill block is whole lines between "// UFA-BUG NX10RF BEGIN" and "// UFA-BUG NX10RF END", and its code is under #ifdef UFA_NX10RF.
The frozen strip (apply10.py strip) removes them together with the frozen block (they sit inside it); ufa_hook.c is never touched.

The C code is a line by line port of ufa/adapters/nexuiz/bugs/custom_refill_2026_12_14.py (RFTracker, SPEC); it reads only the frozen
evaluator's own state and features, and the step's rounded observation values the frozen evaluator already read, and writes only the
nx10rf_* statics and refill bits of the frozen step code (bits 28..47 of the 48 bit channel). With no NX10-RF id in the cvar ufa_bugs no
refill bit can be set (nx10_write masks the code with nx10_mask); with no NX10 or NX10-RF id at all the frozen evaluator is off
(nx10_on 0) and no refill code runs.

  python3 apply_rf.py apply DIR       insert into DIR/sv_main.c (refuses if a refill block is already there or an anchor is not unique)
  python3 apply_rf.py strip DIR OUT   write DIR/sv_main.c with every NX10RF block removed to OUT/sv_main.c (the refill strip check input)
"""
import os
import sys

B, E = "// UFA-BUG NX10RF BEGIN", "// UFA-BUG NX10RF END"
RF_IDS = (["NX10-RF-R01", "NX10-RF-R02"] + [f"NX10-RF-P0{i}" for i in range(1, 8)] + [f"NX10-RF-RP{i:02d}" for i in range(1, 12)])
assert len(RF_IDS) == 20

DECL = [
    "/* NX10-RF refill (refill engineer nexuiz 2026-12-15): ids (bit 28 + position), life item flags, a port of custom_refill_2026_12_14 */",
    "#define NX10RF_N 20",
    "#define NX10RF_FIRST 28",
    "static const char *nx10rf_ids[NX10RF_N] = {",
    "\t" + ", ".join(f'"{x}"' for x in RF_IDS[:10]) + ",",
    "\t" + ", ".join(f'"{x}"' for x in RF_IDS[10:]) + " };",
    "static int nx10rf_hpg = 0, nx10rf_arg = 0;",
]
ARM = [
    "\tfor (i = 0; i < NX10RF_N; i++) {",
    "\t\tsize_t n = strlen(nx10rf_ids[i]);",
    "\t\tconst char *p = s;",
    "\t\twhile (p && *p) {",
    "\t\t\tconst char *q = strchr(p, ',');",
    "\t\t\tsize_t m = q ? (size_t)(q - p) : strlen(p);",
    "\t\t\tif (m == n && !strncmp(p, nx10rf_ids[i], n)) { nx10_mask |= 1ULL << (NX10RF_FIRST + i); break; }",
    "\t\t\tp = q ? q + 1 : NULL;",
    "\t\t}",
    "\t}",
]
LAT = [
    "/* lateral (custom_refill_2026_12_14.lateral): the agent's horizontal speed across the bearing to the nearest (3D) flagged bot; -1 none */",
    "static double nx10rf_lat (const nx10_cur_t *c, const nx10_bot_t *bots, const unsigned char *flag)",
    "{",
    "\tdouble best = -1, lat = -1;",
    "\tint i;",
    "\tfor (i = 1; i <= NX10_MAXC; i++) {",
    "\t\tdouble dx, dy, n, d;",
    "\t\tif (!bots[i].valid || !flag[i]) continue;",
    "\t\tdx = bots[i].pos[0] - c->pos[0]; dy = bots[i].pos[1] - c->pos[1];",
    "\t\tn = hypot(dx, dy);",
    "\t\tif (n <= 1e-6) continue;",
    "\t\td = sqrt((c->pos[0] - bots[i].pos[0]) * (c->pos[0] - bots[i].pos[0]) + (c->pos[1] - bots[i].pos[1]) * (c->pos[1] - bots[i].pos[1]) + (c->pos[2] - bots[i].pos[2]) * (c->pos[2] - bots[i].pos[2]));",
    "\t\tif (best < 0 || d < best) { best = d; lat = fabs(c->vel[0] * (dy / n) - c->vel[1] * (dx / n)); }",
    "\t}",
    "\treturn lat;",
    "}",
]
LIFE = [
    "\tif (respawn) { nx10rf_hpg = 0; nx10rf_arg = 0; }",
    "\tif (p->A && c->A) {",
    "\t\tif (c->hp - p->hp >= 500) nx10rf_hpg = 1;",
    "\t\tif (c->ar - p->ar >= 500) nx10rf_arg = 1;",
    "\t}",
]
PRED = [
    "\t\t{",
    "\t\t\tint g[NX10RF_N], kl, hl, f1h0, f1k0, fr2h, l1h0, hany, hit, vz30, far, j;",
    "\t\t\tdouble klat = nx10rf_lat(c, bots, nx10_vict), hlat = nx10rf_lat(c, bots, nx10_hit);",
    "\t\t\tint lk0 = nx10_lifekills - (Kany ? 1 : 0);",
    "\t\t\tkl = klat >= 250.0; hl = hlat >= 250.0; vz30 = vz >= 30.0; far = hdmin >= 400.0;",
    "\t\t\tf1h0 = H && p->fr >= 1; f1k0 = K && p->fr >= 1; fr2h = H && c->fr >= 2; l1h0 = H && lk0 >= 1;",
    "\t\t\thany = H && (nx10rf_hpg || nx10rf_arg || nx10_picked != 0); hit = H && (nx10rf_hpg || nx10rf_arg);",
    "\t\t\tg[0] = K && kl;                                   /* RF-R01 */",
    "\t\t\tg[1] = H && hl && burst;                          /* RF-R02 */",
    "\t\t\tg[2] = f1h0;                                      /* RF-P01 */",
    "\t\t\tg[3] = f1k0;                                      /* RF-P02 */",
    "\t\t\tg[4] = fr2h;                                      /* RF-P03 */",
    "\t\t\tg[5] = l1h0;                                      /* RF-P04 */",
    "\t\t\tg[6] = H && nx10_lifekills >= 1;                 /* RF-P05 */",
    "\t\t\tg[7] = hany;                                      /* RF-P06 */",
    "\t\t\tg[8] = hit;                                       /* RF-P07 */",
    "\t\t\tg[9] = f1k0 && kl && react && vz30;               /* RF-RP01 */",
    "\t\t\tg[10] = f1k0 && kl && vz30 && vmove >= 30.0;      /* RF-RP02 */",
    "\t\t\tg[11] = fr2h && hl && react && vz30;              /* RF-RP03 */",
    "\t\t\tg[12] = fr2h && hl && react && vz30 && far;       /* RF-RP04 */",
    "\t\t\tg[13] = fr2h && hl && burst && react;             /* RF-RP05 */",
    "\t\t\tg[14] = hany && hl && burst && react;             /* RF-RP06 */",
    "\t\t\tg[15] = hany && hl && react && vz30;              /* RF-RP07 */",
    "\t\t\tg[16] = hany && hl && burst && vz30;              /* RF-RP08 */",
    "\t\t\tg[17] = hany && hl && react && vz30 && far;       /* RF-RP09 */",
    "\t\t\tg[18] = l1h0 && hl && burst && react;             /* RF-RP10 */",
    "\t\t\tg[19] = l1h0 && hl && burst && vz30;              /* RF-RP11 */",
    "\t\t\tfor (j = 0; j < NX10RF_N; j++) if (g[j]) out |= 1ULL << (NX10RF_FIRST + j);",
    "\t\t}",
]
RESET = ["\t\tnx10rf_hpg = 0; nx10rf_arg = 0;"]


def blk(code):
    return [B, "#ifdef UFA_NX10RF"] + code + ["#endif", E]


def apply(d):
    p = os.path.join(d, "sv_main.c")
    src = open(p, encoding="latin-1", newline="").read()
    if B in src:
        sys.exit("sv_main.c already carries a refill block")
    if "// UFA-BUG NX10 BEGIN" not in src:
        sys.exit("sv_main.c does not carry the frozen NX10 block")
    lines = src.split("\n")

    def find(text, after=None):
        start = 0
        if after is not None:
            a = [i for i, l in enumerate(lines) if l == after]
            if len(a) != 1:
                sys.exit(f"context {after!r}: {len(a)} matches")
            start = a[0]
        idx = [i for i, l in enumerate(lines) if l == text and i >= start]
        if not idx:
            sys.exit(f"anchor {text!r}: no match")
        if after is None and len(idx) != 1:
            sys.exit(f"anchor {text!r}: {len(idx)} matches")
        return idx[0]
    ins = {
        find("#define NX10_NEVER (-100000)"): ("a", DECL),
        find("#ifdef UFA_NX10_PROBE", after="static void nx10_arm (void)"): ("b", ARM),
        find("/* Tracker._eval; returns the fired cause bits (bit n = nx10_ids[n]) and the probe feature bits */"): ("b", LAT),
        find("\tif (!c->A) return 0;"): ("a", LIFE),
        find("\t\tfor (i = 0; i < NX10_N; i++) if (f[i]) out |= 1ULL << i;"): ("a", PRED),
        find("\t\tmemset(nx10_b1, 0, sizeof(nx10_b1)); memset(nx10_b2, 0, sizeof(nx10_b2));"): ("a", RESET),
    }
    assert len(ins) == 6
    out = []
    for i, l in enumerate(lines):
        if i in ins and ins[i][0] == "b":
            out += blk(ins[i][1])
        out.append(l)
        if i in ins and ins[i][0] == "a":
            out += blk(ins[i][1])
    open(p, "w", encoding="latin-1", newline="").write("\n".join(out))
    print("applied: sv_main.c", len(ins), "refill blocks,", sum(len(v[1]) for v in ins.values()), "code lines")


def strip(d, outd):
    os.makedirs(outd, exist_ok=True)
    res, on = [], False
    for l in open(os.path.join(d, "sv_main.c"), encoding="latin-1", newline="").read().split("\n"):
        if l.strip().startswith(B):
            on = True
            continue
        if l.strip().startswith(E):
            on = False
            continue
        if not on:
            res.append(l)
    open(os.path.join(outd, "sv_main.c"), "w", encoding="latin-1", newline="").write("\n".join(res))
    print("stripped to", outd)


if __name__ == "__main__":
    if sys.argv[1] == "apply":
        apply(sys.argv[2])
    elif sys.argv[1] == "strip":
        strip(sys.argv[2], sys.argv[3])
    else:
        sys.exit("apply DIR | strip DIR OUT")
