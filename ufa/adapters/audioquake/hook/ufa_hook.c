/*
 * ufa_hook.c -- Universal FPS Adapter T1 hook for ZQuake (AudioQuake build).
 *
 * Armed ONLY when the environment variable UFA_PORT is set. When it is not set,
 * UFA_Active() returns false, sys_linux.c runs the stock real-time main loop and
 * ufa_norender stays 0, so the engine behaves exactly as upstream.
 *
 * When armed the engine becomes a lockstep server for one TCP client (the Python
 * adapter). Wire protocol, one line per request, one JSON line per reply:
 *   R <seed> <map> <warm_frames>    reset: srand(seed), "map <map>", run frames
 *                                   until the local player is spawned, then warm.
 *   S <dyaw> <dpitch> <fwd> <side> <fire> <jump> <use> <impulse>
 *                                   one control step = UFA_FRAMES frames of 1/60 s
 *                                   (8 x 16.67 ms = 133.3 ms of game time).
 *   D                               draw one frame (for a screenshot).
 *   C <console text>                execute a console command and run one frame.
 *   Q                               quit.
 * State is read from the integrated server's edicts (authoritative), events are
 * derived per frame from authoritative counters (health, frags, deadflag, ammo,
 * attack_finished, items, dmg_inflictor, enemy).
 */
#include "quakedef.h"
#include "server.h"
#include "input.h"
#include "sv_world.h"

#include <stdio.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>

#define UFA_FRAMES 8
#define UFA_DT (1.0 / 60.0)

qbool ufa_norender = false;
/* client frame-time accumulators (statics in stock cl_input.c / cl_main.c), reset per episode */
double ufa_extramsec = 0;
double ufa_extratime = 0.001;
float ufa_pps_balance = 0;

extern kbutton_t in_forward, in_back, in_moveleft, in_moveright, in_attack, in_jump, in_use;
extern int in_impulse;
extern cvar_t scr_fov;
void SCR_UpdateScreen (void);

static int ufa_sock = -1;
static long ufa_frames = 0;          /* frames since reset */
static char *ufa_out = NULL;
static size_t ufa_out_len = 0, ufa_out_cap = 0;
static char ufa_ev[65536];
static size_t ufa_ev_len = 0;
static int ufa_ev_n = 0;
static int fofs_attack_finished = 0;

/* previous-frame snapshot for event derivation */
static float p_health, p_frags, p_dead, p_attack, p_items, p_ammo[4];
static int p_valid = 0;
static int ufa_frags_no_victim = 0;
static float e_health[MAX_EDICTS];
static int e_valid[MAX_EDICTS];
static char p_map[64];

qbool UFA_Active (void)
{
	const char *s = getenv("UFA_PORT");
	return s && *s;
}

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
		ufa_out = realloc(ufa_out, ufa_out_cap);
	}
}

static void json_str (const char *s)
{
	out_add("\"");
	for (; s && *s; s++) {
		unsigned char c = (unsigned char)*s & 0x7f;  /* Quake high-bit text -> ASCII */
		if (c == '"' || c == '\\') out_add("\\%c", c);
		else if (c < 32) out_add(" ");
		else out_add("%c", c);
	}
	out_add("\"");
}

static void sock_send_all (const char *buf, size_t len)
{
	while (len > 0) {
		ssize_t n = send(ufa_sock, buf, len, 0);
		if (n <= 0) { if (errno == EINTR) continue; Sys_Error("ufa: send failed"); }
		buf += n; len -= n;
	}
}

static void reply (void)
{
	out_add("\n");
	sock_send_all(ufa_out, ufa_out_len);
	out_reset();
}

/* ------------------------------------------------------------------ helpers */
static client_t *ufa_self_client (void)
{
	int i;
	if (!com_serveractive || sv.state != ss_active) return NULL;
	for (i = 0; i < MAX_CLIENTS; i++) {
		client_t *c = &svs.clients[i];
		if (c->state == cs_spawned && !c->bot && !c->spectator && c->edict)
			return c;
	}
	return NULL;
}

static int ufa_player_owned (edict_t *self, int prog)
{
	/* true when the edict addressed by prog is the player or something the player owns */
	edict_t *e;
	if (!self || prog <= 0) return 0;
	if (prog == EDICT_TO_PROG(self)) return 1;
	e = PROG_TO_EDICT(prog);
	return e->v.owner && e->v.owner == EDICT_TO_PROG(self);
}

static int ufa_attacker_num (int prog)
{
	edict_t *e;
	if (prog <= 0) return -1;
	e = PROG_TO_EDICT(prog);
	if (e->v.owner) return NUM_FOR_EDICT(PROG_TO_EDICT(e->v.owner));
	return NUM_FOR_EDICT(e);
}

/* a spawn telefrag: the box QuakeC puts on every respawn (triggers.qc spawn_tdeath), not a shot */
static int ufa_is_telefrag (int prog)
{
	return prog > 0 && !strncmp(PR_GetString(PROG_TO_EDICT(prog)->v.classname), "teledeath", 9);
}

/* Who hurt the player, from the engine's own dmg_inflictor (set by T_Damage on every hit).
 * src gets a JSON source, the return value a JSON detail: "self_damage" for the player's own
 * shots, "telefrag" for an opponent's spawn box, "opponent" for a client or monster, "hazard" for
 * everything else (world, lava, slime, falls, trigger_hurt, crushers, explosive boxes). */
static const char *ufa_cause (edict_t *self, char *src, size_t n)
{
	int a = ufa_attacker_num(self->v.dmg_inflictor);
	if (a == NUM_FOR_EDICT(self)) {
		snprintf(src, n, "\"self\"");
		return "\"self_damage\"";
	}
	if ((a >= 1 && a <= MAX_CLIENTS) || (a > MAX_CLIENTS && ((int)EDICT_NUM(a)->v.flags & FL_MONSTER))) {
		snprintf(src, n, "%d", a);
		return ufa_is_telefrag(self->v.dmg_inflictor) ? "\"telefrag\"" : "\"opponent\"";
	}
	snprintf(src, n, "null");
	return "\"hazard\"";
}

/* teammates exist only in teamplay; QuakeC compares the "team" info key (combat.qc T_Damage) */
static int ufa_same_team (client_t *a, client_t *b)
{
	char *ta, *tb;
	if (!Cvar_VariableValue("teamplay")) return 0;
	ta = Info_ValueForKey(a->userinfo, "team");
	tb = Info_ValueForKey(b->userinfo, "team");
	return ta[0] && !strcmp(ta, tb);
}

static void ev_add (const char *type, const char *src, const char *tgt, double amount, int has_amount, const char *detail)
{
	char amt[64];
	int n;
	if (has_amount) snprintf(amt, sizeof(amt), "%.3f", amount); else strcpy(amt, "null");
	n = snprintf(ufa_ev + ufa_ev_len, sizeof(ufa_ev) - ufa_ev_len,
		"%s{\"type\":\"%s\",\"tick\":%ld,\"source\":%s,\"target\":%s,\"amount\":%s,\"detail\":%s}",
		ufa_ev_n ? "," : "", type, ufa_frames, src, tgt, amt, detail);
	if (n > 0 && ufa_ev_len + n < sizeof(ufa_ev) - 1) { ufa_ev_len += n; ufa_ev_n++; }
}

static int is_actor (edict_t *e, edict_t *self)
{
	int num;
	if (!e->inuse || e == self) return 0;
	num = NUM_FOR_EDICT(e);
	if (num >= 1 && num <= MAX_CLIENTS) {
		client_t *c = &svs.clients[num - 1];
		return c->state == cs_spawned && !c->spectator;
	}
	return ((int)e->v.flags & FL_MONSTER) != 0;
}

/* compare the current frame against the previous one and record events */
static void ufa_derive_events (void)
{
	client_t *cl_ = ufa_self_client();
	edict_t *self, *e;
	int i, kills = 0, frag_victim = 0;
	char who[32], src[32];
	float attack, ammo[4];

	if (strcmp(p_map, sv.mapname)) {
		if (p_map[0]) ev_add("level_change", "null", "null", 0, 0, "null");
		strlcpy(p_map, sv.mapname, sizeof(p_map));
		p_valid = 0;
		memset(e_valid, 0, sizeof(e_valid));
	}
	if (!cl_) { p_valid = 0; return; }
	self = cl_->edict;
	snprintf(who, sizeof(who), "\"self\"");
	attack = fofs_attack_finished ? EdictFieldFloat(self, fofs_attack_finished) : 0;
	ammo[0] = self->v.ammo_shells; ammo[1] = self->v.ammo_nails;
	ammo[2] = self->v.ammo_rockets; ammo[3] = self->v.ammo_cells;

	if (p_valid) {
		int dead_now = self->v.deadflag != 0 || self->v.health <= 0;
		int was_dead = p_dead != 0;
		int fired = 0;
		/* megahealth rots by 1 a second without T_Damage: that is not damage (items.qc) */
		if (self->v.health < p_health && !was_dead &&
			!(((int)self->v.items & IT_SUPERHEALTH) && p_health > 100 && p_health - self->v.health <= 1)) {
			const char *cause = ufa_cause(self, src, sizeof(src));
			ev_add("damage_taken", src, who, p_health - self->v.health, 1, cause);
		}
		if (dead_now && !was_dead) {
			const char *cause = ufa_cause(self, src, sizeof(src));
			ev_add("death", src, who, 0, 0, cause);
		}
		if (!dead_now && was_dead) ev_add("respawn", "null", who, 0, 0, "null");
		/* the weapon-change code also touches attack_finished, so require the trigger held */
		if (fofs_attack_finished && attack > p_attack && !dead_now && (in_attack.state & 1)) fired = 1;
		for (i = 0; i < 4; i++) if (ammo[i] < p_ammo[i] && !dead_now) fired = 1;
		if (fired) {
			char d[32];
			snprintf(d, sizeof(d), "\"weapon_%d\"", (int)self->v.weapon);
			ev_add("weapon_fired", who, "null", 0, 0, d);
		}
		if (!dead_now && !was_dead) {
			/* IT_SHELLS..IT_CELLS (bits 8-11) only name the current ammo type: they flip on a
			 * weapon change and are not a pickup */
			int picked = ((int)self->v.items & ~(int)p_items & ~0xF00) != 0;
			for (i = 0; i < 4; i++) if (ammo[i] > p_ammo[i]) picked = 1;
			if (self->v.health > p_health) picked = 1;
			if (picked) ev_add("pickup", who, "null", 0, 0, "null");
		}
	}

	/* other combatants: damage dealt / hits / kills by the player */
	for (i = 1; i < sv.num_edicts && i < MAX_EDICTS; i++) {
		e = EDICT_NUM(i);
		if (!is_actor(e, self)) { e_valid[i] = 0; continue; }
		/* e_health > 0: a shot at a corpse waiting to respawn is not a hit on an opponent */
		if (e_valid[i] && e->v.health < e_health[i] && e_health[i] > 0) {
			int by_me;
			if (i <= MAX_CLIENTS) by_me = ufa_player_owned(self, e->v.dmg_inflictor);
			else by_me = e->v.enemy == EDICT_TO_PROG(self);
			if (by_me) {
				char tgt[32];
				int ff = i <= MAX_CLIENTS && ufa_same_team(cl_, &svs.clients[i - 1]);
				int tele = i <= MAX_CLIENTS && ufa_is_telefrag(e->v.dmg_inflictor);
				const char *d = ff ? "\"friendly_fire\"" : tele ? "\"telefrag\"" : "null";
				snprintf(tgt, sizeof(tgt), "%d", i);
				ev_add("damage_dealt", who, tgt, e_health[i] - e->v.health, 1, d);
				if (!tele)                /* hit means a shot landed; a telefrag is no shot */
					ev_add("hit", who, tgt, e_health[i] - e->v.health, 1, d);
				if (e->v.health <= 0 && !ff) {
					ev_add("kill", who, tgt, 1, 1, tele ? "\"telefrag\"" : "\"victim_died\"");
					kills++;
				}
			}
		}
		/* a living client that fell this frame, or that the player's telefrag killed and that
		 * came back inside the same frame (health rises, the inflictor is the player's) */
		if (e_valid[i] && e_health[i] > 0 && i <= MAX_CLIENTS &&
			(e->v.health <= 0 || (e->v.health != e_health[i] && ufa_player_owned(self, e->v.dmg_inflictor))))
			frag_victim = i;
		e_health[i] = e->v.health;
		e_valid[i] = 1;
	}

	/* Frags rose. QuakeC also awards a frag each time a teledeath box re-kills a corpse, up to
	 * one per frame (triggers.qc tdeath_touch), so a rise with no living victim is not a kill:
	 * it is counted in frags_no_victim and extra.frags keeps the game's own score. */
	if (p_valid && self->v.frags > p_frags) {
		int gain = (int)(self->v.frags - p_frags);
		if (!kills && frag_victim) {
			char tgt[32];
			snprintf(tgt, sizeof(tgt), "%d", frag_victim);
			ev_add("kill", who, tgt, 1, 1,
				ufa_is_telefrag(EDICT_NUM(frag_victim)->v.dmg_inflictor) ? "\"telefrag\"" : "\"frags\"");
			kills = 1;
		}
		if (gain > kills) ufa_frags_no_victim += gain - kills;
	}

	p_health = self->v.health; p_frags = self->v.frags;
	p_dead = (self->v.deadflag != 0 || self->v.health <= 0);
	p_attack = attack; p_items = self->v.items;
	memcpy(p_ammo, ammo, sizeof(ammo));
	p_valid = 1;
}

static void ufa_frame (void)
{
	Host_Frame(UFA_DT);
	ufa_frames++;
	ufa_derive_events();
}

/* ------------------------------------------------------------------ state */
static void ufa_state (const char *status)
{
	client_t *c = ufa_self_client();
	edict_t *self = c ? c->edict : NULL;
	int i, first = 1;

	out_add("{\"status\":\"%s\",\"frame\":%ld,\"sv_time\":%.6f,\"map\":", status, ufa_frames,
		com_serveractive ? sv.time : 0.0);
	json_str(com_serveractive ? sv.mapname : "");
	out_add(",\"cls_state\":%d,\"intermission\":%d,\"fov_x\":%.3f,\"vid_w\":%d,\"vid_h\":%d",
		(int)cls.state, com_serveractive ? (int)sv.intermission_running : 0, scr_fov.value,
		(int)vid.width, (int)vid.height);
	if (self) {
		out_add(",\"self\":{\"num\":%d,\"pos\":[%.3f,%.3f,%.3f],\"vel\":[%.3f,%.3f,%.3f],"
			"\"v_angle\":[%.4f,%.4f,%.4f],\"cl_angle\":[%.4f,%.4f],\"view_ofs\":%.3f,"
			"\"health\":%.2f,\"max_health\":%.2f,\"armor\":%.2f,\"weapon\":%d,\"currentammo\":%.0f,"
			"\"ammo\":[%.0f,%.0f,%.0f,%.0f],\"items\":%d,\"deadflag\":%.0f,\"frags\":%.0f,\"flags\":%d,\"name\":",
			NUM_FOR_EDICT(self), self->v.origin[0], self->v.origin[1], self->v.origin[2],
			self->v.velocity[0], self->v.velocity[1], self->v.velocity[2],
			self->v.v_angle[0], self->v.v_angle[1], self->v.v_angle[2],
			cl.viewangles[0], cl.viewangles[1], self->v.view_ofs[2],
			self->v.health, self->v.max_health, self->v.armorvalue, (int)self->v.weapon,
			self->v.currentammo, self->v.ammo_shells, self->v.ammo_nails, self->v.ammo_rockets,
			self->v.ammo_cells, (int)self->v.items, self->v.deadflag, self->v.frags, (int)self->v.flags);
		json_str(c->name);
		out_add("}");
	} else {
		out_add(",\"self\":null");
	}
	out_add(",\"actors\":[");
	if (self && com_serveractive) {
		vec3_t eye;
		VectorCopy(self->v.origin, eye);
		eye[2] += self->v.view_ofs[2];
		for (i = 1; i < sv.num_edicts && i < MAX_EDICTS; i++) {
			edict_t *e = EDICT_NUM(i);
			vec3_t tgt;
			trace_t tr;
			int los, isclient;
			if (!is_actor(e, self)) continue;
			isclient = i <= MAX_CLIENTS;
			VectorCopy(e->v.origin, tgt);
			tgt[2] += isclient ? e->v.view_ofs[2] : (e->v.mins[2] + e->v.maxs[2]) * 0.5;
			tr = SV_Trace(eye, vec3_origin, vec3_origin, tgt, MOVE_NOMONSTERS, self);
			los = tr.fraction >= 1.0 && !tr.allsolid && !tr.startsolid;
			out_add("%s{\"id\":%d,\"client\":%d,\"bot\":%d,\"pos\":[%.3f,%.3f,%.3f],\"health\":%.2f,"
				"\"deadflag\":%.0f,\"team\":%.0f,\"frags\":%.0f,\"los\":%d,\"yaw\":%.3f,\"name\":",
				first ? "" : ",", i, isclient, isclient ? (int)svs.clients[i - 1].bot : 0,
				e->v.origin[0], e->v.origin[1], e->v.origin[2], e->v.health, e->v.deadflag,
				e->v.team, e->v.frags, los, e->v.angles[1]);
			json_str(isclient ? svs.clients[i - 1].name : PR_GetString(e->v.classname));
			out_add("}");
			first = 0;
		}
	}
	out_add("],\"frags_no_victim\":%d,\"events\":[%s]}", ufa_frags_no_victim, ufa_ev);
	ufa_ev_len = 0; ufa_ev[0] = 0; ufa_ev_n = 0;
}

/* ------------------------------------------------------------------ commands */
static void release_all (void)
{
	in_forward.state = in_back.state = in_moveleft.state = in_moveright.state = 0;
	in_attack.state = in_jump.state = in_use.state = 0;
	in_impulse = 0;
}

/* QuakeWorld carries a client's inventory across "map" through SetChangeParms. An episode must
 * not inherit the last one's weapons, so replace the saved parms with SetNewParms for the
 * human slot. Runs after the map spawned and before the client re-enters (PutClientInServer). */
static void ufa_fresh_parms (void)
{
	int i, j;
	if (!com_serveractive) return;
	for (i = 0; i < MAX_CLIENTS; i++) {
		client_t *c = &svs.clients[i];
		if (c->state != cs_connected || c->bot || c->spectator) continue;
		PR_ExecuteProgram (pr_global_struct->SetNewParms);
		for (j = 0; j < NUM_SPAWN_PARMS; j++)
			c->spawn_parms[j] = (&pr_global_struct->parm1)[j];
	}
}

static void cmd_reset (const char *args)
{
	unsigned seed = 1;
	char map[64] = "agdm01";
	int warm = 60, guard;
	char buf[128];
	sscanf(args, "%u %63s %d", &seed, map, &warm);
	release_all();
	ufa_extramsec = 0; ufa_extratime = 0.001; ufa_pps_balance = 0;
	srand(seed);
	snprintf(buf, sizeof(buf), "map %s\n", map);
	Cbuf_AddText(buf);
	Cbuf_Execute();          /* spawn the map now, so the parms can be replaced before re-entry */
	ufa_fresh_parms();
	p_map[0] = 0; p_valid = 0;
	ufa_frags_no_victim = 0;
	memset(e_valid, 0, sizeof(e_valid));
	/* the old map's player may still look spawned for a frame: run past the change first */
	for (guard = 0; guard < 6; guard++) Host_Frame(UFA_DT);
	for (guard = 0; guard < 6000; guard++) {
		Host_Frame(UFA_DT);
		if (cls.state == ca_active && ufa_self_client() && !strcmp(sv.mapname, map)) break;
	}
	ufa_frames = 0;
	strlcpy(p_map, sv.mapname, sizeof(p_map));
	ufa_derive_events();
	for (guard = 0; guard < warm; guard++) ufa_frame();
	ufa_frames = 0;
	ufa_ev_len = 0; ufa_ev[0] = 0; ufa_ev_n = 0;
	ufa_state(ufa_self_client() ? "ok" : "no_player");
	reply();
}

static void cmd_step (const char *args)
{
	float dyaw = 0, dpitch = 0;
	int fwd = 0, side = 0, fire = 0, jump = 0, use = 0, imp = 0, k;
	sscanf(args, "%f %f %d %d %d %d %d %d", &dyaw, &dpitch, &fwd, &side, &fire, &jump, &use, &imp);
	in_forward.state = fwd > 0; in_back.state = fwd < 0;
	in_moveright.state = side > 0; in_moveleft.state = side < 0;
	in_attack.state = fire ? 1 : 0;
	in_jump.state = jump ? 1 : 0;
	in_use.state = use ? 1 : 0;
	if (imp) in_impulse = imp;
	for (k = 0; k < UFA_FRAMES; k++) {
		cl.viewangles[YAW] += dyaw / UFA_FRAMES;
		cl.viewangles[PITCH] -= dpitch / UFA_FRAMES;   /* Quake pitch is positive DOWN */
		if (cl.viewangles[YAW] >= 360) cl.viewangles[YAW] -= 360;
		if (cl.viewangles[YAW] < 0) cl.viewangles[YAW] += 360;
		if (cl.viewangles[PITCH] > cl.maxpitch) cl.viewangles[PITCH] = cl.maxpitch;
		if (cl.viewangles[PITCH] < cl.minpitch) cl.viewangles[PITCH] = cl.minpitch;
		ufa_frame();
	}
	ufa_state("ok");
	reply();
}

static void cmd_draw (void)
{
	int k;
	ufa_norender = false;
	for (k = 0; k < 2; k++) SCR_UpdateScreen();
	ufa_norender = true;
	out_add("{\"status\":\"ok\",\"drawn\":1}");
	reply();
}

static void cmd_console (const char *args)
{
	Cbuf_AddText((char *)args);
	Cbuf_AddText("\n");
	ufa_frame();
	ufa_state("ok");
	reply();
}

void UFA_Main (void)
{
	int lsock, port, one = 1;
	struct sockaddr_in addr;
	char line[4096];
	size_t len = 0;

	port = atoi(getenv("UFA_PORT"));
	ufa_norender = getenv("UFA_RENDER") ? false : true;
	fofs_attack_finished = 0;

	lsock = socket(AF_INET, SOCK_STREAM, 0);
	setsockopt(lsock, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	memset(&addr, 0, sizeof(addr));
	addr.sin_family = AF_INET;
	addr.sin_port = htons(port);
	addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
	if (bind(lsock, (struct sockaddr *)&addr, sizeof(addr)) < 0) Sys_Error("ufa: bind %d failed", port);
	listen(lsock, 1);
	Com_Printf("UFA hook listening on %d\n", port);
	fprintf(stderr, "UFA hook listening on %d\n", port);
	ufa_sock = accept(lsock, NULL, NULL);
	close(lsock);
	setsockopt(ufa_sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));

	for (;;) {
		char *nl;
		ssize_t n;
		while (!(nl = memchr(line, '\n', len))) {
			if (len >= sizeof(line) - 1) len = 0;
			n = recv(ufa_sock, line + len, sizeof(line) - 1 - len, 0);
			if (n <= 0) { Sys_Quit(); return; }
			len += n;
		}
		*nl = 0;
		if (nl > line && nl[-1] == '\r') nl[-1] = 0;
		/* resolve QC field offsets once progs are loaded */
		if (!fofs_attack_finished && com_serveractive) fofs_attack_finished = ED_FindFieldOffset("attack_finished");
		switch (line[0]) {
		case 'R': cmd_reset(line + 1); break;
		case 'S': cmd_step(line + 1); break;
		case 'D': cmd_draw(); break;
		case 'C': cmd_console(line + 2); break;
		case 'Q': out_add("{\"status\":\"bye\"}"); reply(); Sys_Quit(); return;
		default: out_add("{\"status\":\"error\",\"error\":\"bad command\"}"); reply(); break;
		}
		len -= (nl + 1 - line);
		memmove(line, nl + 1, len);
	}
}
