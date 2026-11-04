/*
 * ufa_hook.c -- Universal FPS Adapter T1 hook for DarkPlaces (Nexuiz 2.5.2 engine source).
 *
 * Compiled only with -DUFA_HOOK, armed only when the environment variable UFA_PORT is set.
 * Disarmed, ufa_armed stays 0 and every guarded branch in host.c and sv_main.c falls through
 * to the stock code.
 *
 * Armed, Host_Main calls UFA_FrameBegin() at the top of every loop iteration. The hook owns
 * the clock: each iteration is one engine frame of exactly 1/60 s, and it blocks on the TCP
 * socket whenever no frame is owed. Wire protocol, one line per request, one JSON line back:
 *   R <seed> <map> <warm_frames>   reset: sv_random_seed <seed>, "map <map>", join, warm up
 *   S <dyaw> <dpitch> <fwd> <side> <fire> <jump> <crouch> <use> <impulse>
 *                                  one control step = 8 frames of 1/60 s = 133.3 ms
 *   D                              draw frames (for a screenshot)
 *   C <console text>               run console text and one frame
 *   Q                              quit
 * State comes from the server's edicts, line of sight from the server's own SV_Move, and
 * events are derived after every SV_Physics from authoritative fields, before
 * SV_SendClientMessages clears dmg_take and dmg_save for the real client.
 *
 * Damage to a bot cannot be read from its dmg_take: bot_think clears that field inside the
 * same server frame, after the agent (edict 1) has fired, so most hits would vanish. The shipped
 * PlayerDamage stamps .pusher and .pushltime on every hit by a player, and neither is cleared:
 * a changed pushltime with pusher == agent is the hit, the fall in health plus armor its amount.
 * The game's own totalfrags decides a kill. A projectile is freed in the frame it explodes,
 * which zeroes its owner, so owners are snapshotted every frame for attribution.
 */
#include "quakedef.h"
#include "progsvm.h"
#include "cl_collision.h"

#include <stdarg.h>
#include <errno.h>
#include <unistd.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>

#undef vsnprintf

#define UFA_FRAMES 8
#define UFA_MAXC 64

int ufa_armed = 0;
int ufa_norender = 0;

extern kbutton_t in_forward, in_back, in_moveleft, in_moveright, in_attack, in_jump, in_use, in_button5;
extern int in_impulse;
extern cvar_t scr_fov;
extern cvar_t in_pitch_min, in_pitch_max;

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
static int fo_ok = 0, fo_realowner, fo_totalfrags, fo_crouch, fo_afor, fo_afs, fo_weapons, fo_fuel, fo_pusher, fo_pushl;
static const void *fo_prog_key = NULL;

/* previous-frame snapshot */
static float p_health, p_armor, p_frags, p_attack, p_ammo[5], p_pushl;
static int p_dead, p_items, p_weapons, p_valid = 0;
static float e_hp[UFA_MAXC + 1], e_ar[UFA_MAXC + 1], e_pushl[UFA_MAXC + 1];
static int e_alive[UFA_MAXC + 1], e_valid[UFA_MAXC + 1];
static int ow_snap[MAX_EDICTS];

/* separate rand() streams for the server and the client side of a frame */
static char rs_sv[256], rs_cl[256];
void UFA_RandClient (void) { if (ufa_armed) setstate(rs_cl); }
void UFA_RandServer (void) { if (ufa_armed) setstate(rs_sv); }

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

/* ------------------------------------------------------------------ helpers (VM active) */
static void fo_resolve (void)
{
	if (fo_ok && fo_prog_key == (const void *)prog->edictprivate) return;
	fo_realowner = PRVM_ED_FindFieldOffset("realowner");
	fo_totalfrags = PRVM_ED_FindFieldOffset("totalfrags");
	fo_crouch = PRVM_ED_FindFieldOffset("crouch");
	fo_afor = PRVM_ED_FindFieldOffset("attack_finished_for");
	fo_afs = PRVM_ED_FindFieldOffset("attack_finished_single");
	fo_weapons = PRVM_ED_FindFieldOffset("weapons");
	fo_fuel = PRVM_ED_FindFieldOffset("ammo_fuel");
	fo_pusher = PRVM_ED_FindFieldOffset("pusher");
	fo_pushl = PRVM_ED_FindFieldOffset("pushltime");
	fo_prog_key = (const void *)prog->edictprivate;
	fo_ok = 1;
}

static float fld (prvm_edict_t *e, int ofs)
{
	prvm_eval_t *v = PRVM_EDICTFIELDVALUE(e, ofs);
	return (ofs >= 0 && v) ? v->_float : 0;
}

static const char *cname (prvm_edict_t *e) { return PRVM_GetString(e->fields.server->classname); }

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

static int is_player (prvm_edict_t *e) { return !e->priv.server->free && !strcmp(cname(e), "player"); }

static int attack_time_ofs (prvm_edict_t *e)
{
	int w = (int)e->fields.server->weapon;
	if (fo_afor >= 0 && w >= 1 && w <= 16) return fo_afor + (w - 1);
	return fo_afs;
}

/* number of the client behind an inflictor, 0 if none */
static int attacker_num (int edictnum)
{
	prvm_edict_t *e;
	int n, depth;
	for (depth = 0; depth < 3; depth++) {
		if (edictnum <= 0 || edictnum >= prog->num_edicts) return 0;
		if (edictnum <= svs.maxclients) return edictnum;
		e = PRVM_EDICT_NUM(edictnum);
		if (e->priv.server->free) { edictnum = ow_snap[edictnum]; continue; }
		n = 0;
		if (fo_realowner >= 0) { prvm_eval_t *v = PRVM_EDICTFIELDVALUE(e, fo_realowner); if (v) n = v->edict; }
		if (!n) n = e->fields.server->owner;
		edictnum = n;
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

static int edict_owner (prvm_edict_t *e)
{
	int n = 0;
	if (fo_realowner >= 0) { prvm_eval_t *v = PRVM_EDICTFIELDVALUE(e, fo_realowner); if (v) n = v->edict; }
	return n ? n : e->fields.server->owner;
}

static int field_edict (prvm_edict_t *e, int ofs)
{
	prvm_eval_t *v = ofs >= 0 ? PRVM_EDICTFIELDVALUE(e, ofs) : NULL;
	return v ? v->edict : 0;
}

/* runs inside the server VM frame, after SV_Physics and before SV_SendClientMessages */
void UFA_ServerFrameDone (void)
{
	client_t *c;
	prvm_edict_t *self, *e;
	int i, selfnum, kills_seen = 0, nvict = 0, vict[UFA_MAXC], vict_direct[UFA_MAXC];
	float attack, ammo[5], frags, take, pushl;
	char src[32], tgt[32];

	if (!ufa_armed || !sv.active) return;
	c = self_client();
	if (!c) { p_valid = 0; return; }
	fo_resolve();
	self = c->edict;
	selfnum = PRVM_NUM_FOR_EDICT(self);
	if (!is_player(self)) p_valid = 0;
	attack = fld(self, attack_time_ofs(self));
	ammo[0] = self->fields.server->ammo_shells; ammo[1] = self->fields.server->ammo_nails;
	ammo[2] = self->fields.server->ammo_rockets; ammo[3] = self->fields.server->ammo_cells;
	ammo[4] = fld(self, fo_fuel);
	frags = fld(self, fo_totalfrags);
	pushl = fo_pushl >= 0 ? fld(self, fo_pushl) : 0;

	if (p_valid) {
		int dead_now = self->fields.server->deadflag != 0 || self->fields.server->health <= 0;
		int fired = 0, picked = 0, items, weapons;
		char dsrc[32];
		items = (int)self->fields.server->items;
		weapons = (int)fld(self, fo_weapons);
		take = self->fields.server->dmg_take + self->fields.server->dmg_save;
		strlcpy(src, "null", sizeof(src));
		dsrc[0] = 0;
		if (take > 0 && !p_dead) {
			int inf = self->fields.server->dmg_inflictor;
			int a = attacker_num(inf);
			/* an inflictor created and freed inside one frame left no owner: use the game's pusher */
			if (!a && inf && pushl != p_pushl && pushl > 0) a = field_edict(self, fo_pusher);
			if (a == selfnum) { strlcpy(src, "\"self\"", sizeof(src)); strlcpy(dsrc, "\"self_damage\"", sizeof(dsrc)); }
			else if (a > 0 && a <= svs.maxclients) dpsnprintf(src, sizeof(src), "%d", a);
			else strlcpy(dsrc, "\"hazard\"", sizeof(dsrc));
			ev_add("damage_taken", src, "\"self\"", take, 1, dsrc[0] ? dsrc : "null");
		}
		if (dead_now && !p_dead) ev_add("death", src, "\"self\"", 0, 0, dsrc[0] ? dsrc : "null");
		if (!dead_now && p_dead) ev_add("respawn", "null", "\"self\"", 0, 0, "null");
		if (attack > p_attack && !dead_now && (in_attack.state & 1)) fired = 1;
		for (i = 0; i < 4; i++) if (ammo[i] < p_ammo[i] && !dead_now && (in_attack.state & 1)) fired = 1;
		if (fired) {
			char d[32];
			dpsnprintf(d, sizeof(d), "\"weapon_%d\"", (int)self->fields.server->weapon);
			ev_add("weapon_fired", "\"self\"", "null", 0, 0, d);
		}
		if (!dead_now && !p_dead) {
			/* IT_AMMO bits only name the current weapon's ammo type: they flip on a weapon change */
			if ((weapons & ~p_weapons) || (items & ~p_items & ~8064)) picked = 1;
			for (i = 0; i < 5; i++) if (ammo[i] > p_ammo[i]) picked = 1;
			/* one-frame jumps only: regeneration moves health and armor well under 1 per frame */
			if (self->fields.server->health >= p_health + 5) picked = 1;
			if (self->fields.server->armorvalue >= p_armor + 5) picked = 1;
			if (picked) ev_add("pickup", "\"self\"", "null", 0, 0, "null");
		}
		p_items = items; p_weapons = weapons;
	} else {
		p_items = (int)self->fields.server->items;
		p_weapons = (int)fld(self, fo_weapons);
	}

	/* other players, see the file header for why dmg_take is not used */
	for (i = 1; i <= svs.maxclients && i <= UFA_MAXC; i++) {
		client_t *o = &svs.clients[i - 1];
		float hp, ar, pl, d;
		int alive, fresh;
		e = PRVM_EDICT_NUM(i);
		if (e == self || !o->active || !is_player(e)) { e_valid[i] = 0; continue; }
		hp = e->fields.server->health; ar = e->fields.server->armorvalue;
		pl = fo_pushl >= 0 ? fld(e, fo_pushl) : 0;
		alive = e->fields.server->deadflag == 0 && hp > 0;
		if (e_valid[i] && e_alive[i] && field_edict(e, fo_pusher) == selfnum) {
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
	if (p_valid && frags > p_frags) {
		float owed = frags - p_frags;
		for (i = 0; i < nvict && owed > 0; i++, owed -= 1, kills_seen++) {
			dpsnprintf(tgt, sizeof(tgt), "%d", vict[i]);
			ev_add("kill", "\"self\"", tgt, 1, 1, vict_direct[i] ? "\"direct\"" : "\"pushed_into_hazard\"");
		}
		if (owed > 0) ev_add("kill", "\"self\"", "null", owed, 1, "\"frag_credit_no_victim_matched\"");
	}

	for (i = svs.maxclients + 1; i < prog->num_edicts && i < MAX_EDICTS; i++) {
		e = PRVM_EDICT_NUM(i);
		ow_snap[i] = e->priv.server->free ? 0 : edict_owner(e);
	}

	p_health = self->fields.server->health; p_armor = self->fields.server->armorvalue;
	p_frags = frags; p_attack = attack; p_pushl = pushl;
	p_dead = self->fields.server->deadflag != 0 || self->fields.server->health <= 0;
	memcpy(p_ammo, ammo, sizeof(ammo));
	p_valid = is_player(self);
}

static int prog_edict_count (void)
{
	int n;
	SV_VM_Begin(); n = prog->num_edicts; SV_VM_End();
	return n;
}

/* ------------------------------------------------------------------ state */
static void write_state (const char *status)
{
	client_t *c = NULL;
	prvm_edict_t *self = NULL;
	int i, first = 1;
	out_add("{\"status\":\"%s\",\"frame\":%ld,\"sv_time\":%.6f,\"map\":", status, ufa_frames,
		sv.active ? sv.time : 0.0);
	json_str(sv.active ? sv.name : "");
	out_add(",\"cls_state\":%d,\"signon\":%d,\"intermission\":%d,\"fov_x\":%.3f,\"vid_w\":%d,\"vid_h\":%d",
		(int)cls.state, cls.signon, cl.intermission, scr_fov.value, vid.width, vid.height);
	{
		unsigned h = 2166136261u;
		size_t k;
		for (k = 0; k < sizeof(rs_sv); k++) h = (h ^ (unsigned char)rs_sv[k]) * 16777619u;
		out_add(",\"rng\":%u,\"edicts\":%d", h, sv.active ? prog_edict_count() : 0);
	}
	if (sv.active) {
		SV_VM_Begin();
		fo_resolve();
		c = self_client();
		self = c ? c->edict : NULL;
	}
	if (self) {
		prvm_edict_t *s = self;
		out_add(",\"self\":{\"num\":%d,\"cn\":", PRVM_NUM_FOR_EDICT(s));
		json_str(cname(s));
		out_add(",\"pos\":[%.3f,%.3f,%.3f],\"vel\":[%.3f,%.3f,%.3f],\"v_angle\":[%.4f,%.4f,%.4f],"
			"\"cl_angle\":[%.4f,%.4f],\"view_ofs\":%.3f,\"health\":%.2f,\"health_limit\":%.2f,\"armor\":%.2f,\"weapon\":%d,"
			"\"switchweapon\":%d,\"currentammo\":%.0f,\"ammo\":[%.0f,%.0f,%.0f,%.0f,%.0f],\"items\":%d,"
			"\"weapons\":%d,\"deadflag\":%.0f,\"frags\":%.0f,\"crouch\":%.0f,\"flags\":%d,\"team\":%.0f,\"name\":",
			s->fields.server->origin[0], s->fields.server->origin[1], s->fields.server->origin[2],
			s->fields.server->velocity[0], s->fields.server->velocity[1], s->fields.server->velocity[2],
			s->fields.server->v_angle[0], s->fields.server->v_angle[1], s->fields.server->v_angle[2],
			cl.viewangles[0], cl.viewangles[1], s->fields.server->view_ofs[2],
			s->fields.server->health, Cvar_VariableValue("g_balance_health_limit"), s->fields.server->armorvalue,
			(int)s->fields.server->weapon,
			(int)fld(s, PRVM_ED_FindFieldOffset("switchweapon")), s->fields.server->currentammo,
			s->fields.server->ammo_shells, s->fields.server->ammo_nails, s->fields.server->ammo_rockets,
			s->fields.server->ammo_cells, fld(s, fo_fuel), (int)s->fields.server->items,
			(int)fld(s, fo_weapons), s->fields.server->deadflag, fld(s, fo_totalfrags), fld(s, fo_crouch),
			(int)s->fields.server->flags, s->fields.server->team);
		json_str(c->name);
		out_add("}");
	} else {
		out_add(",\"self\":null");
	}
	out_add(",\"actors\":[");
	if (self) {
		vec3_t eye;
		VectorCopy(self->fields.server->origin, eye);
		eye[2] += self->fields.server->view_ofs[2];
		for (i = 1; i <= svs.maxclients; i++) {
			client_t *o = &svs.clients[i - 1];
			prvm_edict_t *e = PRVM_EDICT_NUM(i);
			vec3_t tgt;
			trace_t tr;
			int los;
			if (e == self || !o->active || !is_player(e)) continue;
			VectorCopy(e->fields.server->origin, tgt);
			tgt[2] += e->fields.server->view_ofs[2];
			tr = SV_Move(eye, vec3_origin, vec3_origin, tgt, MOVE_NOMONSTERS, self, SUPERCONTENTS_SOLID);
			los = tr.fraction >= 1.0 && !tr.allsolid && !tr.startsolid;
			out_add("%s{\"id\":%d,\"bot\":%d,\"pos\":[%.3f,%.3f,%.3f],\"health\":%.2f,\"armor\":%.2f,"
				"\"deadflag\":%.0f,\"team\":%.0f,\"frags\":%.0f,\"los\":%d,\"yaw\":%.3f,\"name\":",
				first ? "" : ",", i, o->netconnection == NULL,
				e->fields.server->origin[0], e->fields.server->origin[1], e->fields.server->origin[2],
				e->fields.server->health, e->fields.server->armorvalue, e->fields.server->deadflag,
				e->fields.server->team, fld(e, fo_totalfrags), los, e->fields.server->angles[1]);
			json_str(o->name);
			out_add("}");
			first = 0;
		}
	}
	if (sv.active) SV_VM_End();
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
	/* pass 3: the engine's own shipped bound (in_pitch_min/in_pitch_max, -90 and 90 in
	 * cl_input.c), not a tighter hook clamp; CL_AdjustAngles applies the same bound. */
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
	strlcpy(r_map, "dieselpower", sizeof(r_map));
	r_warm = 60;
	sscanf(args, "%u %63s %d", &seed, r_map, &r_warm);
	release_all();
	cmd_dyaw = cmd_dpitch = 0;
	dpsnprintf(buf, sizeof(buf), "sv_random_seed %u\nmap %s\n", seed, r_map);
	Cbuf_AddText(buf);
	setstate(rs_cl); srand(seed); setstate(rs_sv);
	clear_trackers();
	r_guard = 0; r_pulse = 0; r_warmed = 0;
	mode = M_RESET;
}

/* returns 1 when another frame must run */
static int reset_frame (void)
{
	client_t *c = NULL;
	int joined = 0;
	if (++r_guard > 12000) {
		release_all(); ufa_frames = 0;
		write_state("no_player"); reply();
		mode = M_IDLE;
		return 0;
	}
	if (r_guard <= 2) return 1;                 /* let the queued map command run */
	if (sv.active && cls.signon == SIGNONS && strcmp(sv.name, r_map) == 0) {
		SV_VM_Begin();
		c = self_client();
		if (c) joined = is_player(c->edict) && c->edict->fields.server->deadflag == 0;
		SV_VM_End();
	}
	if (!joined) {
		/* the shipped join rule: an observer pressing jump becomes a player */
		if (c) { r_pulse++; in_jump.state = (r_pulse % 16) >= 8 ? 1 : 0; }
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

static void cmd_draw (void)
{
	int k, old = ufa_norender;
	ufa_norender = 0;
	for (k = 0; k < 3; k++) CL_UpdateScreen();
	ufa_norender = old;
	out_add("{\"status\":\"ok\",\"drawn\":1}");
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
		case 'D': cmd_draw(); break;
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
	initstate(1, rs_cl, sizeof(rs_cl));
	initstate(1, rs_sv, sizeof(rs_sv));
	ufa_norender = getenv("UFA_RENDER") ? 0 : 1;
	port = atoi(s);
	lsock = socket(AF_INET, SOCK_STREAM, 0);
	setsockopt(lsock, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	memset(&addr, 0, sizeof(addr));
	addr.sin_family = AF_INET;
	addr.sin_port = htons(port);
	addr.sin_addr.s_addr = htonl(INADDR_ANY);
	if (bind(lsock, (struct sockaddr *)&addr, sizeof(addr)) < 0) Sys_Error("ufa: bind %d failed", port);
	listen(lsock, 1);
	fprintf(stderr, "UFA hook listening on %d\n", port);
	ufa_sock = accept(lsock, NULL, NULL);
	close(lsock);
	setsockopt(ufa_sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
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
				return;
			}
			write_state("ok"); reply();
			cmd_dyaw = cmd_dpitch = 0;
			in_impulse = 0;
			mode = M_IDLE;
			break;
		case M_RESET:
			if (reset_frame()) return;
			break;
		default:
			read_command();
			break;
		}
	}
}
