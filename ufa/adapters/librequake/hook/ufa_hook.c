/*
 * ufa_hook.c -- Universal FPS Adapter T1 hook for LibreQuake on Ironwail.
 *
 * Compiled only into the working copy (hook/apply.py). Armed ONLY when the
 * environment variable UFA_PORT is set: when it is not set UFA_Active() is false,
 * main_sdl.c runs the stock real-time loop, ufa_norender stays 0, the stock srand
 * in cl_tent.c runs and the T_Damage tap never matches, so the engine behaves as
 * upstream.
 *
 * Armed, the engine is a lockstep server for one TCP client (the Python adapter).
 * One request line, one JSON reply line:
 *   R <seed> <map> <warm_frames>   reset: srand(seed), "map <map>", run frames until
 *                                  the player is spawned, then warm.
 *   S <dyaw> <dpitch> <fwd> <side> <fire> <jump> <impulse>
 *                                  one control step = 8 frames of 1/60 s = 133.3 ms.
 *   D                              draw one frame (for a screenshot).
 *   C <console text>               execute a console command, no frame.
 *   Q                              quit (no config write).
 * State is read from the integrated server's edicts. Events are derived per frame
 * from authoritative counters. Attribution comes from a tap on the QuakeC call
 * T_Damage (pr_exec.c), which sees the game's own targ, attacker and damage.
 */
#include "quakedef.h"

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
#define UFA_MAX_ACT 8192

qboolean ufa_norender = false;
dfunction_t *ufa_tdamage_fn = NULL;     /* read by the tap in pr_exec.c */

extern kbutton_t in_forward, in_back, in_moveleft, in_moveright, in_attack, in_jump;
extern int in_impulse;
extern cvar_t scr_fov, cl_maxpitch, cl_minpitch;
void SCR_UpdateScreen (void);
int ED_FindFieldOffset (const char *name);

static int ufa_sock = -1;
static long ufa_frames = 0;
static char *ufa_out = NULL;
static size_t ufa_out_len = 0, ufa_out_cap = 0;
static char ufa_ev[131072];
static size_t ufa_ev_len = 0;
static int ufa_ev_n = 0;
static int fofs_attack_finished = -1;
static const void *ufa_fn_table = NULL;

/* previous-frame snapshot */
static float p_health, p_attack, p_ammo[4], p_armor;
static int p_items, p_valid = 0, p_dead = 0, p_secrets = 0, p_intermission = 0;
static char p_map[64];
static float e_health[UFA_MAX_ACT];
static char e_valid[UFA_MAX_ACT];
static int e_attacker[UFA_MAX_ACT];     /* edict number of the last T_Damage attacker this frame, -1 none */
static float e_tap[UFA_MAX_ACT];        /* damage the player's T_Damage calls asked for this frame */

qboolean UFA_Active (void)
{
	const char *s = getenv("UFA_PORT");
	return s && *s;
}

/* called from pr_exec.c at the QuakeC call of T_Damage, parms in place */
void UFA_OnTDamage (void)
{
	int targ = G_EDICTNUM(OFS_PARM0);
	int att = G_EDICTNUM(OFS_PARM2);
	if (targ >= 0 && targ < UFA_MAX_ACT) {
		e_attacker[targ] = att;
		/* zombies reset their health inside th_pain, so a health drop alone misses those hits */
		if (att == 1 && G_EDICT(OFS_PARM0)->v.takedamage)
			e_tap[targ] += G_FLOAT(OFS_PARM3);
	}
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
		ufa_out_cap = ufa_out_cap ? ufa_out_cap * 2 : 262144;
		while (ufa_out_cap < ufa_out_len + (size_t)n + 1) ufa_out_cap *= 2;
		ufa_out = (char *) realloc(ufa_out, ufa_out_cap);
	}
}

static void json_str (const char *s)
{
	out_add("\"");
	for (; s && *s; s++) {
		unsigned char c = (unsigned char)*s & 0x7f;
		if (c == '"' || c == '\\') out_add("\\%c", c);
		else if (c < 32) out_add(" ");
		else out_add("%c", c);
	}
	out_add("\"");
}

static void reply (void)
{
	const char *buf;
	size_t len;
	out_add("\n");
	buf = ufa_out; len = ufa_out_len;
	while (len > 0) {
		ssize_t n = send(ufa_sock, buf, len, 0);
		if (n <= 0) { if (errno == EINTR) continue; _exit(1); }
		buf += n; len -= n;
	}
	out_reset();
}

/* ------------------------------------------------------------------ helpers */
static client_t *ufa_self_client (void)
{
	if (!sv.active || !svs.maxclients) return NULL;
	if (svs.clients[0].active && svs.clients[0].spawned && svs.clients[0].edict)
		return &svs.clients[0];
	return NULL;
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

static int is_actor (edict_t *e, int num)
{
	if (e->free) return 0;
	if (num >= 1 && num <= svs.maxclients) return svs.clients[num - 1].active && svs.clients[num - 1].spawned;
	return ((int)e->v.flags & FL_MONSTER) != 0;
}

/* who hurt the player this frame: an enemy actor, the player, a hazard, or no T_Damage call at all
   (the megahealth rot lowers health directly). Only a monster gets an edict number as source. */
static void src_name (int num, char *out, size_t sz, char *detail, size_t dsz)
{
	if (num < 0) { snprintf(out, sz, "null"); snprintf(detail, dsz, "\"no_damage_call\""); }
	else if (num == 1) { snprintf(out, sz, "\"self\""); snprintf(detail, dsz, "\"self_damage\""); }
	else if (num == 0) { snprintf(out, sz, "\"world\""); snprintf(detail, dsz, "\"hazard:world\""); }
	else if (is_actor(EDICT_NUM(num), num)) { snprintf(out, sz, "%d", num); snprintf(detail, dsz, "\"enemy\""); }
	else {
		snprintf(out, sz, "\"world\"");
		snprintf(detail, dsz, "\"hazard:%.48s\"", PR_GetString(EDICT_NUM(num)->v.classname));
	}
}

/* QC fields and the T_Damage function move with every progs load */
static void ufa_resolve (void)
{
	int i;
	if (ufa_fn_table == (const void *)qcvm->functions) return;
	ufa_fn_table = qcvm->functions;
	ufa_tdamage_fn = NULL;
	for (i = 0; i < qcvm->progs->numfunctions; i++)
		if (!strcmp(PR_GetString(qcvm->functions[i].s_name), "T_Damage")) {
			ufa_tdamage_fn = &qcvm->functions[i];
			break;
		}
	fofs_attack_finished = ED_FindFieldOffset("attack_finished");
}

static void ufa_invalidate (void)
{
	p_valid = 0;
	memset(e_valid, 0, sizeof(e_valid));
	memset(e_attacker, 0xff, sizeof(e_attacker));
	memset(e_tap, 0, sizeof(e_tap));
}

static void ufa_derive_events (void)
{
	client_t *c;
	edict_t *self, *e;
	int i, n, secrets;
	char src[32], how[64];
	float attack, ammo[4];
	const char *who = "\"self\"";
	static char tgt[32];

	if (!sv.active) { ufa_invalidate(); return; }
	if (strcmp(p_map, sv.name)) {
		if (p_map[0]) {
			char d[96];
			snprintf(d, sizeof(d), "\"%s\"", sv.name);
			ev_add("level_change", "null", "null", 0, 0, d);
		}
		q_strlcpy(p_map, sv.name, sizeof(p_map));
		ufa_invalidate();
	}
	c = ufa_self_client();
	if (!c) { ufa_invalidate(); return; }

	PR_SwitchQCVM(&sv.qcvm);
	ufa_resolve();
	self = c->edict;
	attack = fofs_attack_finished >= 0 ? ((float *)&self->v)[fofs_attack_finished] : 0;
	ammo[0] = self->v.ammo_shells; ammo[1] = self->v.ammo_nails;
	ammo[2] = self->v.ammo_rockets; ammo[3] = self->v.ammo_cells;
	secrets = (int)pr_global_struct->found_secrets;

	{
		int dead_now = self->v.deadflag != 0 || self->v.health <= 0;
		if (!dead_now && p_dead) ev_add("respawn", "null", who, 0, 0, "null");
		if (p_valid) {
			int fired = 0;
			if (self->v.health < p_health && !p_dead) {
				src_name(e_attacker[1], src, sizeof(src), how, sizeof(how));
				ev_add("damage_taken", src, who, p_health - self->v.health, 1, how);
			}
			if (dead_now && !p_dead) {
				src_name(e_attacker[1], src, sizeof(src), how, sizeof(how));
				ev_add("death", src, who, 0, 0, how);
			}
			for (i = 0; i < 4; i++) if (ammo[i] < p_ammo[i] && !dead_now) fired = 1;
			/* the axe spends no ammo: attack_finished rising with the trigger held is the swing */
			if (((int)self->v.weapon & IT_AXE) && attack > p_attack && !dead_now && (in_attack.state & 1)) fired = 1;
			if (fired) {
				char d[32];
				snprintf(d, sizeof(d), "\"weapon_%d\"", (int)self->v.weapon);
				ev_add("weapon_fired", who, "null", 0, 0, d);
			}
			if (!dead_now && !p_dead) {
				/* IT_SHELLS..IT_CELLS only name the current ammo type: not a pickup */
				int gained = (int)self->v.items & ~p_items & ~0xF00;
				int picked = gained != 0;
				for (i = 0; i < 4; i++) if (ammo[i] > p_ammo[i]) picked = 1;
				if (self->v.health > p_health || self->v.armorvalue > p_armor) picked = 1;
				if (picked) {
					char d[32];
					snprintf(d, sizeof(d), "\"items_%d\"", gained);
					ev_add("pickup", who, "null", 0, 0, d);
				}
			}
			if (secrets > p_secrets) ev_add("objective", who, "null", secrets - p_secrets, 1, "\"secret_found\"");
		}
		if (cl.intermission && !p_intermission)
			ev_add("round_end", "null", "null", 0, 0, "\"intermission\"");
		p_intermission = cl.intermission != 0;
		p_dead = dead_now;
	}

	n = qcvm->num_edicts < UFA_MAX_ACT ? qcvm->num_edicts : UFA_MAX_ACT;
	for (i = 2; i < n; i++) {
		e = EDICT_NUM(i);
		if (!is_actor(e, i)) { e_valid[i] = 0; continue; }
		if (e_valid[i] && e_tap[i] > 0) {
			/* the health drop, or the tap's figure when a zombie's pain reset hid it; in a frame
			   when something else struck last, never more than the player's own share */
			float d = e_health[i] - e->v.health;
			if (d <= 0) d = e_tap[i];
			else if (e_attacker[i] != 1 && d > e_tap[i]) d = e_tap[i];
			snprintf(tgt, sizeof(tgt), "%d", i);
			ev_add("hit", who, tgt, d, 1, "null");
			ev_add("damage_dealt", who, tgt, d, 1, "null");
			if (e->v.health <= 0 && e_health[i] > 0 && e_attacker[i] == 1) {
				char dt[96];
				snprintf(dt, sizeof(dt), "\"%s\"", PR_GetString(e->v.classname));
				ev_add("kill", who, tgt, 1, 1, dt);
			}
		}
		e_health[i] = e->v.health;
		e_valid[i] = 1;
	}

	p_health = self->v.health; p_armor = self->v.armorvalue;
	p_attack = attack; p_items = (int)self->v.items; p_secrets = secrets;
	memcpy(p_ammo, ammo, sizeof(ammo));
	p_valid = 1;
	/* the tap holds for one frame: a stale attacker must not name a later health drop */
	memset(e_attacker, 0xff, sizeof(e_attacker));
	memset(e_tap, 0, sizeof(e_tap));
	PR_SwitchQCVM(NULL);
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
	int i, first = 1, n;

	out_add("{\"status\":\"%s\",\"frame\":%ld,\"sv_time\":%.6f,\"map\":", status, ufa_frames,
		sv.active ? (double)sv.qcvm.time : 0.0);
	json_str(sv.active ? sv.name : "");
	out_add(",\"signon\":%d,\"intermission\":%d,\"fov_x\":%.3f,\"vid_w\":%d,\"vid_h\":%d,\"key_dest\":%d",
		cls.signon, (int)cl.intermission, scr_fov.value, (int)vid.width, (int)vid.height, (int)key_dest);
	if (self) {
		PR_SwitchQCVM(&sv.qcvm);
		out_add(",\"counts\":[%.0f,%.0f,%.0f,%.0f],\"self\":{\"num\":%d,\"pos\":[%.3f,%.3f,%.3f],\"vel\":[%.3f,%.3f,%.3f],"
			"\"v_angle\":[%.4f,%.4f,%.4f],\"view_ofs\":%.3f,"
			"\"health\":%.2f,\"max_health\":%.2f,\"armor\":%.2f,\"weapon\":%d,\"currentammo\":%.0f,"
			"\"ammo\":[%.0f,%.0f,%.0f,%.0f],\"items\":%d,\"deadflag\":%.0f,\"frags\":%.0f,\"flags\":%d}",
			pr_global_struct->killed_monsters, pr_global_struct->total_monsters,
			pr_global_struct->found_secrets, pr_global_struct->total_secrets,
			NUM_FOR_EDICT(self), self->v.origin[0], self->v.origin[1], self->v.origin[2],
			self->v.velocity[0], self->v.velocity[1], self->v.velocity[2],
			self->v.v_angle[0], self->v.v_angle[1], self->v.v_angle[2], self->v.view_ofs[2],
			self->v.health, self->v.max_health, self->v.armorvalue, (int)self->v.weapon,
			self->v.currentammo, self->v.ammo_shells, self->v.ammo_nails, self->v.ammo_rockets,
			self->v.ammo_cells, (int)self->v.items, self->v.deadflag, self->v.frags, (int)self->v.flags);
		out_add(",\"actors\":[");
		{
			vec3_t eye;
			VectorCopy(self->v.origin, eye);
			eye[2] += self->v.view_ofs[2];
			n = qcvm->num_edicts;
			for (i = 2; i < n; i++) {
				edict_t *e = EDICT_NUM(i);
				vec3_t tgt;
				trace_t tr;
				int los;
				if (!is_actor(e, i)) continue;
				/* the same ray as the game's own visible() in ai.qc: eye to view_ofs, no monsters */
				VectorCopy(e->v.origin, tgt);
				tgt[2] += e->v.view_ofs[2];
				tr = SV_Move(eye, vec3_origin, vec3_origin, tgt, MOVE_NOMONSTERS, self);
				los = tr.fraction >= 1.0 && !(tr.inopen && tr.inwater);
				out_add("%s{\"id\":%d,\"pos\":[%.3f,%.3f,%.3f],\"health\":%.2f,\"deadflag\":%.0f,"
					"\"los\":%d,\"yaw\":%.3f,\"name\":",
					first ? "" : ",", i, e->v.origin[0], e->v.origin[1], e->v.origin[2], e->v.health,
					e->v.deadflag, los, e->v.angles[1]);
				json_str(PR_GetString(e->v.classname));
				out_add("}");
				first = 0;
			}
		}
		out_add("]");
		PR_SwitchQCVM(NULL);
	} else {
		out_add(",\"self\":null,\"actors\":[]");
	}
	out_add(",\"events\":[%s]}", ufa_ev);
	ufa_ev_len = 0; ufa_ev[0] = 0; ufa_ev_n = 0;
}

/* ------------------------------------------------------------------ commands */
static void release_all (void)
{
	in_forward.state = in_back.state = in_moveleft.state = in_moveright.state = 0;
	in_attack.state = in_jump.state = 0;
	in_impulse = 0;
}

static void cmd_reset (const char *args)
{
	unsigned seed = 1;
	char map[64] = "lq_e1m1";
	int warm = 30, guard;
	char buf[128];
	sscanf(args, "%u %63s %d", &seed, map, &warm);
	release_all();
	p_map[0] = 0; p_dead = 0; p_secrets = 0; p_intermission = 0;
	ufa_invalidate();
	srand(seed);
	snprintf(buf, sizeof(buf), "map %s\n", map);
	Cbuf_AddText(buf);
	for (guard = 0; guard < 6000; guard++) {
		Host_Frame(UFA_DT);
		if (guard > 2 && cls.signon == SIGNONS && ufa_self_client() && !strcmp(sv.name, map)) break;
	}
	ufa_frames = 0;
	q_strlcpy(p_map, sv.name, sizeof(p_map));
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
	int fwd = 0, side = 0, fire = 0, jump = 0, imp = 0, k;
	sscanf(args, "%f %f %d %d %d %d %d", &dyaw, &dpitch, &fwd, &side, &fire, &jump, &imp);
	in_forward.state = fwd > 0; in_back.state = fwd < 0;
	in_moveright.state = side > 0; in_moveleft.state = side < 0;
	in_attack.state = fire ? 1 : 0;
	in_jump.state = jump ? 1 : 0;
	if (imp) in_impulse = imp;
	for (k = 0; k < UFA_FRAMES; k++) {
		cl.viewangles[YAW] += dyaw / UFA_FRAMES;
		cl.viewangles[PITCH] -= dpitch / UFA_FRAMES;   /* Quake pitch is positive DOWN */
		cl.viewangles[YAW] -= floor (cl.viewangles[YAW] / 360.0) * 360.0;
		if (cl.viewangles[PITCH] > cl_maxpitch.value) cl.viewangles[PITCH] = cl_maxpitch.value;
		if (cl.viewangles[PITCH] < cl_minpitch.value) cl.viewangles[PITCH] = cl_minpitch.value;
		ufa_frame();
	}
	ufa_state("ok");
	reply();
}

static void cmd_draw (void)
{
	int k;
	/* the console slide-up runs inside SCR_UpdateScreen, which lockstep skips */
	scr_con_current = 0;
	Con_ClearNotify();
	ufa_norender = false;
	for (k = 0; k < 2; k++) SCR_UpdateScreen();
	ufa_norender = true;
	out_add("{\"status\":\"ok\",\"drawn\":1}");
	reply();
}

static void cmd_console (const char *args)
{
	Cbuf_AddText(args);
	Cbuf_AddText("\n");
	Cbuf_Execute();
	out_add("{\"status\":\"ok\"}");
	reply();
}

void UFA_Main (void)
{
	int lsock, port, one = 1;
	struct sockaddr_in addr;
	static char line[8192];
	size_t len = 0;

	port = atoi(getenv("UFA_PORT"));
	ufa_norender = getenv("UFA_RENDER") ? false : true;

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

	for (;;) {
		char *nl;
		ssize_t n;
		while (!(nl = (char *) memchr(line, '\n', len))) {
			if (len >= sizeof(line) - 1) len = 0;
			n = recv(ufa_sock, line + len, sizeof(line) - 1 - len, 0);
			if (n <= 0) _exit(0);
			len += n;
		}
		*nl = 0;
		if (nl > line && nl[-1] == '\r') nl[-1] = 0;
		switch (line[0]) {
		case 'R': cmd_reset(line + 1); break;
		case 'S': cmd_step(line + 1); break;
		case 'D': cmd_draw(); break;
		case 'C': cmd_console(line + 2); break;
		case 'Q': out_add("{\"status\":\"bye\"}"); reply(); _exit(0); break;
		default: out_add("{\"status\":\"error\",\"error\":\"bad command\"}"); reply(); break;
		}
		len -= (nl + 1 - line);
		memmove(line, nl + 1, len);
	}
}
