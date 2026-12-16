/* IC10 evaluator (irr_chung bug job, 2026-12-10): shared declarations.
 *
 * ic10_eval.c holds (1) the core, a line by line port of bugs-work/ic10/ic10_gate.py gates(), run causally one control
 * step at a time, and (2) the input builder, a port of the shipped adapter's _canon, _events and _hurt_cause
 * (ufa/adapters/irr_chung/adapter.py) over the very values the hook's reply_state prints. It is compiled as its own unit with
 * SSE double arithmetic (-msse2 -mfpmath=sse), so no x87 extended precision reaches a threshold test. It allocates nothing,
 * opens no file and keeps all state in static storage. The hook (hook_ic10.c) calls it only when UFA_BUGS names an IC10 id.
 */
#ifndef IC10_EVAL_H
#define IC10_EVAL_H

#define IC_N 27          /* causes; channel number = index + 1 in IC_IDS */
/* ICRF-BEGIN */
#undef IC_N
#define IC_N 44          /* ICRF: the 27 frozen causes (numbers 1..27, unchanged) and 17 refill causes IC-RF-* (28..44) */
/* ICRF-END */
#define IC_NM 20         /* monsters, ids 1..20 */
#define IC_HITRING 32
#define IC_GKRING 256

typedef struct {
    double pos[3];               /* canonical self.pos */
    double vel[2]; int has_vel;  /* canonical self.vel[0], vel[1] (game x, game z) */
/* ICRF-BEGIN */
    double vz;                   /* ICRF: canonical self.vel[2], the vertical speed (p[1] - q[1]) / dt (0 on the reset row) */
/* ICRF-END */
    double yaw, hp;
    int has_ammo; double ammo;   /* self.ammo_mag (None when the hook has not seen the HUD pool) */
    int has_weapon; char weapon[32];
    int nact;                    /* 20, or 0 when the hook found no monster arrays */
    double apos[IC_NM + 1][3]; double ahp[IC_NM + 1]; int aalive[IC_NM + 1];
    int shots;                   /* weapon_fired events, detail gun2 */
    int death;                   /* a death event in this row */
    int ndt; int dt_src[4];      /* damage_taken events whose source is a monster id (an int) */
    int ndd; int dd_tgt[IC_NM]; double dd_amt[IC_NM];   /* damage_dealt (source self), event order */
    int nk; int k_tgt[IC_NM];    /* kill (source self), event order */
} IcRow;

typedef struct {
    long t;                      /* index of the last row fed */
    IcRow prev, prev2;           /* rows t-1 and t-2 (valid when t >= 1, t >= 2) */
    double hp_full[IC_NM + 1];   /* running max of actor hp (the Python gate takes it over the episode, see ic10_eval.c) */
    int killed[IC_NM + 1];
    int death_since[IC_NM + 1];  /* 1 = True (also the default), 0 = False */
    long first_hit[IC_NM + 1];   /* -1 = none */
    long hit_ring[IC_NM + 1][IC_HITRING]; int hit_n[IC_NM + 1];   /* steps of own hits on each monster (one per step at most) */
    long blow_last[IC_NM + 1];   /* last step the monster damaged the agent, -1000000 = never */
    long gk_t[IC_GKRING]; int gk_v[IC_GKRING]; double gk_d[IC_GKRING]; long gk_n;   /* gun kills (t, target, dist) */
    int held_axe3;
    long shots;
/* ICRF-BEGIN */
    long rf_ka, rf_kb;           /* ICRF: gun kills at G0 with the pool <= 50 (ka) and <= 80 (kb), so far */
    int rf_rev;                  /* ICRF: an own kill of a monster revived by travel happened at an earlier step */
/* ICRF-END */
} IcState;

void ic_core_reset(IcState *s);
/* Feed row t (t = 0 is the reset row). Returns the set of causes whose gate passes at t, bit (index) of IC_IDS. */
unsigned long long ic_core_step(IcState *s, const IcRow *r);

/* ---- the live side (used by the hook) ---- */
typedef struct {                  /* the raw values reply_state prints, taken at the same point */
    float px, py, pz, dx, dy, dz;
    unsigned et;
    int vie, mun;                 /* mun: g_mun_seen ? g_mun : -1 */
    int dlg;
    int snd[16];
    const char *weap;
    int narr;
    const float *mx, *my, *mz, *mv;   /* the hook's monster arrays, 1..20 (valid when narr >= 6) */
} IcRaw;

int ic_live_parse_armed(const char *ufa_bugs);   /* reads UFA_BUGS; returns the number of IC10 ids armed */
int ic_live_armed(void);
/* Called once at the reset point (first) and once at the end of every control step after a step command.
 * Returns the number of channel entries written to out (cause numbers of ARMED causes whose gate passes). */
int ic_live_step(const IcRaw *raw, int is_reset, int *out, int cap);
int ic_live_armed_list(int *out, int cap);

#endif
