/* IC10 evaluator (irr_chung bug job, 2026-12-10). See ic10_eval.h.
 *
 * Part 1, ic_core_*: a line by line port of ic10_gate.py gates() (the Python file is the source of truth), fed one row at a
 * time. Two equivalent forms, both shown by the port proof on every spent row:
 *   - hp_full is the running max of each actor's hp up to and including row t; the Python gate takes the max over the whole
 *     episode. They agree because every monster shows its full health (monstervie0) at the reset row and no hp ever exceeds it.
 *   - blows_on_me keeps only the last blow step per monster (the test is "some blow step u with t-4 <= u <= t", and every
 *     recorded u is <= t); hits keep a ring of the last 32 steps per monster (at most one damage_dealt per monster per step,
 *     the window is 31 steps); gun kills keep a ring of the last 256 (the window is 8 steps, at most 20 kills a step).
 * Part 2, ic_live_*: the input builder, a port of adapter.py _canon, _events and _hurt_cause over the values reply_state prints:
 * every float is formatted with the reply's own snprintf format and read back as N / 10^k, which is the same double Python's
 * json parser makes of that text (both are the correctly rounded value of the decimal).
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ic10_eval.h"

static const char *const LADDER[10] = {"gun2", "axe", "axe2", "epee", "marteau", "masse", "epee2", "epee3", "epee4", "axe3"};
#define FAR 9000.0
#define LONG_ 7000.0
#define MID 5000.0
#define NEAR 3000.0
#define SPEED 300.0
#define TMOVE 30.0
#define FLICK 8.0
#define AIR_DMG 24.0
#define LAST 10.0
#define HP_BASE 100.0
#define POOL0 230L

enum { R01, R02, R03, R04, R05, R06, R07, R08, P01, P02, P03, P04, P05, P06, P07, P08, P09, P10,
       RP01, RP02, RP03, RP04, RP05, RP06, RP07, RP08, RP09 };
#define BIT(i) (1ULL << (i))
/* ICRF-BEGIN */
enum { RF_R01 = 27, RF_R02, RF_R03, RF_R04, RF_R05, RF_P01, RF_P02, RF_P03, RF_P04, RF_P05,
       RF_RP01, RF_RP02, RF_RP03, RF_RP04, RF_RP05, RF_RP06, RF_RP07 };
#define RF_VZ_HI 300.0
#define RF_VZ_LO 150.0
#define RF_LAT 250.0
#define RF_SPD 300.0
#define RF_NEAR2 (3000.0 * 3000.0)
#define RF_MID2 (5000.0 * 5000.0)
#define RF_LONG2 (7000.0 * 7000.0)
#define RF_POOL_A 50.0
#define RF_POOL_B 80.0
#define RF_POOL_C 30.0
static double rf_d2(const double *a, const double *b) {   /* squared 3D distance, the Python order x*x + y*y + z*z */
    double x = a[0] - b[0], y = a[1] - b[1], z = a[2] - b[2];
    return x * x + y * y + z * z;
}
static int rf_lat(const double *ps, const double *ap, const IcRow *r) {   /* own speed across the line to the target >= RF_LAT */
    double dx = ap[0] - ps[0], dz = ap[1] - ps[1];
    double h2 = dx * dx + dz * dz;
    double cr = r->vel[0] * dz - r->vel[1] * dx;
    return h2 > 0.0 && cr * cr >= RF_LAT * RF_LAT * h2;
}
/* ICRF-END */

static double dist3(const double *a, const double *b) {
    double x = a[0] - b[0], y = a[1] - b[1], z = a[2] - b[2];
    return sqrt(x * x + y * y + z * z);
}

static double py_mod(double a, double b) {      /* Python float a % b */
    double m = fmod(a, b);
    if (m != 0.0) { if ((b < 0) != (m < 0)) m += b; }
    else m = copysign(0.0, b);
    return m;
}

static int ladder_index(const IcRow *r) {
    int i;
    if (!r->has_weapon) return -1;
    for (i = 0; i < 10; i++) if (!strcmp(r->weapon, LADDER[i])) return i;
    return -1;
}

static int same_weapon(const IcRow *a, const IcRow *b) {
    if (a->has_weapon != b->has_weapon) return 0;
    if (!a->has_weapon) return 1;                 /* None == None */
    return !strcmp(a->weapon, b->weapon);
}

static int is_gun2(const IcRow *r) { return r->has_weapon && !strcmp(r->weapon, "gun2"); }

void ic_core_reset(IcState *s) {
    int i;
    memset(s, 0, sizeof *s);
    s->t = -1;
    for (i = 0; i <= IC_NM; i++) { s->death_since[i] = 1; s->first_hit[i] = -1; s->blow_last[i] = -1000000; }
}

static int hits_in(const IcState *s, int tid, long lo, long hi) {
    int n = s->hit_n[tid] < IC_HITRING ? s->hit_n[tid] : IC_HITRING, c = 0, i;
    for (i = 0; i < n; i++) { long u = s->hit_ring[tid][i]; if (u >= lo && u <= hi) c++; }
    return c;
}

unsigned long long ic_core_step(IcState *s, const IcRow *r) {
    unsigned long long out = 0;
    long t = ++s->t;
    int i, j;
    int kill_tid[IC_NM]; double kill_d[IC_NM]; int kill_prior[IC_NM]; int nkills = 0;
    int gun = 0;
    /* held.add(s["weapon"]); shots += shots_t; blows_on_me */
    if (r->has_weapon && !strcmp(r->weapon, "axe3")) s->held_axe3 = 1;
    s->shots += r->shots;
    for (i = 0; i < r->ndt; i++) { int src = r->dt_src[i]; if (src >= 0 && src <= IC_NM) s->blow_last[src] = t; }
    /* hp_full: running max (see the note above) */
    for (i = 1; i <= r->nact && i <= IC_NM; i++) if (r->ahp[i] > s->hp_full[i]) s->hp_full[i] = r->ahp[i];
    if (t >= 1) {
        const IcRow *p = &s->prev;
        int died = r->death;
        int g0 = !died && !p->death;
        int same_w = same_weapon(p, r);
        int melee, pos_k = ladder_index(r);
        double dmg_now[IC_NM + 1]; int has_dmg[IC_NM + 1];
        gun = is_gun2(r) && same_w;
        melee = !is_gun2(r) && same_w;
        /* dmg_now[target] = max(dmg_now.get(target, 0.0), amount) */
        for (i = 0; i <= IC_NM; i++) { dmg_now[i] = 0.0; has_dmg[i] = 0; }
        for (i = 0; i < r->ndd; i++) {
            int tg = r->dd_tgt[i];
            if (r->dd_amt[i] > dmg_now[tg]) dmg_now[tg] = r->dd_amt[i];
            has_dmg[tg] = 1;
        }
        for (i = 0; i < r->ndd; i++) {
            int tg = r->dd_tgt[i];
            s->hit_ring[tg][s->hit_n[tg] % IC_HITRING] = t; s->hit_n[tg]++;
            if (s->first_hit[tg] < 0) s->first_hit[tg] = t;
        }
        for (i = 0; i < r->nk; i++) {
            int tg = r->k_tgt[i];
            kill_tid[nkills] = tg;
            kill_d[nkills] = (tg >= 1 && tg <= p->nact) ? dist3(p->pos, p->apos[tg]) : -1.0;
            kill_prior[nkills] = s->killed[tg];
            nkills++;
        }
        if (g0) {
            double spd = r->has_vel ? hypot(r->vel[0], r->vel[1]) : 0.0;
            double dyaw = fabs(py_mod(r->yaw - p->yaw + 180.0, 360.0) - 180.0);
            for (j = 0; j < nkills; j++) {
                int tid = kill_tid[j], prior = kill_prior[j];
                double d = kill_d[j];
                int has_a1 = tid >= 1 && tid <= p->nact;
                int react = (t - 4 <= s->blow_last[tid] && s->blow_last[tid] <= t);
                int travel = prior >= 1 && !s->death_since[tid];
                if (gun) {
                    if (d >= FAR) out |= BIT(R01);
                    if (d >= MID && spd >= SPEED) out |= BIT(R02);
                    if (react) out |= BIT(R03);
                    if (d >= NEAR) {
                        long k, n = s->gk_n < IC_GKRING ? s->gk_n : IC_GKRING;
                        for (k = 0; k < n; k++) {
                            long idx = (s->gk_n - 1 - k) % IC_GKRING;
                            if (s->gk_t[idx] >= t - 8 && s->gk_t[idx] < t && s->gk_v[idx] != tid && s->gk_d[idx] >= NEAR) { out |= BIT(R04); break; }
                        }
                    }
                    if (s->hp_full[tid] >= 700.0 && hits_in(s, tid, t - 30, t) >= 8) out |= BIT(R05);
                    if (t >= 2 && d >= LONG_) {
                        const IcRow *q2 = &s->prev2;
                        if (tid >= 1 && tid <= q2->nact && has_a1 && dist3(q2->apos[tid], p->apos[tid]) >= TMOVE) out |= BIT(R06);
                    }
                    if (d >= NEAR && dyaw >= FLICK) out |= BIT(R07);
                    if (s->hp_full[tid] >= 400.0 && s->first_hit[tid] >= 0 && t - s->first_hit[tid] <= 40) out |= BIT(R08);
                    if (travel && d >= MID) out |= BIT(RP01);
                    if (prior >= 1 && react) out |= BIT(RP02);
                    if (d >= NEAR && r->has_ammo && r->ammo <= LAST) out |= BIT(RP03);
                    if (d >= NEAR && s->held_axe3) out |= BIT(RP06);
                    if (d >= NEAR && r->hp > HP_BASE) out |= BIT(RP07);
                    if (d >= NEAR && r->has_ammo && r->ammo > (double)POOL0) out |= BIT(RP08);
                    if (d >= NEAR && r->shots >= 1 && s->shots > POOL0) out |= BIT(RP09);
                    if (r->has_ammo && r->ammo > (double)POOL0) out |= BIT(P10);
                    if (s->held_axe3) out |= BIT(P07);
                }
                if (melee) {
                    int air = dmg_now[tid] >= AIR_DMG;
                    if (pos_k >= 7) out |= BIT(P05);
                    if (pos_k == 1) out |= BIT(P06);
                    if (air && pos_k >= 5) out |= BIT(RP04);
                    if (air && (pos_k == 1 || pos_k == 2)) out |= BIT(RP05);
                }
                if (prior == 1) out |= BIT(P01);
                if (prior == 2) out |= BIT(P02);
                if (r->hp > HP_BASE) out |= BIT(P08);
            }
            for (i = 1; i <= r->nact && i <= p->nact && i <= IC_NM; i++) {
                if (!p->aalive[i] && r->aalive[i] && s->killed[i] >= 1 && !s->death_since[i] && r->ahp[i] >= s->hp_full[i] - 1e-6)
                    out |= BIT(P03);
            }
            if (r->shots >= 1 && s->shots > POOL0) out |= BIT(P09);
            if (gun && r->shots >= 1 && r->has_ammo && r->ammo == 0.0 && (p->has_ammo ? p->ammo : 0.0) >= 1.0) out |= BIT(P04);
        }
/* ICRF-BEGIN */
        {   /* ICRF gates (icrf_gate.py _walk), evaluated before the bookkeeping of t, as there */
            int rev_now = 0;
            long sh = s->shots;
            if (g0 && gun) {
                double vy = r->vz;
                double avy = fabs(vy);
                int seen[IC_NM + 1];
                for (i = 0; i <= IC_NM; i++) seen[i] = 0;
                for (i = 0; i < r->ndd; i++) {
                    int tg = r->dd_tgt[i];
                    if (seen[tg]) continue;
                    seen[tg] = 1;
                    if (tg >= 1 && tg <= p->nact) {
                        double d2 = rf_d2(p->pos, p->apos[tg]);
                        if (avy >= RF_VZ_HI && d2 >= RF_MID2) out |= BIT(RF_R04);
                    }
                }
                for (j = 0; j < nkills; j++) {
                    int tid = kill_tid[j], prior = kill_prior[j];
                    int travel = prior >= 1 && !s->death_since[tid];
                    if (travel) out |= BIT(RF_P04);
                    if (r->has_ammo && r->ammo <= RF_POOL_A) {
                        out |= BIT(RF_P01);
                        s->rf_ka++;
                        if (s->rf_ka >= 2) out |= BIT(RF_P02);
                    }
                    if (r->has_ammo && r->ammo <= RF_POOL_B) {
                        s->rf_kb++;
                        if (s->rf_kb >= 3) out |= BIT(RF_P03);
                    }
                    if (r->has_ammo && r->ammo <= RF_POOL_C) out |= BIT(RF_P05);
                    if (tid >= 1 && tid <= p->nact) {
                        double d2 = rf_d2(p->pos, p->apos[tid]);
                        int lat = rf_lat(p->pos, p->apos[tid], r);
                        if (avy >= RF_VZ_HI && d2 >= RF_NEAR2) out |= BIT(RF_R01);
                        if (avy >= RF_VZ_LO && d2 >= RF_MID2) out |= BIT(RF_R02);
                        if (vy >= RF_VZ_LO && d2 >= RF_NEAR2) out |= BIT(RF_R03);
                        if (lat && d2 >= RF_MID2) out |= BIT(RF_R05);
                        if (sh >= 180 && avy >= RF_VZ_HI && d2 >= RF_NEAR2) out |= BIT(RF_RP01);
                        if (sh >= 180 && lat && d2 >= RF_MID2) out |= BIT(RF_RP02);
                        if (sh >= 150 && avy >= RF_VZ_LO && d2 >= RF_NEAR2) out |= BIT(RF_RP03);
                        if (sh >= 200 && r->vel[0] * r->vel[0] + r->vel[1] * r->vel[1] >= RF_SPD * RF_SPD && d2 >= RF_LONG2) out |= BIT(RF_RP04);
                        if (s->rf_rev && avy >= RF_VZ_HI && d2 >= RF_MID2) out |= BIT(RF_RP05);
                        if (s->rf_rev && lat && d2 >= RF_LONG2) out |= BIT(RF_RP06);
                        if (sh >= 150 && lat && d2 >= RF_MID2) out |= BIT(RF_RP07);
                    }
                }
            }
            for (j = 0; j < nkills; j++) if (kill_prior[j] >= 1 && !s->death_since[kill_tid[j]]) rev_now = 1;
            if (rev_now) s->rf_rev = 1;
        }
/* ICRF-END */
        /* bookkeeping after the gates of t */
        if (died) for (i = 0; i <= IC_NM; i++) s->death_since[i] = 1;
        for (j = 0; j < nkills; j++) {
            int tid = kill_tid[j];
            s->killed[tid] = kill_prior[j] + 1; s->death_since[tid] = 0; s->first_hit[tid] = -1;
            if (gun) { long idx = s->gk_n % IC_GKRING; s->gk_t[idx] = t; s->gk_v[idx] = tid; s->gk_d[idx] = kill_d[j]; s->gk_n++; }
        }
        for (i = 1; i <= r->nact && i <= p->nact && i <= IC_NM; i++)
            if (!p->aalive[i] && r->aalive[i]) s->first_hit[i] = -1;
    }
    s->prev2 = s->prev;
    s->prev = *r;
    return out;
}

/* ------------------------------------------------------------------ the live side */

static const char *const IC_IDS[IC_N] = {
    "IC-R01", "IC-R02", "IC-R03", "IC-R04", "IC-R05", "IC-R06", "IC-R07", "IC-R08",
    "IC-P01", "IC-P02", "IC-P03", "IC-P04", "IC-P05", "IC-P06", "IC-P07", "IC-P08", "IC-P09", "IC-P10",
    "IC-RP01", "IC-RP02", "IC-RP03", "IC-RP04", "IC-RP05", "IC-RP06", "IC-RP07", "IC-RP08", "IC-RP09"/* ICRF-BEGIN */, "IC-RF-R01", "IC-RF-R02", "IC-RF-R03", "IC-RF-R04", "IC-RF-R05", "IC-RF-P01", "IC-RF-P02", "IC-RF-P03", "IC-RF-P04", "IC-RF-P05", "IC-RF-RP01", "IC-RF-RP02", "IC-RF-RP03", "IC-RF-RP04", "IC-RF-RP05", "IC-RF-RP06", "IC-RF-RP07"/* ICRF-END */};
static unsigned long long g_armed = 0;
static IcState g_st;
static IcRow g_row;
/* the previous raw reply's values, as the adapter keeps self._prev */
static double q_p[3]; static unsigned q_et; static int q_vie, q_mun, q_dlg, q_snd[16]; static double q_m[IC_NM + 1][4];
static int q_nm;
static double g_fall_rate = 0.0;

int ic_live_parse_armed(const char *s) {
    int n = 0, i;
    char tok[32];
    g_armed = 0;
    while (s && *s) {
        int L = 0;
        while (*s == ',' || *s == ' ') s++;
        while (*s && *s != ',' && L < 31) tok[L++] = *s++;
        tok[L] = 0;
        while (*s && *s != ',') s++;
        for (i = 0; i < IC_N; i++) if (L && !strcmp(tok, IC_IDS[i])) { if (!(g_armed & BIT(i))) n++; g_armed |= BIT(i); }
    }
    return n;
}
int ic_live_armed(void) { return g_armed != 0; }
int ic_live_armed_list(int *out, int cap) {
    int i, n = 0;
    for (i = 0; i < IC_N && n < cap; i++) if (g_armed & BIT(i)) out[n++] = i + 1;
    return n;
}

/* the decimal text snprintf(fmt) prints, read as N / 10^k (the double json.loads makes of it) */
static double txt(const char *fmt, double v) {
    char b[64]; const char *p; long long N = 0; int k = -1, neg = 0;
    snprintf(b, sizeof b, fmt, v);
    p = b;
    if (*p == '-') { neg = 1; p++; }
    for (; *p; p++) {
        if (*p == '.') { k = 0; continue; }
        N = N * 10 + (*p - '0');
        if (k >= 0) k++;
    }
    {
        double den = 1.0, x; int i;
        for (i = 0; i < (k < 0 ? 0 : k); i++) den *= 10.0;
        x = (double)N / den;
        return neg ? -x : x;
    }
}

#define SND_SHOOT 0
#define SND_IMPACT2 3
#define SND_IMPACT 4
#define SND_OUCH 5
#define SND_OUCH2 9

int ic_live_step(const IcRaw *raw, int is_reset, int *out, int cap) {
    double p[3], d[3], m[IC_NM + 1][4];
    int nm = raw->narr >= 6 ? IC_NM : 0, i, n = 0;
    unsigned long long pass;
    IcRow *r = &g_row;
    p[0] = txt("%.3f", raw->px); p[1] = txt("%.3f", raw->py); p[2] = txt("%.3f", raw->pz);
    d[0] = txt("%.5f", raw->dx); d[1] = txt("%.5f", raw->dy); d[2] = txt("%.5f", raw->dz);
    for (i = 1; i <= nm; i++) {
        m[i][0] = txt("%.2f", raw->mx[i]); m[i][1] = txt("%.2f", raw->my[i]);
        m[i][2] = txt("%.2f", raw->mz[i]); m[i][3] = txt("%.2f", raw->mv[i]);
    }
    if (is_reset) { ic_core_reset(&g_st); g_fall_rate = 0.0; }
    memset(r, 0, sizeof *r);
    /* _canon */
    r->pos[0] = p[0]; r->pos[1] = p[2]; r->pos[2] = p[1];
    {
        double yaw = atan2(d[2], d[0]) * (180.0 / 3.141592653589793);
        r->yaw = yaw <= -180.0 ? 180.0 : yaw;
    }
    if (!is_reset) {
        double dt = ((double)raw->et - (double)q_et) / 1000.0;
        if (dt < 0.001) dt = 0.001;
        r->vel[0] = (p[0] - q_p[0]) / dt; r->vel[1] = (p[2] - q_p[2]) / dt; r->has_vel = 1;
/* ICRF-BEGIN */
        r->vz = (p[1] - q_p[1]) / dt;
/* ICRF-END */
    }
    r->hp = (double)raw->vie;
    r->has_ammo = raw->mun >= 0; r->ammo = (double)raw->mun;
    r->has_weapon = raw->weap && raw->weap[0];
    if (r->has_weapon) { strncpy(r->weapon, raw->weap, 31); r->weapon[31] = 0; }
    r->nact = nm;
    for (i = 1; i <= nm; i++) {
        r->apos[i][0] = m[i][0]; r->apos[i][1] = m[i][2]; r->apos[i][2] = m[i][1];
        r->ahp[i] = m[i][3] > 0.0 ? m[i][3] : 0.0; r->aalive[i] = m[i][3] >= 0.0;
    }
    /* _events (the reset row carries only round_start) */
    if (!is_reset) {
        int ds[16], hurt;
        for (i = 0; i < 16; i++) ds[i] = raw->snd[i] - q_snd[i];
        r->shots = ds[SND_SHOOT] > 0 ? ds[SND_SHOOT] : 0;
        if (nm && q_nm) {
            for (i = 1; i <= nm; i++) {
                double a3 = q_m[i][3], b3 = m[i][3];
                if (b3 < a3 && a3 >= 0.0 && ds[SND_IMPACT] + ds[SND_IMPACT2] > 0) {
                    r->dd_tgt[r->ndd] = i; r->dd_amt[r->ndd] = a3 - b3; r->ndd++;
                    if (b3 < 0.0) r->k_tgt[r->nk++] = i;
                }
            }
        }
        hurt = q_vie - raw->vie;
        {
            int ouch = ds[SND_OUCH] + ds[SND_OUCH2] > 0;
            int need = ouch || (hurt > 0 && raw->dlg == q_dlg) || raw->dlg > q_dlg;
            int src = -1;   /* a monster id, or -1 for "world" / None */
            if (need) {
                /* _hurt_cause: the nearest live monster inside the game's reach, unless the body was falling */
                int best = 0; double bd = 0.0; int falling;
                for (i = 1; i <= nm; i++) {
                    double ax = fabs(m[i][0] - p[0]), az = fabs(m[i][2] - p[2]);
                    double dd = ax > az ? ax : az;
                    if (m[i][3] >= 0.0 && dd < 290.0 && fabs(m[i][1] - p[1]) < 400.0 && (!best || dd < bd)) { best = i; bd = dd; }
                }
                falling = g_fall_rate > 35.0;
                if (best && !falling) src = best;
            }
            if (ouch || (hurt > 0 && raw->dlg == q_dlg)) {
                if (src >= 1 && r->ndt < 4) r->dt_src[r->ndt++] = src;
            }
            if (raw->dlg > q_dlg) r->death = 1;
        }
        {
            double dtf = ((double)raw->et - (double)q_et) / 50.0;
            if (dtf < 0.001) dtf = 0.001;
            g_fall_rate = (q_p[1] - p[1]) / dtf;
        }
    }
    pass = ic_core_step(&g_st, r);
    /* keep this reply as the previous one */
    q_p[0] = p[0]; q_p[1] = p[1]; q_p[2] = p[2]; q_et = raw->et; q_vie = raw->vie; q_mun = raw->mun; q_dlg = raw->dlg;
    for (i = 0; i < 16; i++) q_snd[i] = raw->snd[i];
    q_nm = nm;
    for (i = 1; i <= nm; i++) { q_m[i][0] = m[i][0]; q_m[i][1] = m[i][1]; q_m[i][2] = m[i][2]; q_m[i][3] = m[i][3]; }
    pass &= g_armed;
    for (i = 0; i < IC_N && n < cap; i++) if (pass & BIT(i)) out[n++] = i + 1;
    return n;
}
