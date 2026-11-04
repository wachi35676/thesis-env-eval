/*
 * ufa_hook.c -- Universal FPS Adapter T1 hook for DarkPlaces (Xonotic 0.8.6 engine source).
 *
 * Compiled only with -DUFA_HOOK, armed only when the environment variable UFA_PORT is set.
 * Disarmed, ufa_armed stays 0 and every guarded branch falls through to the stock code.
 *
 * Armed, the hook owns the clock. Sys_DirtyTime returns ufa_vtime, and Host_Main calls
 * UFA_FrameBegin() at the top of every loop iteration, which adds exactly one server tick
 * (sys_ticrate) and blocks on the TCP socket whenever no frame is owed. Because the virtual
 * clock is the only clock, the QuakeC gettime() builtin and every engine timer are on game
 * time too. Wire protocol, one line per request, one JSON line back:
 *   R <seed> <map> <warm_frames>   reset: sv_random_seed <seed>, "map <map>", join, warm up
 *   S <dyaw> <dpitch> <fwd> <side> <fire> <jump> <crouch> <use> <impulse>
 *                                  one control step = 8 ticks of 1/60 s = 133.3 ms
 *   D                              draw frames (for a screenshot)
 *   C <console text>               run console text and one frame
 *   Q                              quit
 * State comes from the server's edicts, line of sight from the server's own SV_TraceLine, and
 * events are derived after every SV_Physics from authoritative fields, before
 * SV_SendClientMessages clears dmg_take and dmg_save for the real client.
 *
 * Attribution. A hit is a drop in health plus armor of a live opponent whose .pusher names the
 * agent with a pushltime stamped in this frame (see UFA_ServerFrameDone). A kill is that hit
 * plus a rise of the agent's own totalfrags, the game's own credit. stat_HIT_TIME and
 * stat_KILL_TIME are the independent backstop. stat_HITSOUND_DAMAGE_DEALT_TOTAL leaves out
 * lethal hits, because EndFrame stamps those as kills, so it reads below the event sum.
 */
#include "quakedef.h"
#include "progsvm.h"
#include "cl_collision.h"
#include "csprogs.h"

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
#define UFA_FL_DUCKED (1 << 18)        /* common/constants.qh */

int ufa_armed = 0;
int ufa_norender = 0;
double ufa_vtime = 1000.0;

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
static int fo_ok = 0, fo_realowner, fo_pusher, fo_pushltime, fo_totalfrags, fo_afor, fo_wents, fo_m_weapon, fo_m_id, fo_clip_load,
	fo_clip_size, fo_ammo_type, fo_weapons, fo_fuel, fo_hit_total, fo_hit_time, fo_kill_time, fo_switch;
static double fo_key = -1;

/* previous-frame snapshot */
static float p_health, p_armor, p_frags, p_attack, p_ammo[5], p_hit_total, p_hit_time, p_kill_time, p_clip;
static int p_dead, p_items, p_valid = 0, p_wid = 0;
static long last_credit = -100000;
static vec3_t p_weapons;
static float e_hp[UFA_MAXC + 1];
static int e_alive[UFA_MAXC + 1], e_valid[UFA_MAXC + 1];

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
		if (c == '^' && s[1] == 'x' && s[2] && s[3] && s[4]) { s += 4; continue; }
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

/* ------------------------------------------------------------------ helpers (server VM) */
static void fo_resolve (prvm_prog_t *prog)
{
	if (fo_ok && fo_key == prog->starttime) return;
	fo_realowner = PRVM_ED_FindFieldOffset(prog, "realowner");
	fo_pusher = PRVM_ED_FindFieldOffset(prog, "pusher");
	fo_pushltime = PRVM_ED_FindFieldOffset(prog, "pushltime");
	fo_totalfrags = PRVM_ED_FindFieldOffset(prog, "totalfrags");
	fo_afor = PRVM_ED_FindFieldOffset(prog, "attack_finished_for");
	fo_wents = PRVM_ED_FindFieldOffset(prog, "weaponentities");
	fo_m_weapon = PRVM_ED_FindFieldOffset(prog, "m_weapon");
	fo_switch = PRVM_ED_FindFieldOffset(prog, "m_switchweapon");
	fo_m_id = PRVM_ED_FindFieldOffset(prog, "m_id");
	fo_clip_load = PRVM_ED_FindFieldOffset(prog, "clip_load");
	fo_clip_size = PRVM_ED_FindFieldOffset(prog, "clip_size");
	fo_ammo_type = PRVM_ED_FindFieldOffset(prog, "ammo_type");
	fo_weapons = PRVM_ED_FindFieldOffset(prog, "stat_WEAPONS");
	fo_fuel = PRVM_ED_FindFieldOffset(prog, "ammo_fuel");
	fo_hit_total = PRVM_ED_FindFieldOffset(prog, "stat_HITSOUND_DAMAGE_DEALT_TOTAL");
	fo_hit_time = PRVM_ED_FindFieldOffset(prog, "stat_HIT_TIME");
	fo_kill_time = PRVM_ED_FindFieldOffset(prog, "stat_KILL_TIME");
	fo_key = prog->starttime;
	fo_ok = 1;
}

static float fld (prvm_prog_t *prog, prvm_edict_t *e, int ofs)
{
	if (ofs < 0) return 0;
	return PRVM_EDICTFIELDFLOAT(e, ofs);
}

static prvm_edict_t *fld_ent (prvm_prog_t *prog, prvm_edict_t *e, int ofs)
{
	int n;
	if (ofs < 0 || !e) return NULL;
	n = PRVM_EDICTFIELDEDICT(e, ofs);
	if (n <= 0 || n >= prog->num_edicts) return NULL;
	return PRVM_EDICT_NUM(n);
}

static const char *cname (prvm_prog_t *prog, prvm_edict_t *e) { return PRVM_GetString(prog, PRVM_serveredictstring(e, classname)); }

static client_t *self_client (void)
{
	int i;
	if (!sv.active) return NULL;
	for (i = 0; i < svs.maxclients; i++) {
		client_t *c = &svs.clients[i];
		if (c->active && c->netconnection && c->begun && c->edict) return c;
	}
	return NULL;
}

static int is_player (prvm_prog_t *prog, prvm_edict_t *e)
{
	const char *n;
	if (e->priv.required->free) return 0;
	n = cname(prog, e);
	return n && !strcmp(n, "player");
}

/* the agent's weapon in slot 0, as (edict, weapon id); the weapon registry entity carries the id */
static prvm_edict_t *cur_weapon (prvm_prog_t *prog, prvm_edict_t *self, prvm_edict_t **went, int *wid)
{
	prvm_edict_t *we = fld_ent(prog, self, fo_wents), *w = NULL;
	*wid = 0;
	if (we) w = fld_ent(prog, we, fo_m_weapon);
	if (w) *wid = (int)fld(prog, w, fo_m_id);
	if (went) *went = we;
	return w;
}

static float attack_time (prvm_prog_t *prog, prvm_edict_t *self, int wid)
{
	/* ATTACK_FINISHED_FOR: attack_finished_for[(w - WEP_FIRST) * MAX_WEAPONSLOTS + slot] */
	if (fo_afor < 0 || wid < 1) return 0;
	return fld(prog, self, fo_afor + (wid - 1) * 2);
}

/* number of the client behind an inflictor, 0 if none, -1 if the inflictor edict is gone */
static int attacker_num (prvm_prog_t *prog, int edictnum)
{
	prvm_edict_t *e;
	int n, depth;
	for (depth = 0; depth < 4; depth++) {
		if (edictnum <= 0 || edictnum >= prog->num_edicts) return 0;
		if (edictnum <= svs.maxclients) return edictnum;
		e = PRVM_EDICT_NUM(edictnum);
		if (e->priv.required->free) return -1;
		n = 0;
		if (fo_realowner >= 0) n = PRVM_EDICTFIELDEDICT(e, fo_realowner);
		if (!n) n = PRVM_serveredictedict(e, owner);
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

/* runs after SV_Physics and before SV_SendClientMessages */
void UFA_ServerFrameDone (void)
{
	prvm_prog_t *prog = SVVM_prog;
	client_t *c;
	prvm_edict_t *self, *e, *we = NULL;
	int i, selfnum, kills_seen = 0, wid;
	float attack, ammo[5], frags, take, hit_total, hit_time, kill_time, clip = 0, d_total = 0, maxpush;
	double qc_time;
	int hit_now, kill_now;
	char src[32], tgt[32];

	if (!ufa_armed || !sv.active) return;
	c = self_client();
	if (!c) { p_valid = 0; return; }
	fo_resolve(prog);
	self = c->edict;
	selfnum = PRVM_NUM_FOR_EDICT(self);
	if (!is_player(prog, self)) p_valid = 0;
	cur_weapon(prog, self, &we, &wid);
	attack = attack_time(prog, self, wid);
	if (we) clip = fld(prog, we, fo_clip_load);
	ammo[0] = PRVM_serveredictfloat(self, ammo_shells); ammo[1] = PRVM_serveredictfloat(self, ammo_nails);
	ammo[2] = PRVM_serveredictfloat(self, ammo_rockets); ammo[3] = PRVM_serveredictfloat(self, ammo_cells);
	ammo[4] = fld(prog, self, fo_fuel);
	frags = fld(prog, self, fo_totalfrags);
	hit_total = fld(prog, self, fo_hit_total);
	hit_time = fld(prog, self, fo_hit_time);
	kill_time = fld(prog, self, fo_kill_time);
	hit_now = p_valid && (hit_total > p_hit_total || hit_time != p_hit_time);
	kill_now = p_valid && kill_time != p_kill_time;
	if (p_valid) d_total = hit_total - p_hit_total;

	if (p_valid) {
		float health = PRVM_serveredictfloat(self, health), armor = PRVM_serveredictfloat(self, armorvalue);
		int dead_now = PRVM_serveredictfloat(self, deadflag) != 0 || health <= 0;
		int fired = 0, picked = 0, items = (int)PRVM_serveredictfloat(self, items), a = 0;
		prvm_vec_t *weapons = fo_weapons >= 0 ? PRVM_EDICTFIELDVECTOR(self, fo_weapons) : NULL;
		take = PRVM_serveredictfloat(self, dmg_take) + PRVM_serveredictfloat(self, dmg_save);
		if (take > 0 || (dead_now && !p_dead))
			a = attacker_num(prog, PRVM_serveredictedict(self, dmg_inflictor));
		if (a > 0 && a != selfnum) dpsnprintf(src, sizeof(src), "%d", a);
		else if (a == selfnum) strlcpy(src, "\"self\"", sizeof(src));
		else strlcpy(src, "null", sizeof(src));
		if (take > 0 && !p_dead)
			ev_add("damage_taken", src, "\"self\"", take, 1,
				a == selfnum ? "\"self_damage\"" : (a > 0 ? "null" : "\"hazard_or_unattributed\""));
		if (dead_now && !p_dead)
			ev_add("death", src, "\"self\"", 0, 0,
				a == selfnum ? "\"self_damage\"" : (a > 0 ? "null" : "\"hazard_or_unattributed\""));
		if (!dead_now && p_dead) ev_add("respawn", "null", "\"self\"", 0, 0, "null");
		if (wid == p_wid && attack > p_attack && !dead_now && (in_attack.state & 1)) fired = 1;
		for (i = 0; i < 4; i++) if (ammo[i] < p_ammo[i] && !dead_now && (in_attack.state & 1)) fired = 1;
		if (wid == p_wid && clip < p_clip && !dead_now && (in_attack.state & 1)) fired = 1;
		if (fired) {
			char d[32];
			dpsnprintf(d, sizeof(d), "\"weapon_%d\"", wid);
			ev_add("weapon_fired", "\"self\"", "null", 0, 0, d);
		}
		if (!dead_now && !p_dead) {
			if (weapons) for (i = 0; i < 3; i++)
				if (((int)weapons[i] & ~(int)p_weapons[i]) != 0) picked = 1;
			if (items & ~p_items) picked = 1;
			for (i = 0; i < 5; i++) if (ammo[i] > p_ammo[i]) picked = 1;
			/* one-frame jumps only: regeneration moves health and armor well under 1 per frame */
			if (health >= p_health + 5) picked = 1;
			if (armor >= p_armor + 5) picked = 1;
			if (picked) ev_add("pickup", "\"self\"", "null", 0, 0, "null");
		}
	}
	if (fo_weapons >= 0) VectorCopy(PRVM_EDICTFIELDVECTOR(self, fo_weapons), p_weapons);
	p_items = (int)PRVM_serveredictfloat(self, items);

	/* Opponents: hp is health plus armor, the same pool the game's damage draws from. A drop is
	   the agent's when PlayerDamage named the agent in this frame: it sets .pusher to the
	   attacking player, through a projectile too, and .pushltime to time + g_maxpushtime. Hazards
	   only extend pushltime by 0.6 s, so a fresh stamp keeps falls and lava out, where a stale
	   pusher alone would not. dmg_inflictor cannot serve: bot_think clears it on every think. */
	maxpush = Cvar_VariableValue("g_maxpushtime");
	qc_time = sv.time - sv.frametime;     /* SV_Physics has already advanced sv.time */
	for (i = 1; i <= svs.maxclients && i <= UFA_MAXC; i++) {
		client_t *o = &svs.clients[i - 1];
		float hp, loss;
		int alive, mine;
		e = PRVM_EDICT_NUM(i);
		if (e == self || !o->active || !is_player(prog, e)) { e_valid[i] = 0; continue; }
		hp = PRVM_serveredictfloat(e, health) + PRVM_serveredictfloat(e, armorvalue);
		alive = PRVM_serveredictfloat(e, deadflag) == 0 && PRVM_serveredictfloat(e, health) > 0;
		loss = e_valid[i] ? e_hp[i] - hp : 0;
		if (e_valid[i] && loss > 0) {
			mine = fo_pusher >= 0 && fo_pushltime >= 0 && PRVM_EDICTFIELDEDICT(e, fo_pusher) == selfnum
				&& fabs(fld(prog, e, fo_pushltime) - maxpush - qc_time) < sv.frametime * 0.5;
			if (!e_alive[i]) {
				/* a corpse: the stat counts it, but it is no hit on a live opponent */
				if (hit_now || kill_now) last_credit = ufa_frames;
			} else if (mine && !(teamplay.integer && PRVM_serveredictfloat(e, team) == PRVM_serveredictfloat(self, team))) {
				dpsnprintf(tgt, sizeof(tgt), "%d", i);
				ev_add("damage_dealt", "\"self\"", tgt, loss, 1, "null");
				ev_add("hit", "\"self\"", tgt, loss, 1, "null");
				last_credit = ufa_frames;
				if (!alive && frags > p_frags) {
					ev_add("kill", "\"self\"", tgt, 1, 1, "\"victim_died\"");
					kills_seen++;
				}
			}
		}
		e_hp[i] = hp; e_alive[i] = alive; e_valid[i] = 1;
	}
	/* the game counted a hit that no pool drop accounts for (a shield, two attackers in one
	   frame): keep the game's own count, target unknown */
	if ((hit_now || kill_now) && last_credit != ufa_frames) {
		ev_add("damage_dealt", "\"self\"", "null", d_total > 0 ? d_total : 0, 1, "\"victim_not_resolved\"");
		ev_add("hit", "\"self\"", "null", d_total > 0 ? d_total : 0, 1, "\"victim_not_resolved\"");
	}
	/* a frag with no hit in this frame: the game credited an earlier hit or a push (see ADAPTER.md) */
	if (p_valid && frags > p_frags && !kills_seen)
		ev_add("kill", "\"self\"", "null", frags - p_frags, 1, "\"frag_credit_no_hit_this_frame\"");

	p_health = PRVM_serveredictfloat(self, health); p_armor = PRVM_serveredictfloat(self, armorvalue);
	p_frags = frags; p_attack = attack; p_wid = wid; p_clip = clip;
	p_hit_total = hit_total; p_hit_time = hit_time; p_kill_time = kill_time;
	p_dead = PRVM_serveredictfloat(self, deadflag) != 0 || p_health <= 0;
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
	out_add(",\"cls_state\":%d,\"signon\":%d,\"intermission\":%d,\"fov\":%.3f,\"vid_w\":%d,\"vid_h\":%d,\"teamplay\":%d",
		(int)cls.state, cls.signon, cl.intermission, scr_fov.value, vid.width, vid.height,
		(int)Cvar_VariableValue("teamplay"));
	{
		unsigned h = 2166136261u;
		size_t k;
		for (k = 0; k < sizeof(rs_sv); k++) h = (h ^ (unsigned char)rs_sv[k]) * 16777619u;
		out_add(",\"rng\":%u,\"edicts\":%d", h, sv.active ? prog->num_edicts : 0);
	}
	if (sv.active) {
		fo_resolve(prog);
		c = self_client();
		self = c ? c->edict : NULL;
	}
	if (self) {
		prvm_edict_t *s = self, *we = NULL, *w, *sw;
		prvm_edict_t *rt;
		int wid = 0, swid = 0;
		const char *wname = NULL, *aname = NULL;
		prvm_vec_t *org = PRVM_serveredictvector(s, origin), *vel = PRVM_serveredictvector(s, velocity);
		prvm_vec_t *ang = PRVM_serveredictvector(s, v_angle), *vo = PRVM_serveredictvector(s, view_ofs);
		prvm_vec_t *wset = fo_weapons >= 0 ? PRVM_EDICTFIELDVECTOR(s, fo_weapons) : NULL;
		w = cur_weapon(prog, s, &we, &wid);
		if (w) {
			wname = PRVM_GetString(prog, PRVM_serveredictstring(w, netname));
			rt = fld_ent(prog, w, fo_ammo_type);
			if (rt) aname = PRVM_GetString(prog, PRVM_serveredictstring(rt, netname));
		}
		sw = fld_ent(prog, we, fo_switch);
		if (sw) swid = (int)fld(prog, sw, fo_m_id);
		out_add(",\"self\":{\"num\":%d,\"cn\":", PRVM_NUM_FOR_EDICT(s));
		json_str(cname(prog, s));
		out_add(",\"pos\":[%.3f,%.3f,%.3f],\"vel\":[%.3f,%.3f,%.3f],\"v_angle\":[%.4f,%.4f,%.4f],"
			"\"cl_angle\":[%.4f,%.4f],\"view_ofs\":%.3f,\"health\":%.2f,\"health_limit\":%.2f,\"armor\":%.2f,"
			"\"wid\":%d,\"swid\":%d,\"clip_load\":%.0f,\"clip_size\":%.0f,"
			"\"ammo\":[%.0f,%.0f,%.0f,%.0f,%.0f],\"items\":%d,\"weapons\":[%.0f,%.0f,%.0f],"
			"\"deadflag\":%.0f,\"frags\":%.0f,\"crouch\":%d,\"flags\":%d,\"team\":%.0f,\"hit_total\":%.0f,\"wname\":",
			org[0], org[1], org[2], vel[0], vel[1], vel[2], ang[0], ang[1], ang[2],
			cl.viewangles[0], cl.viewangles[1], vo[2],
			PRVM_serveredictfloat(s, health), Cvar_VariableValue("g_balance_health_limit"),
			PRVM_serveredictfloat(s, armorvalue), wid, swid,
			we ? fld(prog, we, fo_clip_load) : 0, we ? fld(prog, we, fo_clip_size) : 0,
			PRVM_serveredictfloat(s, ammo_shells), PRVM_serveredictfloat(s, ammo_nails),
			PRVM_serveredictfloat(s, ammo_rockets), PRVM_serveredictfloat(s, ammo_cells), fld(prog, s, fo_fuel),
			(int)PRVM_serveredictfloat(s, items),
			wset ? wset[0] : 0, wset ? wset[1] : 0, wset ? wset[2] : 0,
			PRVM_serveredictfloat(s, deadflag), fld(prog, s, fo_totalfrags),
			((int)PRVM_serveredictfloat(s, flags) & UFA_FL_DUCKED) != 0,
			(int)PRVM_serveredictfloat(s, flags), PRVM_serveredictfloat(s, team), fld(prog, s, fo_hit_total));
		if (wname) json_str(wname); else out_add("null");
		out_add(",\"aname\":");
		if (aname) json_str(aname); else out_add("null");
		out_add(",\"name\":");
		json_str(c->name);
		out_add("}");
	} else {
		out_add(",\"self\":null");
	}
	out_add(",\"actors\":[");
	if (self) {
		vec3_t eye;
		prvm_vec_t *so = PRVM_serveredictvector(self, origin), *sv_ofs = PRVM_serveredictvector(self, view_ofs);
		VectorAdd(so, sv_ofs, eye);
		for (i = 1; i <= svs.maxclients; i++) {
			client_t *o = &svs.clients[i - 1];
			prvm_edict_t *e = PRVM_EDICT_NUM(i);
			prvm_vec_t *eo, *ev;
			vec3_t tgt;
			trace_t tr;
			int los;
			if (e == self || !o->active || !is_player(prog, e)) continue;
			eo = PRVM_serveredictvector(e, origin); ev = PRVM_serveredictvector(e, view_ofs);
			VectorAdd(eo, ev, tgt);
			tr = SV_TraceLine(eye, tgt, MOVE_NOMONSTERS, self, SUPERCONTENTS_SOLID, 0, 0, collision_extendtracelinelength.value);
			los = tr.fraction >= 1.0 && !tr.allsolid && !tr.startsolid;
			out_add("%s{\"id\":%d,\"bot\":%d,\"pos\":[%.3f,%.3f,%.3f],\"health\":%.2f,\"armor\":%.2f,"
				"\"deadflag\":%.0f,\"team\":%.0f,\"frags\":%.0f,\"los\":%d,\"yaw\":%.3f,\"name\":",
				first ? "" : ",", i, o->netconnection == NULL, eo[0], eo[1], eo[2],
				PRVM_serveredictfloat(e, health), PRVM_serveredictfloat(e, armorvalue),
				PRVM_serveredictfloat(e, deadflag), PRVM_serveredictfloat(e, team),
				fld(prog, e, fo_totalfrags), los, PRVM_serveredictvector(e, angles)[1]);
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
	ufa_ev_len = 0; ufa_ev[0] = 0; ufa_ev_n = 0;
}

static void apply_step_frame (void)
{
	cl.viewangles[YAW] += cmd_dyaw / UFA_FRAMES;
	cl.viewangles[PITCH] -= cmd_dpitch / UFA_FRAMES;   /* Quake pitch is positive DOWN */
	cl.viewangles[YAW] = ANGLEMOD(cl.viewangles[YAW]);
	if (cl.viewangles[PITCH] > 180) cl.viewangles[PITCH] -= 360;
	/* pass 3: the engine's own shipped bound (in_pitch_min/in_pitch_max, -90 and 90 in
	 * cl_input.c, not overridden by the shipped data cfgs), not a tighter hook clamp;
	 * CL_AdjustAngles applies the same bound. */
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
	strlcpy(r_map, "stormkeep", sizeof(r_map));
	r_warm = 60;
	sscanf(args, "%u %63s %d", &seed, r_map, &r_warm);
	release_all();
	cmd_dyaw = cmd_dpitch = 0;
	dpsnprintf(buf, sizeof(buf), "sv_random_seed %u\nmap %s\n", seed, r_map);
	Cbuf_AddText(buf);
	setstate(rs_cl); srand(seed); setstate(rs_sv);
	clear_trackers();
	last_credit = -100000;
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
		prvm_prog_t *prog = SVVM_prog;
		c = self_client();
		if (c) joined = is_player(prog, c->edict) && PRVM_serveredictfloat(c->edict, deadflag) == 0;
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
	for (k = 0; k < 3; k++) { CL_UpdateWorld(); CL_UpdateScreen(); CL_MeshEntities_Reset(); }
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
	addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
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
				ufa_vtime += sys_ticrate.value;
				UFA_RandServer();
				return;
			}
			write_state("ok"); reply();
			cmd_dyaw = cmd_dpitch = 0;
			in_impulse = 0;
			mode = M_IDLE;
			break;
		case M_RESET:
			if (reset_frame()) {
				ufa_vtime += sys_ticrate.value;
				UFA_RandServer();
				return;
			}
			break;
		default:
			read_command();
			break;
		}
	}
}
