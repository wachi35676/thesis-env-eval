// UFA-BUG NX10 BEGIN (bug worker nexuiz, 2026-12-10). Guarded patch: the injected-bug evaluator of set NX10. A line by line port of
// Tracker.step in ufa/adapters/nexuiz/bugs/custom_2026_12_10.py. Compiled only with -DUFA_NX10. Armed only when the cvar ufa_bugs
// (set once on the command line) names at least one NX10 id: otherwise every function below returns at its first line and writes
// nothing. When armed it reads edict fields only, and writes only the netname of bot clients (the bug channel). The probe build
// (-DUFA_NX10_PROBE) writes the step index and 24 feature bits instead of the cause code, always.
#ifdef UFA_NX10
#include <math.h>
#define NX10_N 28
#define NX10_MAXC 64
static const char *nx10_ids[NX10_N] = {
	"NX10-R01", "NX10-R02", "NX10-R03", "NX10-R04", "NX10-R05", "NX10-R06", "NX10-R07", "NX10-R08", "NX10-R09", "NX10-R10",
	"NX10-R11", "NX10-R13", "NX10-R14", "NX10-R16", "NX10-P01", "NX10-P03", "NX10-P04", "NX10-P05", "NX10-P08", "NX10-P11",
	"NX10-RP02", "NX10-RP04", "NX10-RP06", "NX10-RP07", "NX10-RP10", "NX10-RP11", "NX10-RP13", "NX10-RP15" };
typedef struct { int A; double pos[3], vel[3]; long hp, ar; int wid, resv, res, mask; double fr; } nx10_cur_t;
typedef struct { int valid; double pos[3]; } nx10_bot_t;
static unsigned long long nx10_mask = 0;
static int nx10_on = 0, nx10_s = 0, nx10_t = -1, nx10_hasprev = 0;
static nx10_cur_t nx10_prev;
static nx10_bot_t nx10_b1[NX10_MAXC + 1], nx10_b2[NX10_MAXC + 1];
static int nx10_L = 0, nx10_lifekills = 0, nx10_heldpicked = 0, nx10_k1, nx10_h1, nx10_h2, nx10_dprev;
static unsigned int nx10_picked = 0;
static unsigned char nx10_hit[NX10_MAXC + 1], nx10_vict[NX10_MAXC + 1];
#define NX10_NEVER (-100000)

static double nx10_p (const char *fmt, double x) { char b[64]; dpsnprintf(b, sizeof(b), fmt, x); return strtod(b, NULL); }
static long nx10_c (double x) { return (long)nearbyint(nx10_p("%.2f", x) * 100.0); }

static void nx10_arm (void)
{
	const char *s = Cvar_VariableString("ufa_bugs");
	int i;
	nx10_mask = 0;
	for (i = 0; i < NX10_N; i++) {
		size_t n = strlen(nx10_ids[i]);
		const char *p = s;
		while (p && *p) {
			const char *q = strchr(p, ',');
			size_t m = q ? (size_t)(q - p) : strlen(p);
			if (m == n && !strncmp(p, nx10_ids[i], n)) { nx10_mask |= 1ULL << i; break; }
			p = q ? q + 1 : NULL;
		}
	}
#ifdef UFA_NX10_PROBE
	nx10_on = 1;
	fprintf(stderr, "NX10 probe build: ufa_bugs \"%s\"\n", s);
#else
	nx10_on = nx10_mask != 0;
	fprintf(stderr, "NX10 armed mask %012llx ufa_bugs \"%s\"\n", nx10_mask, s);
#endif
}

static void nx10_clear_step (void) { memset(nx10_hit, 0, sizeof(nx10_hit)); memset(nx10_vict, 0, sizeof(nx10_vict)); }

/* the bug channel: "<own name>#<12 hex digits>" on every bot client when code != 0 (or always, probe), the own name when code == 0 */
static void nx10_write (unsigned long long code, int always)
{
	int i;
	for (i = 0; i < svs.maxclients; i++) {
		client_t *o = &svs.clients[i];
		char base[64], buf[64];
		char *h;
		size_t n;
		if (!o->active || o->netconnection || !o->edict) continue;
		strlcpy(base, o->name, sizeof(base));
		h = strrchr(base, '#');
		n = h ? strlen(h + 1) : 0;
		if (h && n == 12 && strspn(h + 1, "0123456789abcdef") == 12) *h = 0;
		else if (!code && !always) continue;      /* no suffix to remove: leave the game's own name untouched */
		if (code || always) dpsnprintf(buf, sizeof(buf), "%s#%012llx", base, code & 0xffffffffffffULL);
		else strlcpy(buf, base, sizeof(buf));
		strlcpy(o->name, buf, sizeof(o->name));
		PRVM_EDICT_NUM(i + 1)->fields.server->netname = PRVM_SetEngineString(o->name);
	}
}

void NX10_Reset (void) { nx10_arm(); nx10_t = -1; nx10_hasprev = 0; nx10_s = 0; nx10_clear_step(); }
void NX10_NoteStepCmd (void) { nx10_s = 1; }
void NX10_NoteHit (int i) { if (nx10_on && i >= 1 && i <= NX10_MAXC) nx10_hit[i] = 1; }
void NX10_NoteKill (int i, int direct) { if (nx10_on && direct && i >= 1 && i <= NX10_MAXC) nx10_vict[i] = 1; }

static int nx10_is_player (prvm_edict_t *e) { return !e->priv.server->free && !strcmp(PRVM_GetString(e->fields.server->classname), "player"); }

/* the step's observation, as the adapter reads the hook's printed values */
static int nx10_read (nx10_cur_t *c, nx10_bot_t *bots)
{
	client_t *sc = NULL;
	prvm_edict_t *s;
	int i, items, ofs;
	for (i = 0; i < svs.maxclients; i++)
		if (svs.clients[i].active && svs.clients[i].netconnection && svs.clients[i].spawned && svs.clients[i].edict) { sc = &svs.clients[i]; break; }
	for (i = 0; i <= NX10_MAXC; i++) bots[i].valid = 0;
	if (!sc) return 0;
	s = sc->edict;
	c->A = !(nx10_p("%.0f", s->fields.server->deadflag) != 0 || nx10_p("%.2f", s->fields.server->health) <= 0 || !nx10_is_player(s));
	for (i = 0; i < 3; i++) { c->pos[i] = nx10_p("%.3f", s->fields.server->origin[i]); c->vel[i] = nx10_p("%.3f", s->fields.server->velocity[i]); }
	c->hp = nx10_c(s->fields.server->health);
	c->ar = nx10_c(s->fields.server->armorvalue);
	c->wid = (int)s->fields.server->weapon;
	items = (int)s->fields.server->items;
	c->resv = 1;
	if (items & 256) c->res = (int)nx10_p("%.0f", s->fields.server->ammo_shells);
	else if (items & 512) c->res = (int)nx10_p("%.0f", s->fields.server->ammo_nails);
	else if (items & 1024) c->res = (int)nx10_p("%.0f", s->fields.server->ammo_rockets);
	else if (items & 2048) c->res = (int)nx10_p("%.0f", s->fields.server->ammo_cells);
	else { c->resv = 0; c->res = 0; }
	ofs = PRVM_ED_FindFieldOffset("weapons");
	c->mask = ofs >= 0 ? (int)PRVM_EDICTFIELDVALUE(s, ofs)->_float : 0;
	ofs = PRVM_ED_FindFieldOffset("totalfrags");
	c->fr = ofs >= 0 ? nx10_p("%.0f", PRVM_EDICTFIELDVALUE(s, ofs)->_float) : 0;
	for (i = 1; i <= svs.maxclients && i <= NX10_MAXC; i++) {
		client_t *o = &svs.clients[i - 1];
		prvm_edict_t *e = PRVM_EDICT_NUM(i);
		int k;
		if (e == s || !o->active || !nx10_is_player(e)) continue;
		bots[i].valid = 1;
		for (k = 0; k < 3; k++) bots[i].pos[k] = nx10_p("%.3f", e->fields.server->origin[k]);
	}
	return 1;
}

static double nx10_d3 (const double *a, const double *b)
{ return sqrt((a[0] - b[0]) * (a[0] - b[0]) + (a[1] - b[1]) * (a[1] - b[1]) + (a[2] - b[2]) * (a[2] - b[2])); }

static int nx10_imax (int a, int b) { return a > b ? a : b; }

/* Tracker._eval; returns the fired cause bits (bit n = nx10_ids[n]) and the probe feature bits */
static unsigned long long nx10_eval (int t, const nx10_cur_t *p, const nx10_cur_t *c, const nx10_bot_t *bots, unsigned int *feat)
{
	unsigned long long out = 0;
	int respawn, prevheld = 0, both, w, Kany, K = 0, H = 0, D, i, fire, refill, inP, burst, react, dbl;
	double vdist = -1, vmove = -1, hdmin = -1, hs, vz;
	long res0, res;
	*feat = 0;
	respawn = !p->A && c->A;
	if (p->A && !c->A)
		nx10_heldpicked = p->wid >= 3 && p->wid <= 24 && ((nx10_picked >> (p->wid - 1)) & 1) == 1;
	if (respawn) { prevheld = nx10_heldpicked; nx10_L = t; nx10_lifekills = 0; nx10_picked = 0; }
	if (!c->A) return 0;
	both = p->A && c->A;
	if (both)
		for (w = 3; w <= 24; w++)
			if (((c->mask >> (w - 1)) & 1) && !((p->mask >> (w - 1)) & 1)) nx10_picked |= 1u << (w - 1);
	Kany = c->fr > p->fr;
	for (i = 1; i <= NX10_MAXC; i++) { if (nx10_vict[i]) K = 1; if (nx10_hit[i]) H = 1; }
	D = both && (c->hp + c->ar) < (p->hp + p->ar) - 300;
	if (Kany) nx10_lifekills++;
	for (i = 1; i <= NX10_MAXC; i++) {
		if (!bots[i].valid) continue;
		if (nx10_vict[i]) {
			double d = nx10_d3(c->pos, bots[i].pos);
			if (d > vdist) vdist = d;
			if (nx10_b1[i].valid && nx10_b2[i].valid) {
				double m = hypot(nx10_b1[i].pos[0] - nx10_b2[i].pos[0], nx10_b1[i].pos[1] - nx10_b2[i].pos[1]);
				if (m > vmove) vmove = m;
			}
		}
		if (nx10_hit[i]) {
			double d = nx10_d3(c->pos, bots[i].pos);
			if (hdmin < 0 || d < hdmin) hdmin = d;
		}
	}
	hs = hypot(c->vel[0], c->vel[1]);
	vz = fabs(c->vel[2]);
	fire = both && c->wid == p->wid && c->resv && p->resv && c->res < p->res;
	refill = both && c->wid == p->wid && c->resv && p->resv && c->res > p->res;
	inP = c->wid >= 3 && c->wid <= 24 && ((nx10_picked >> (c->wid - 1)) & 1) == 1;
	burst = nx10_h2 >= nx10_imax(nx10_L, t - 11);
	react = nx10_dprev >= nx10_imax(nx10_L, t - 7);
	dbl = nx10_k1 >= nx10_imax(nx10_L, t - 22);
	res0 = p->resv ? p->res : 0;
	res = c->resv ? c->res : 0;
	{
		int f[NX10_N];
		f[0] = K && vdist >= 640.0;                       /* R01 */
		f[1] = K && vz >= 30.0;                           /* R02 */
		f[2] = K && hs >= 300.0;                          /* R03 */
		f[3] = K && dbl;                                  /* R04 */
		f[4] = H && burst;                                /* R05 */
		f[5] = K && react;                                /* R06 */
		f[6] = K && vmove >= 30.0;                        /* R07 */
		f[7] = H && vz >= 30.0 && hdmin >= 400.0;         /* R08 */
		f[8] = K && hs >= 250.0 && react;                 /* R09 */
		f[9] = K && hs >= 250.0 && vmove >= 30.0;         /* R10 */
		f[10] = H && burst && hs >= 250.0;                /* R11 */
		f[11] = H && hs >= 250.0 && hdmin >= 400.0;       /* R13 */
		f[12] = H && react && hdmin >= 400.0;             /* R14 */
		f[13] = H && burst && vz >= 30.0;                 /* R16 */
		f[14] = K && inP;                                 /* P01 */
		f[15] = K && nx10_lifekills >= 3;                 /* P03 */
		f[16] = fire && inP && res0 > 0 && res <= 0;      /* P04 */
		f[17] = respawn && prevheld;                      /* P05 */
		f[18] = refill && inP;                            /* P08 */
		f[19] = H && inP;                                 /* P11 */
		f[20] = K && inP && vdist >= 500.0;               /* RP02 */
		f[21] = H && inP && vz >= 30.0;                   /* RP04 */
		f[22] = K && inP && hs >= 250.0;                  /* RP06 */
		f[23] = K && nx10_lifekills >= 3 && vdist >= 500.0;   /* RP07 */
		f[24] = K && nx10_lifekills >= 3 && hs >= 250.0;      /* RP10 */
		f[25] = H && inP && hdmin >= 400.0;               /* RP11 */
		f[26] = H && inP && react;                        /* RP13 */
		f[27] = H && inP && hs >= 250.0;                  /* RP15 */
		for (i = 0; i < NX10_N; i++) if (f[i]) out |= 1ULL << i;
	}
	{
		/* probe feature bits, the order of mirror10.PROBE_FEAT */
		int v[24];
		v[0] = 1; v[1] = K; v[2] = H; v[3] = D; v[4] = fire; v[5] = refill; v[6] = inP; v[7] = respawn; v[8] = burst; v[9] = react;
		v[10] = dbl; v[11] = vdist >= 500.0; v[12] = vdist >= 640.0; v[13] = vmove >= 30.0; v[14] = hdmin >= 400.0; v[15] = hs >= 250.0;
		v[16] = hs >= 300.0; v[17] = vz >= 30.0; v[18] = nx10_lifekills >= 3; v[19] = prevheld; v[20] = res0 > 0 && res <= 0;
		v[21] = nx10_picked != 0; v[22] = Kany; v[23] = hdmin >= 0;
		for (i = 0; i < 24; i++) if (v[i]) *feat |= 1u << i;
	}
	if (K) nx10_k1 = t;
	if (H) { nx10_h2 = nx10_h1; nx10_h1 = t; }
	if (D) nx10_dprev = t;
	return out;
}

/* Tracker.step at the step boundary: reset (t = 0) or after an S command's 8 frames; a C command's frame only clears the events */
void NX10_StepEnd (int is_reset)
{
	nx10_cur_t cur;
	nx10_bot_t bots[NX10_MAXC + 1];
	unsigned long long fired = 0;
	unsigned int feat = 0;
	int i;
	if (!nx10_on) return;
	if (!is_reset && !nx10_s) { nx10_clear_step(); return; }
	nx10_s = 0;
	if (!sv.active) { nx10_clear_step(); return; }
	SV_VM_Begin();
	if (is_reset) {
		nx10_t = -1; nx10_hasprev = 0;
		nx10_L = 0; nx10_lifekills = 0; nx10_picked = 0; nx10_heldpicked = 0;
		nx10_k1 = nx10_h1 = nx10_h2 = nx10_dprev = NX10_NEVER;
		memset(nx10_b1, 0, sizeof(nx10_b1)); memset(nx10_b2, 0, sizeof(nx10_b2));
	}
	nx10_t++;
	if (!nx10_read(&cur, bots)) {
		/* no spawned client: the adapter repeats its last self, with frags and weapons null (read as 0) and no actors */
		cur = nx10_prev; cur.mask = 0; cur.fr = 0;
		for (i = 0; i <= NX10_MAXC; i++) bots[i].valid = 0;
	}
	if (nx10_hasprev) fired = nx10_eval(nx10_t, &nx10_prev, &cur, bots, &feat);
	else nx10_L = 0;
	memcpy(nx10_b2, nx10_b1, sizeof(nx10_b1));
	memcpy(nx10_b1, bots, sizeof(nx10_b1));
	nx10_prev = cur; nx10_hasprev = 1;
#ifdef UFA_NX10_PROBE
	nx10_write(((unsigned long long)(feat & 0xffffff) << 24) | (unsigned long long)(nx10_t & 0xffffff), 1);
	(void)fired;
#else
	nx10_write(fired & nx10_mask, 0);
	(void)feat;
#endif
	SV_VM_End();
	nx10_clear_step();
}
#endif
// UFA-BUG NX10 END
