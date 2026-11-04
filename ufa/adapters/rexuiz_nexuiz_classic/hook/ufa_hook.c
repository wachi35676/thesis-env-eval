/*
 * ufa_hook.c -- Universal FPS Adapter T1 hook for DarkPlacesRM (Rexuiz engine).
 *
 * Ported from the Nexuiz hook of this study to the newer engine API (no global prog, Xrand,
 * SV_TraceLine) and to the Rexuiz QuakeC (no totalfrags field, scores live on a scorekeeper).
 *
 * Compiled only with -DUFA_HOOK, armed only when the environment variable UFA_PORT is set.
 * Disarmed, ufa_armed stays 0 and every guarded branch in the engine falls through to stock code.
 *
 * Armed, Host_Main calls UFA_FrameBegin() at the top of every loop iteration. The hook owns the
 * clock: each iteration is one engine frame of sys_ticrate seconds (1/30 s) and it blocks on the
 * TCP socket whenever no frame is owed. Wire protocol, one line per request, one JSON line back:
 *   R <seed> <map> <warm_frames>   reset: seed both RNG streams, "map <map>", join, warm up
 *   S <dyaw> <dpitch> <fwd> <side> <fire> <jump> <crouch> <use> <impulse>
 *                                  one control step = 4 frames of 1/30 s = 133.3 ms
 *   D <n>                          draw n frames (screenshot, and the menu's first frames)
 *   C <console text>               run console text and one frame
 *   Q                              quit
 *
 * Damage to a bot: the shipped player_damage stamps .pusher and .pushltime on every hit by a
 * player, and nothing clears them, so a changed pushltime with pusher == agent is the hit and
 * the fall in health plus armor its amount. The game's own kill counter (the SP_KILLS slot of the
 * scorekeeper's scores array) decides a kill, resolved at run time from the progs' globals.
 */
#include "quakedef.h"
#include "progsvm.h"
#include "cl_collision.h"
#include "random.h"

#include <stdarg.h>
#include <errno.h>
#include <unistd.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>

#undef vsnprintf

#define UFA_FRAMES 4
#define UFA_TICRATE (1.0f / 30.0f)
#define UFA_MAXC 64

int ufa_armed = 0;
int ufa_norender = 0;

extern kbutton_t in_forward, in_back, in_moveleft, in_moveright, in_attack, in_jump, in_use, in_button5;
extern int in_impulse;
extern cvar_t scr_fov;
extern cvar_t sys_ticrate;
extern cvar_t in_pitch_min, in_pitch_max;
extern void UFA_Xrand_Select (int which);
extern void UFA_Xrand_Seed (unsigned long long seed);
extern unsigned UFA_Xrand_Hash (void);

enum { M_IDLE, M_STEP, M_RESET };

static int mode = M_IDLE;
static int frames_left = 0;
static float cmd_dyaw = 0, cmd_dpitch = 0;
static int ufa_sock = -1;
static long ufa_frames = 0;
static char *ufa_out = NULL;
static size_t ufa_out_len = 0, ufa_out_cap = 0;
static char ufa_ev[65536];
static size_t ufa_ev_len = 0;
static int ufa_ev_n = 0;
static char ufa_line[8192];
static size_t ufa_line_len = 0;

/* reset state machine */
static char r_map[64];
static int r_warm = 0, r_guard = 0, r_pulse = 0, r_warmed = 0;

/* QC field offsets, resolved once per progs load */
static int fo_ok = 0, fo_realowner, fo_crouch, fo_afor, fo_afs, fo_weapons, fo_fuel, fo_pusher, fo_pushl;
static int fo_scorekeeper, fo_scores, fo_clip, fo_clipmax, fo_switchw, go_spkills;
static const void *fo_prog_key = NULL;

/* previous-frame snapshot */
static float p_health, p_armor, p_frags, p_attack, p_ammo[5], p_pushl;
static int p_dead, p_items, p_weapons, p_valid = 0;
static float e_hp[UFA_MAXC + 1], e_ar[UFA_MAXC + 1], e_pushl[UFA_MAXC + 1];
static int e_alive[UFA_MAXC + 1], e_valid[UFA_MAXC + 1];
static int ow_snap[MAX_EDICTS];

void UFA_RandClient (void) { if (ufa_armed) UFA_Xrand_Select(1); }
void UFA_RandServer (void) { if (ufa_armed) UFA_Xrand_Select(0); }

/* ------------------------------------------------------------------ output */
static void out_reset (void) { ufa_out_len = 0; if (ufa_out) ufa_out[0] = 0; }

static void out_add (const char *fmt, ...)
{
	va_list ap;
	int n;
	for (;;) {
		size_t room = ufa_out_cap - ufa_out_len;
		va_start(ap, fmt);
		n = vsnprintf(ufa_out ? ufa_out + ufa_out_len : NULL, ufa_out ? room : 0, fmt, ap);
		va_end(ap);
		if (n >= 0 && ufa_out && (size_t)n < room) { ufa_out_len += n; return; }
		ufa_out_cap = ufa_out_cap ? ufa_out_cap * 2 : 65536;
		while (ufa_out_cap < ufa_out_len + (size_t)n + 1) ufa_out_cap *= 2;
		ufa_out = (char *)realloc(ufa_out, ufa_out_cap);
	}
}

static void json_str (const char *s)
{
	out_add("\"");
	for (; s && *s; s++) {
		unsigned char c = (unsigned char)*s;
		if (c == '^' && s[1] >= '0' && s[1] <= '9') { s++; continue; }   /* colour codes */
		if (c == '"' || c == '\\') out_add("\\%c", c);
		else if (c < 32 || c >= 127) out_add(" ");
		else out_add("%c", c);
	}
	out_add("\"");
}

static void reply (void)
{
	const char *b;
	size_t len;
	out_add("\n");
	b = ufa_out; len = ufa_out_len;
	while (len > 0) {
		ssize_t n = send(ufa_sock, b, len, 0);
		if (n <= 0) { if (errno == EINTR) continue; Sys_Quit(1); }
		b += n; len -= n;
	}
	out_reset();
}

/* ------------------------------------------------------------------ helpers */
static void fo_resolve (prvm_prog_t *prog)
{
	if (fo_ok && fo_prog_key == (const void *)prog->functions) return;
	fo_realowner = PRVM_ED_FindFieldOffset(prog, "realowner");
	fo_crouch = PRVM_ED_FindFieldOffset(prog, "crouch");
	fo_afor = PRVM_ED_FindFieldOffset(prog, "attack_finished_for");
	fo_afs = PRVM_ED_FindFieldOffset(prog, "attack_finished_single");
	fo_weapons = PRVM_ED_FindFieldOffset(prog, "weapons");
	fo_fuel = PRVM_ED_FindFieldOffset(prog, "ammo_fuel");
	fo_pusher = PRVM_ED_FindFieldOffset(prog, "pusher");
	fo_pushl = PRVM_ED_FindFieldOffset(prog, "pushltime");
	fo_scorekeeper = PRVM_ED_FindFieldOffset(prog, "scorekeeper");
	fo_scores = PRVM_ED_FindFieldOffset(prog, "scores");
	fo_clip = PRVM_ED_FindFieldOffset(prog, "ammoclip");
	fo_clipmax = PRVM_ED_FindFieldOffset(prog, "ammoclipmax");
	fo_switchw = PRVM_ED_FindFieldOffset(prog, "switchweapon");
	go_spkills = PRVM_ED_FindGlobalOffset(prog, "SP_KILLS");
	fprintf(stderr, "UFA fields: realowner %d crouch %d afor %d afs %d weapons %d fuel %d pusher %d pushl %d sk %d scores %d clip %d SP_KILLS %d\n",
		fo_realowner, fo_crouch, fo_afor, fo_afs, fo_weapons, fo_fuel, fo_pusher, fo_pushl, fo_scorekeeper, fo_scores, fo_clip, go_spkills);
	fo_prog_key = (const void *)prog->functions;
	fo_ok = 1;
}

static float fld (prvm_prog_t *prog, prvm_edict_t *e, int ofs)
{
	return ofs >= 0 ? ((prvm_eval_t *)(e->fields.fp + ofs))->_float : 0;
}

static int field_edict (prvm_prog_t *prog, prvm_edict_t *e, int ofs)
{
	return ofs >= 0 ? ((prvm_eval_t *)(e->fields.fp + ofs))->edict : 0;
}

static const char *cname (prvm_prog_t *prog, prvm_edict_t *e) { return PRVM_GetString(prog, PRVM_serveredictstring(e, classname)); }

static client_t *self_client (void)
{
	int i;
	if (!sv.active) return NULL;
	for (i = 0; i < svs.maxclients; i++) {
		client_t *c = &svs.clients[i];
		if (c->active && c->netconnection && c->spawned && c->edict) return c;
	}
	return NULL;
}

static int is_player (prvm_prog_t *prog, prvm_edict_t *e) { return !e->priv.required->free && !strcmp(cname(prog, e), "player"); }

static int attack_time_ofs (prvm_prog_t *prog, prvm_edict_t *e)
{
	int w = (int)PRVM_serveredictfloat(e, weapon);
	if (fo_afor >= 0 && w >= 1 && w <= 39) return fo_afor + (w - 1);
	return fo_afs;
}

/* the game's own kill count for an agent: scorekeeper.scores[SP_KILLS]; -1 when unreadable */
static float game_kills (prvm_prog_t *prog, prvm_edict_t *self)
{
	int sk;
	prvm_edict_t *k;
	if (fo_scorekeeper < 0 || fo_scores < 0 || go_spkills < 0) return -1;
	sk = field_edict(prog, self, fo_scorekeeper);
	if (sk <= 0 || sk >= prog->num_edicts) return -1;
	k = PRVM_EDICT_NUM(sk);
	if (k->priv.required->free) return -1;
	return fld(prog, k, fo_scores + (int)prog->globals.fp[go_spkills]);
}

static int edict_owner (prvm_prog_t *prog, prvm_edict_t *e)
{
	int n = field_edict(prog, e, fo_realowner);
	return n ? n : PRVM_serveredictedict(e, owner);
}

/* number of the client behind an inflictor, 0 if none */
static int attacker_num (prvm_prog_t *prog, int edictnum)
{
	prvm_edict_t *e;
	int depth;
	for (depth = 0; depth < 3; depth++) {
		if (edictnum <= 0 || edictnum >= prog->num_edicts) return 0;
		if (edictnum <= svs.maxclients) return edictnum;
		e = PRVM_EDICT_NUM(edictnum);
		if (e->priv.required->free) { edictnum = ow_snap[edictnum]; continue; }
		edictnum = edict_owner(prog, e);
	}
	return 0;
}

static void ev_add (const char *type, const char *src, const char *tgt, double amount, int has_amount, const char *detail)
{
	char amt[64];
	int n;
	if (has_amount) dpsnprintf(amt, sizeof(amt), "%.3f", amount); else strlcpy(amt, "null", sizeof(amt));
	n = dpsnprintf(ufa_ev + ufa_ev_len, sizeof(ufa_ev) - ufa_ev_len,
		"%s{\"type\":\"%s\",\"tick\":%ld,\"source\":%s,\"target\":%s,\"amount\":%s,\"detail\":%s}",
		ufa_ev_n ? "," : "", type, ufa_frames, src, tgt, amt, detail);
	if (n > 0 && ufa_ev_len + n < sizeof(ufa_ev) - 1) { ufa_ev_len += n; ufa_ev_n++; }
}

/* runs in the server frame, after SV_Physics and before SV_SendClientMessages */
void UFA_ServerFrameDone (void)
{
	prvm_prog_t *prog = SVVM_prog;
	client_t *c;
	prvm_edict_t *self, *e;
	int i, selfnum, nvict = 0, vict[UFA_MAXC], vict_direct[UFA_MAXC];
	float attack, ammo[5], frags, take, pushl;
	char src[32], tgt[32];

	if (!ufa_armed || !sv.active) return;
	c = self_client();
	if (!c) { p_valid = 0; return; }
	fo_resolve(prog);
	self = c->edict;
	selfnum = PRVM_NUM_FOR_EDICT(self);
	if (!is_player(prog, self)) p_valid = 0;
	attack = fld(prog, self, attack_time_ofs(prog, self));
	ammo[0] = PRVM_serveredictfloat(self, ammo_shells); ammo[1] = PRVM_serveredictfloat(self, ammo_nails);
	ammo[2] = PRVM_serveredictfloat(self, ammo_rockets); ammo[3] = PRVM_serveredictfloat(self, ammo_cells);
	ammo[4] = fld(prog, self, fo_fuel);
	frags = game_kills(prog, self);
	pushl = fld(prog, self, fo_pushl);

	if (p_valid) {
		int dead_now = PRVM_serveredictfloat(self, deadflag) != 0 || PRVM_serveredictfloat(self, health) <= 0;
		int fired = 0, picked = 0, items, weapons;
		char dsrc[32];
		items = (int)PRVM_serveredictfloat(self, items);
		weapons = (int)fld(prog, self, fo_weapons);
		/* dmg_take and dmg_inflictor are only kept under g_player_damage_screen_effects (shipped 0),
		 * so damage is the fall in health plus armor. A fresh pushltime names a player attacker.
		 * Without one the fall is world or own damage, which the game does not tell apart here. */
		take = (p_health + p_armor) - (PRVM_serveredictfloat(self, health) + PRVM_serveredictfloat(self, armorvalue));
		strlcpy(src, "null", sizeof(src));
		dsrc[0] = 0;
		{
			int fresh = pushl != p_pushl && pushl > sv.time;
			if (!p_dead && (fresh ? take > 0 : take >= 1)) {
				int a = fresh ? field_edict(prog, self, fo_pusher) : 0;
				if (a > 0 && a <= svs.maxclients && a != selfnum) dpsnprintf(src, sizeof(src), "%d", a);
				else strlcpy(dsrc, "\"self_or_hazard\"", sizeof(dsrc));
				ev_add("damage_taken", src, "\"self\"", take, 1, dsrc[0] ? dsrc : "null");
			}
		}
		if (dead_now && !p_dead) ev_add("death", src, "\"self\"", 0, 0, dsrc[0] ? dsrc : "null");
		if (!dead_now && p_dead) ev_add("respawn", "null", "\"self\"", 0, 0, "null");
		if (attack > p_attack && !dead_now && (in_attack.state & 1)) fired = 1;
		for (i = 0; i < 4; i++) if (ammo[i] < p_ammo[i] && !dead_now && (in_attack.state & 1)) fired = 1;
		if (fired) {
			char d[32];
			dpsnprintf(d, sizeof(d), "\"weapon_%d\"", (int)PRVM_serveredictfloat(self, weapon));
			ev_add("weapon_fired", "\"self\"", "null", 0, 0, d);
		}
		if (!dead_now && !p_dead) {
			/* IT_AMMO bits only name the current weapon's ammo type: they flip on a weapon change */
			if ((weapons & ~p_weapons) || (items & ~p_items & ~8064)) picked = 1;
			for (i = 0; i < 5; i++) if (ammo[i] > p_ammo[i]) picked = 1;
			/* one-frame jumps only: regeneration moves health and armor well under 1 per frame */
			if (PRVM_serveredictfloat(self, health) >= p_health + 5) picked = 1;
			if (PRVM_serveredictfloat(self, armorvalue) >= p_armor + 5) picked = 1;
			if (picked) ev_add("pickup", "\"self\"", "null", 0, 0, "null");
		}
		p_items = items; p_weapons = weapons;
	} else {
		p_items = (int)PRVM_serveredictfloat(self, items);
		p_weapons = (int)fld(prog, self, fo_weapons);
	}

	/* other players, see the file header */
	for (i = 1; i <= svs.maxclients && i <= UFA_MAXC; i++) {
		client_t *o = &svs.clients[i - 1];
		float hp, ar, pl, d;
		int alive, fresh;
		e = PRVM_EDICT_NUM(i);
		if (e == self || !o->active || !is_player(prog, e)) { e_valid[i] = 0; continue; }
		hp = PRVM_serveredictfloat(e, health); ar = PRVM_serveredictfloat(e, armorvalue);
		pl = fld(prog, e, fo_pushl);
		alive = PRVM_serveredictfloat(e, deadflag) == 0 && hp > 0;
		if (e_valid[i] && e_alive[i] && field_edict(prog, e, fo_pusher) == selfnum) {
			fresh = pl != e_pushl[i] && pl > sv.time;
			d = (e_hp[i] + e_ar[i]) - (hp + ar);
			if (fresh && d > 0) {
				dpsnprintf(tgt, sizeof(tgt), "%d", i);
				ev_add("damage_dealt", "\"self\"", tgt, d, 1, "null");
				ev_add("hit", "\"self\"", tgt, d, 1, "null");
			}
			if (!alive && pl > sv.time && nvict < UFA_MAXC) { vict[nvict] = i; vict_direct[nvict] = fresh; nvict++; }
		}
		e_hp[i] = hp; e_ar[i] = ar; e_pushl[i] = pl; e_alive[i] = alive; e_valid[i] = 1;
	}
	if (p_valid && frags > p_frags && p_frags >= 0) {
		float owed = frags - p_frags;
		for (i = 0; i < nvict && owed > 0; i++, owed -= 1) {
			dpsnprintf(tgt, sizeof(tgt), "%d", vict[i]);
			ev_add("kill", "\"self\"", tgt, 1, 1, vict_direct[i] ? "\"direct\"" : "\"pushed_into_hazard\"");
		}
		if (owed > 0) ev_add("kill", "\"self\"", "null", owed, 1, "\"frag_credit_no_victim_matched\"");
	}

	for (i = svs.maxclients + 1; i < prog->num_edicts && i < MAX_EDICTS; i++) {
		e = PRVM_EDICT_NUM(i);
		ow_snap[i] = e->priv.required->free ? 0 : edict_owner(prog, e);
	}

	p_health = PRVM_serveredictfloat(self, health); p_armor = PRVM_serveredictfloat(self, armorvalue);
	p_frags = frags; p_attack = attack; p_pushl = pushl;
	p_dead = PRVM_serveredictfloat(self, deadflag) != 0 || PRVM_serveredictfloat(self, health) <= 0;
	memcpy(p_ammo, ammo, sizeof(ammo));
	p_valid = is_player(prog, self);
}

/* ------------------------------------------------------------------ state */
static void write_state (const char *status)
{
	prvm_prog_t *prog = SVVM_prog;
	client_t *c = NULL;
	prvm_edict_t *self = NULL;
	int i, first = 1;
	out_add("{\"status\":\"%s\",\"frame\":%ld,\"sv_time\":%.6f,\"map\":", status, ufa_frames,
		sv.active ? sv.time : 0.0);
	json_str(sv.active ? sv.name : "");
	out_add(",\"cls_state\":%d,\"signon\":%d,\"intermission\":%d,\"fov_x\":%.3f,\"vid_w\":%d,\"vid_h\":%d",
		(int)cls.state, cls.signon, cl.intermission, scr_fov.value, vid.width, vid.height);
	UFA_Xrand_Select(0);
	out_add(",\"rng\":%u,\"edicts\":%d,\"ticrate\":%.7f,\"slowmo\":%.4f", UFA_Xrand_Hash(), sv.active ? prog->num_edicts : 0,
		Cvar_VariableValue("sys_ticrate"), Cvar_VariableValue("slowmo"));
	if (sv.active) {
		fo_resolve(prog);
		c = self_client();
		self = c ? c->edict : NULL;
	}
	if (self) {
		prvm_edict_t *s = self;
		out_add(",\"self\":{\"num\":%d,\"cn\":", PRVM_NUM_FOR_EDICT(s));
		json_str(cname(prog, s));
		out_add(",\"pos\":[%.3f,%.3f,%.3f],\"vel\":[%.3f,%.3f,%.3f],\"v_angle\":[%.4f,%.4f,%.4f],"
			"\"cl_angle\":[%.4f,%.4f],\"view_ofs\":%.3f,\"health\":%.2f,\"health_limit\":%.2f,\"armor\":%.2f,\"weapon\":%d,"
			"\"switchweapon\":%d,\"clip\":%.0f,\"clipmax\":%.0f,\"ammo\":[%.0f,%.0f,%.0f,%.0f,%.0f],\"items\":%d,"
			"\"weapons\":%d,\"deadflag\":%.0f,\"frags\":%.0f,\"crouch\":%.0f,\"flags\":%d,\"team\":%.0f,\"name\":",
			PRVM_serveredictvector(s, origin)[0], PRVM_serveredictvector(s, origin)[1], PRVM_serveredictvector(s, origin)[2],
			PRVM_serveredictvector(s, velocity)[0], PRVM_serveredictvector(s, velocity)[1], PRVM_serveredictvector(s, velocity)[2],
			PRVM_serveredictvector(s, v_angle)[0], PRVM_serveredictvector(s, v_angle)[1], PRVM_serveredictvector(s, v_angle)[2],
			cl.viewangles[0], cl.viewangles[1], PRVM_serveredictvector(s, view_ofs)[2],
			PRVM_serveredictfloat(s, health), Cvar_VariableValue("g_balance_health_limit"), PRVM_serveredictfloat(s, armorvalue),
			(int)PRVM_serveredictfloat(s, weapon),
			(int)fld(prog, s, fo_switchw), fld(prog, s, fo_clip), fld(prog, s, fo_clipmax),
			PRVM_serveredictfloat(s, ammo_shells), PRVM_serveredictfloat(s, ammo_nails), PRVM_serveredictfloat(s, ammo_rockets),
			PRVM_serveredictfloat(s, ammo_cells), fld(prog, s, fo_fuel), (int)PRVM_serveredictfloat(s, items),
			(int)fld(prog, s, fo_weapons), PRVM_serveredictfloat(s, deadflag), game_kills(prog, s), fld(prog, s, fo_crouch),
			(int)PRVM_serveredictfloat(s, flags), PRVM_serveredictfloat(s, team));
		json_str(c->name);
		out_add("}");
	} else {
		out_add(",\"self\":null");
	}
	out_add(",\"actors\":[");
	if (self) {
		vec3_t eye;
		VectorCopy(PRVM_serveredictvector(self, origin), eye);
		eye[2] += PRVM_serveredictvector(self, view_ofs)[2];
		for (i = 1; i <= svs.maxclients; i++) {
			client_t *o = &svs.clients[i - 1];
			prvm_edict_t *e = PRVM_EDICT_NUM(i);
			vec3_t tgt;
			trace_t tr;
			int los;
			if (e == self || !o->active || !is_player(prog, e)) continue;
			VectorCopy(PRVM_serveredictvector(e, origin), tgt);
			tgt[2] += PRVM_serveredictvector(e, view_ofs)[2];
			tr = SV_TraceLine(eye, tgt, MOVE_NOMONSTERS, self, SUPERCONTENTS_SOLID, 0, 0);
			los = tr.fraction >= 1.0 && !tr.allsolid && !tr.startsolid;
			out_add("%s{\"id\":%d,\"bot\":%d,\"pos\":[%.3f,%.3f,%.3f],\"health\":%.2f,\"armor\":%.2f,"
				"\"deadflag\":%.0f,\"team\":%.0f,\"frags\":%.0f,\"los\":%d,\"yaw\":%.3f,\"name\":",
				first ? "" : ",", i, o->netconnection == NULL,
				PRVM_serveredictvector(e, origin)[0], PRVM_serveredictvector(e, origin)[1], PRVM_serveredictvector(e, origin)[2],
				PRVM_serveredictfloat(e, health), PRVM_serveredictfloat(e, armorvalue), PRVM_serveredictfloat(e, deadflag),
				PRVM_serveredictfloat(e, team), game_kills(prog, e), los, PRVM_serveredictvector(e, angles)[1]);
			json_str(o->name);
			out_add("}");
			first = 0;
		}
	}
	out_add("],\"events\":[%s]}", ufa_ev);
	ufa_ev_len = 0; ufa_ev[0] = 0; ufa_ev_n = 0;
}

/* ------------------------------------------------------------------ input */
static void release_all (void)
{
	in_forward.state = in_back.state = in_moveleft.state = in_moveright.state = 0;
	in_attack.state = in_jump.state = in_use.state = in_button5.state = 0;
	in_impulse = 0;
}

static void clear_trackers (void)
{
	p_valid = 0;
	memset(e_valid, 0, sizeof(e_valid));
	memset(ow_snap, 0, sizeof(ow_snap));
	ufa_ev_len = 0; ufa_ev[0] = 0; ufa_ev_n = 0;
}

static void apply_step_frame (void)
{
	cl.viewangles[YAW] += cmd_dyaw / UFA_FRAMES;
	cl.viewangles[PITCH] -= cmd_dpitch / UFA_FRAMES;   /* Quake pitch is positive DOWN */
	cl.viewangles[YAW] = ANGLEMOD(cl.viewangles[YAW]);
	if (cl.viewangles[PITCH] > 180) cl.viewangles[PITCH] -= 360;
	/* Pass 3: the shipped engine bound (CL_AdjustAngles, in_pitch_min -90 / in_pitch_max 90,
	 * unset by any shipped cfg), not a tighter limit of the hook's own. */
	cl.viewangles[PITCH] = bound(in_pitch_min.value, cl.viewangles[PITCH], in_pitch_max.value);
}

static void cmd_step (const char *args)
{
	int fwd = 0, side = 0, fire = 0, jump = 0, crouch = 0, use = 0, imp = 0;
	cmd_dyaw = cmd_dpitch = 0;
	sscanf(args, "%f %f %d %d %d %d %d %d %d", &cmd_dyaw, &cmd_dpitch, &fwd, &side, &fire, &jump, &crouch, &use, &imp);
	in_forward.state = fwd > 0; in_back.state = fwd < 0;
	in_moveright.state = side > 0; in_moveleft.state = side < 0;
	in_attack.state = fire ? 1 : 0;
	in_jump.state = jump ? 1 : 0;
	in_button5.state = crouch ? 1 : 0;
	in_use.state = use ? 1 : 0;
	if (imp) in_impulse = imp;
	frames_left = UFA_FRAMES;
	mode = M_STEP;
}

static void cmd_reset (const char *args)
{
	unsigned seed = 1;
	char buf[128];
	strlcpy(r_map, "aggressor", sizeof(r_map));
	r_warm = 30;
	sscanf(args, "%u %63s %d", &seed, r_map, &r_warm);
	release_all();
	cmd_dyaw = cmd_dpitch = 0;
	dpsnprintf(buf, sizeof(buf), "sv_random_seed %u\nmap %s\n", seed, r_map);
	Cbuf_AddText(buf);
	UFA_Xrand_Seed((unsigned long long)seed);
	clear_trackers();
	r_guard = 0; r_pulse = 0; r_warmed = 0;
	mode = M_RESET;
}

/* returns 1 when another frame must run */
static int reset_frame (void)
{
	prvm_prog_t *prog = SVVM_prog;
	client_t *c = NULL;
	int joined = 0;
	if (++r_guard > 6000) {
		release_all(); ufa_frames = 0;
		write_state("no_player"); reply();
		mode = M_IDLE;
		return 0;
	}
	if (r_guard <= 2) return 1;                 /* let the queued map command run */
	if (sv.active && cls.signon == SIGNONS && strcmp(sv.name, r_map) == 0) {
		c = self_client();
		if (c) joined = is_player(prog, c->edict) && PRVM_serveredictfloat(c->edict, deadflag) == 0;
	}
	if (!joined) {
		/* the shipped join rule: an observer pressing jump becomes a player */
		if (c) { r_pulse++; in_jump.state = (r_pulse % 8) >= 4 ? 1 : 0; }
		return 1;
	}
	in_jump.state = 0;
	if (r_warmed++ < r_warm) return 1;
	ufa_frames = 0;
	ufa_ev_len = 0; ufa_ev[0] = 0; ufa_ev_n = 0;
	write_state("ok"); reply();
	mode = M_IDLE;
	return 0;
}

static void cmd_draw (int n)
{
	int k, old = ufa_norender;
	ufa_norender = 0;
	if (n < 1) n = 3;
	UFA_Xrand_Select(1);
	for (k = 0; k < n; k++) CL_UpdateScreen();
	ufa_norender = old;
	out_add("{\"status\":\"ok\",\"drawn\":%d}", n);
	reply();
}

static void read_command (void)
{
	char *nl;
	for (;;) {
		while (!(nl = (char *)memchr(ufa_line, '\n', ufa_line_len))) {
			ssize_t n;
			if (ufa_line_len >= sizeof(ufa_line) - 1) ufa_line_len = 0;
			n = recv(ufa_sock, ufa_line + ufa_line_len, sizeof(ufa_line) - 1 - ufa_line_len, 0);
			if (n <= 0) { if (n < 0 && errno == EINTR) continue; Sys_Quit(0); }
			ufa_line_len += n;
		}
		*nl = 0;
		if (nl > ufa_line && nl[-1] == '\r') nl[-1] = 0;
		switch (ufa_line[0]) {
		case 'R': cmd_reset(ufa_line + 1); break;
		case 'S': cmd_step(ufa_line + 1); break;
		case 'D': cmd_draw(atoi(ufa_line + 1)); break;
		case 'C':
			Cbuf_AddText(ufa_line + 2); Cbuf_AddText("\n");
			cmd_dyaw = cmd_dpitch = 0;
			frames_left = 1; mode = M_STEP;
			break;
		case 'Q': out_add("{\"status\":\"bye\"}"); reply(); Sys_Quit(0); break;
		default: out_add("{\"status\":\"error\",\"error\":\"bad command\"}"); reply(); break;
		}
		ufa_line_len -= (nl + 1 - ufa_line);
		memmove(ufa_line, nl + 1, ufa_line_len);
		if (mode != M_IDLE) return;
	}
}

void UFA_Init (void)
{
	const char *s = getenv("UFA_PORT");
	int lsock, port, one = 1;
	struct sockaddr_in addr;
	if (!s || !*s) return;
	ufa_armed = 1;
	ufa_norender = getenv("UFA_RENDER") ? 0 : 1;
	port = atoi(s);
	lsock = socket(AF_INET, SOCK_STREAM, 0);
	setsockopt(lsock, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	memset(&addr, 0, sizeof(addr));
	addr.sin_family = AF_INET;
	addr.sin_port = htons(port);
	addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
	if (bind(lsock, (struct sockaddr *)&addr, sizeof(addr)) < 0) Sys_Error("ufa: bind %d failed", port);
	listen(lsock, 1);
	fprintf(stderr, "UFA hook listening on %d\n", port);
	ufa_sock = accept(lsock, NULL, NULL);
	close(lsock);
	setsockopt(ufa_sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
}

/* The shipped config sets sys_ticrate 0.032 and map start restores it, which would make a control
 * step 128 ms. The tick is held at 1/30 s every frame so that a step is 133.3 ms of game time. */
static void force_ticrate (void)
{
	if (sys_ticrate.value != UFA_TICRATE) Cvar_SetValueQuick(&sys_ticrate, UFA_TICRATE);
}

/* called at the top of every Host_Main iteration when armed; returns when a frame is owed */
void UFA_FrameBegin (void)
{
	key_dest = key_game;
	key_consoleactive = 0;
	for (;;) {
		switch (mode) {
		case M_STEP:
			if (frames_left > 0) {
				frames_left--;
				apply_step_frame();
				ufa_frames++;
				force_ticrate();
				return;
			}
			write_state("ok"); reply();
			cmd_dyaw = cmd_dpitch = 0;
			in_impulse = 0;
			mode = M_IDLE;
			break;
		case M_RESET:
			if (reset_frame()) { force_ticrate(); return; }
			break;
		default:
			read_command();
			break;
		}
	}
}
