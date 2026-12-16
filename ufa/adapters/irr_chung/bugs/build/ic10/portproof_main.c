/* IC10 port proof, step 2: run the C core (ic10_eval.c, the very file linked into the patched hook) on rows.txt and print the
 * pass steps per episode as JSON lines {"key": ..., "passes": {"IC-R01": [t, ...], ...}}.
 * Built with the hook's compiler and the evaluator's own flags (build_ic10.sh). usage: portproof_main rows.txt > c.jsonl */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ic10_eval.h"

static const char *const IDS[IC_N] = {
    "IC-R01", "IC-R02", "IC-R03", "IC-R04", "IC-R05", "IC-R06", "IC-R07", "IC-R08",
    "IC-P01", "IC-P02", "IC-P03", "IC-P04", "IC-P05", "IC-P06", "IC-P07", "IC-P08", "IC-P09", "IC-P10",
    "IC-RP01", "IC-RP02", "IC-RP03", "IC-RP04", "IC-RP05", "IC-RP06", "IC-RP07", "IC-RP08", "IC-RP09"};

static double hd(const char *h) {
    unsigned long long u = strtoull(h, NULL, 16); double d;
    memcpy(&d, &u, 8); return d;
}

static char *tok(char **p) {
    char *s = *p, *e;
    while (*s == ' ') s++;
    e = s;
    while (*e && *e != ' ' && *e != '\n' && *e != '\r') e++;
    if (*e) { *e = 0; *p = e + 1; } else *p = e;
    return s;
}

static IcState st;
static long pass_t[IC_N][4096]; static int pass_n[IC_N];
static char key[256];
static int have = 0;

static void flush(void) {
    int i, j, first = 1;
    if (!have) return;
    printf("{\"key\": \"%s\", \"passes\": {", key);
    for (i = 0; i < IC_N; i++) {
        if (!pass_n[i]) continue;
        printf("%s\"%s\": [", first ? "" : ", ", IDS[i]); first = 0;
        for (j = 0; j < pass_n[i]; j++) printf("%s%ld", j ? ", " : "", pass_t[i][j]);
        printf("]");
    }
    printf("}}\n");
}

int main(int argc, char **argv) {
    static char line[65536];
    FILE *f = fopen(argv[1], "r");
    if (!f) return 2;
    while (fgets(line, sizeof line, f)) {
        char *p = line, *k;
        if (line[0] == 'E') {
            flush();
            k = line + 2; k[strcspn(k, "\r\n")] = 0;
            strncpy(key, k, 255);
            ic_core_reset(&st); memset(pass_n, 0, sizeof pass_n); have = 1;
            continue;
        }
        if (line[0] != 'R') continue;
        {
            IcRow r; int i, n; unsigned long long out;
            memset(&r, 0, sizeof r);
            tok(&p);
            r.has_vel = atoi(tok(&p)); r.vel[0] = hd(tok(&p)); r.vel[1] = hd(tok(&p));
            r.pos[0] = hd(tok(&p)); r.pos[1] = hd(tok(&p)); r.pos[2] = hd(tok(&p));
            r.yaw = hd(tok(&p)); r.hp = hd(tok(&p));
            r.has_ammo = atoi(tok(&p)); r.ammo = hd(tok(&p));
            r.has_weapon = atoi(tok(&p)); { char *w = tok(&p); if (r.has_weapon) { strncpy(r.weapon, w, 31); r.weapon[31] = 0; } }
            r.nact = atoi(tok(&p));
            for (i = 1; i <= r.nact; i++) {
                r.apos[i][0] = hd(tok(&p)); r.apos[i][1] = hd(tok(&p)); r.apos[i][2] = hd(tok(&p));
                r.ahp[i] = hd(tok(&p)); r.aalive[i] = atoi(tok(&p));
            }
            r.shots = atoi(tok(&p)); r.death = atoi(tok(&p));
            n = atoi(tok(&p));
            for (i = 0; i < n; i++) { int v = atoi(tok(&p)); if (r.ndt < 4) r.dt_src[r.ndt++] = v; }
            n = atoi(tok(&p));
            for (i = 0; i < n; i++) { r.dd_tgt[r.ndd] = atoi(tok(&p)); r.dd_amt[r.ndd] = hd(tok(&p)); r.ndd++; }
            n = atoi(tok(&p));
            for (i = 0; i < n; i++) r.k_tgt[r.nk++] = atoi(tok(&p));
            out = ic_core_step(&st, &r);
            for (i = 0; i < IC_N; i++) if (out & (1ULL << i)) { if (pass_n[i] < 4096) pass_t[i][pass_n[i]] = st.t; pass_n[i]++; }
        }
    }
    flush();
    fclose(f);
    return 0;
}
