/*
 * thesis_ctl.c -- UFA lockstep control hook for qagame, QVM variant.
 *
 * Written for the UFA adapter of QuakeJS (uid R63970). Derived from the OpenArena adapter's
 * native hook (ufa/adapters/openarena/hook/thesis_ctl.c). The taps, the agent slot and the
 * state record are the same. Only the transport differs, because QuakeJS runs the game
 * module as a QVM compiled to JavaScript and a QVM has no sockets and cannot block:
 *
 *   in:   the JS host writes one line to the cvar thesis_line, then runs frames.
 *   out:  the record is printed through trap_Printf in chunks of console lines beginning
 *         @UFA, which the JS host removes from the console.
 *
 * Inert unless the cvar thesis_port is nonzero: every entry point returns on a cached int.
 * Adds no gameplay. A control step is thesis_kticks server frames, 7 frames of 19 ms.
 *
 * Lines: ACT fwd right up dyaw dpitch buttons nextweapon | CMD console text
 * An empty thesis_line leaves the hook passive, which covers the settle frames that
 * SV_SpawnServer runs while the host cannot answer.
 */

#include "g_local.h"

#define TB_TXBUF  32768
#define TB_CHUNK  900
#define TB_NRAYS  9
#define TB_RAYLEN 512.0f

static int  tb_enabled  = 0;
static int  tb_agent    = -1;     /* client slot of the agent */
static int  tb_spawned  = 0;
static int  tb_kticks   = 7;
static int  tb_subframe = 0;
static int  tb_active   = 0;      /* inside a commanded step */
static int  tb_steps    = 0;
static char tb_tx[TB_TXBUF];

static float tb_ray_yaw[TB_NRAYS] =
{ -90.f, -60.f, -35.f, -15.f, 0.f, 15.f, 35.f, 60.f, 90.f };

/* the action held for one control step */
static struct {
	int   fwd, rgt, up, buttons, nextwep;
	float dyaw, dpitch;
} tb_act;
static float tb_yaw0, tb_pitch0;     /* view at the start of the step */
static int   tb_wwant = 0;           /* pending weapon, held until it completes */

/* per step accumulators */
static int tb_a_shots, tb_a_dmgout, tb_a_dmgin, tb_a_kills, tb_a_deaths, tb_a_pick;
static int tb_prev_hits = 0;
static int tb_d_hits = 0;
static int tb_t_kills = 0, tb_t_deaths = 0;
static int tb_killed_by = -1, tb_last_victim = -1, tb_last_mod = 0;

/* ------------------------------------------------------------- public taps */

int ThesisCtl_IsControlled(int clientNum)
{
	return (tb_enabled && clientNum == tb_agent) ? 1 : 0;
}

int ThesisCtl_Seed(void)
{
	return trap_Cvar_VariableIntegerValue("thesis_seed");
}

void ThesisCtl_NoteShot(int clientNum)
{
	if (tb_enabled && clientNum == tb_agent) {
		tb_a_shots++;
	}
}

void ThesisCtl_NoteDamage(int attacker, int target, int damage)
{
	if (!tb_enabled) {
		return;
	}
	if (attacker == tb_agent && target != tb_agent) {
		tb_a_dmgout += damage;
	}
	if (target == tb_agent) {
		tb_a_dmgin += damage;
	}
}

void ThesisCtl_NoteDeath(int attacker, int victim, int mod)
{
	if (!tb_enabled) {
		return;
	}
	if (victim == tb_agent) {
		tb_a_deaths++;
		tb_t_deaths++;
		tb_killed_by = attacker;
		tb_last_mod  = mod;
	} else if (attacker == tb_agent) {
		tb_a_kills++;
		tb_t_kills++;
		tb_last_victim = victim;
		tb_last_mod    = mod;
	}
}

void ThesisCtl_NotePickup(int clientNum)
{
	if (tb_enabled && clientNum == tb_agent) {
		tb_a_pick++;
	}
}

static void TB_Fatal(const char *why)
{
	G_Printf(S_COLOR_RED "thesis_ctl: %s, hook disabled\n", why);
	tb_enabled = 0;
}

/* ------------------------------------------------------------------- agent */

static void TB_SpawnAgent(void)
{
	char  userinfo[MAX_INFO_STRING];
	char *denied;
	int   cn = trap_BotAllocateClient();

	if (cn < 0) {
		TB_Fatal("no free client slot");
		return;
	}
	tb_agent = cn;    /* before ClientConnect: the G_BotConnect guard reads it */
	userinfo[0] = '\0';
	Info_SetValueForKey(userinfo, "name", "agent");
	Info_SetValueForKey(userinfo, "rate", "25000");
	Info_SetValueForKey(userinfo, "snaps", "20");
	Info_SetValueForKey(userinfo, "ip", "localhost");
	Info_SetValueForKey(userinfo, "model", "sarge");
	Info_SetValueForKey(userinfo, "headmodel", "sarge");
	Info_SetValueForKey(userinfo, "skill", "3");
	Info_SetValueForKey(userinfo, "handicap", "100");
	trap_SetUserinfo(cn, userinfo);
	denied = ClientConnect(cn, qtrue, qtrue);
	if (denied) {
		TB_Fatal(denied);
		return;
	}
	ClientBegin(cn);
	tb_spawned = 1;
	G_Printf("thesis_ctl: agent is client %i\n", cn);
}

/* game's own line of sight, from the agent's eye to the other body's eye */
static int TB_CanSee(gentity_t *self, gentity_t *other)
{
	trace_t tr;
	vec3_t  start, end;

	VectorCopy(self->client->ps.origin, start);
	start[2] += self->client->ps.viewheight;
	VectorCopy(other->client->ps.origin, end);
	end[2] += other->client->ps.viewheight;
	if (!trap_InPVS(start, end)) {
		return 0;
	}
	trap_Trace(&tr, start, NULL, NULL, end, self->s.number, CONTENTS_SOLID);
	return tr.fraction == 1.0f;
}

/* ------------------------------------------------------------------- state */

static char *tb_p;
static char *tb_end;

static void TB_Begin(void)
{
	tb_p   = tb_tx;
	tb_end = tb_tx + TB_TXBUF - 8;
	tb_tx[0] = '\0';
}

static void QDECL TB_EMIT(const char *fmt, ...)
{
	va_list ap;

	if (tb_end - tb_p < 2) {
		return;
	}
	va_start(ap, fmt);
	Q_vsnprintf(tb_p, tb_end - tb_p, fmt, ap);
	va_end(ap);
	tb_p += strlen(tb_p);
}

/* The QVM has no sockets, so a record leaves as console lines the JS host filters out. */
static void TB_Flush(char kind)
{
	static char chunk[TB_CHUNK + 16];
	int len = strlen(tb_tx), off = 0;

	do {
		int n = len - off, more;

		if (n > TB_CHUNK) {
			n = TB_CHUNK;
		}
		more = (off + n < len) ? 1 : 0;
		chunk[0] = '@'; chunk[1] = 'U'; chunk[2] = 'F'; chunk[3] = 'A';
		chunk[4] = kind; chunk[5] = more ? '1' : '0'; chunk[6] = ' ';
		memcpy(chunk + 7, tb_tx + off, n);
		chunk[7 + n] = '\n';
		chunk[8 + n] = '\0';
		trap_Printf(chunk);
		off += n;
	} while (off < len);
}

static void TB_NameEscape(const char *in, char *out, int outsz)
{
	int o = 0;

	for ( ; *in && o < outsz - 1; in++) {
		if (*in == '^' && in[1]) {     /* colour code */
			in++;
			continue;
		}
		if (*in != '\\' && *in != '"' && (unsigned char)*in >= 0x20 && (unsigned char)*in < 0x7f) {
			out[o++] = *in;
		}
	}
	out[o] = '\0';
}

static void TB_BuildState(void)
{
	int        i, n;
	gentity_t *ent = tb_spawned ? &g_entities[tb_agent] : NULL;
	char       nm[40];

	TB_Begin();
	TB_EMIT("{\"step\":%i,\"time\":%i,\"intermission\":%i,", tb_steps, level.time,
	        level.intermissiontime ? 1 : 0);

	if (ent && ent->inuse && ent->client) {
		gclient_t     *cl = ent->client;
		playerState_t *ps = &cl->ps;
		int            w  = ps->weapon;
		int            pw = 0;

		for (i = 1; i < PW_NUM_POWERUPS && i < 16; i++) {
			if (ps->powerups[i] > level.time) {
				pw |= 1 << i;
			}
		}
		/* One long variadic call reads stack garbage past about 25 arguments in the QVM,
		 * so the record is written in short calls. */
		TB_EMIT("\"agent\":{\"cn\":%i,\"spawned\":1,\"team\":%i,\"alive\":%i,\"pmtype\":%i,",
		        tb_agent, (int)cl->sess.sessionTeam,
		        (ps->stats[STAT_HEALTH] > 0 && ps->pm_type != PM_DEAD) ? 1 : 0,
		        ps->pm_type);
		TB_EMIT("\"pos\":[%.2f,%.2f,%.2f],\"vel\":[%.2f,%.2f,%.2f],",
		        ps->origin[0], ps->origin[1], ps->origin[2],
		        ps->velocity[0], ps->velocity[1], ps->velocity[2]);
		TB_EMIT("\"ang\":[%.3f,%.3f],\"hp\":%i,\"hpmax\":%i,\"armor\":%i,",
		        ps->viewangles[YAW], ps->viewangles[PITCH],
		        ps->stats[STAT_HEALTH], ps->stats[STAT_MAX_HEALTH], ps->stats[STAT_ARMOR]);
		TB_EMIT("\"weapon\":%i,\"ammo\":%i,\"weapons\":%i,\"wstate\":%i,",
		        w, (w > 0 && w < MAX_WEAPONS) ? ps->ammo[w] : 0, ps->stats[STAT_WEAPONS],
		        ps->weaponstate);
		TB_EMIT("\"pmf\":%i,\"vh\":%i,\"ground\":%i,\"score\":%i,\"powerups\":%i,",
		        ps->pm_flags, ps->viewheight,
		        ps->groundEntityNum != ENTITYNUM_NONE ? 1 : 0,
		        ps->persistant[PERS_SCORE], pw);
		TB_EMIT("\"holdable\":%i,\"kills\":%i,\"deaths\":%i,",
		        ps->stats[STAT_HOLDABLE_ITEM], tb_t_kills, tb_t_deaths);
		TB_EMIT("\"shots\":%i,\"hits\":%i,\"dmg_out\":%i,\"dmg_in\":%i,",
		        tb_a_shots, tb_d_hits, tb_a_dmgout, tb_a_dmgin);
		TB_EMIT("\"d_kills\":%i,\"d_deaths\":%i,\"d_pickups\":%i,",
		        tb_a_kills, tb_a_deaths, tb_a_pick);
		TB_EMIT("\"acc_hits\":%i,\"acc_shots\":%i,",
		        cl->accuracy_hits, cl->accuracy_shots);
		TB_EMIT("\"killed_by\":%i,\"last_victim\":%i,\"last_mod\":%i,\"rays\":[",
		        tb_killed_by, tb_last_victim, tb_last_mod);

		/* clearance probes in the agent's frame (engine traces, game units) */
		for (i = 0; i < TB_NRAYS; i++) {
			trace_t tr;
			vec3_t  ang, fwd, start, stop, mins = { -10, -10, -8 }, maxs = { 10, 10, 8 };

			VectorCopy(ps->origin, start);
			start[2] += 8.f;
			ang[PITCH] = 0.f;
			ang[YAW]   = AngleMod(ps->viewangles[YAW] + tb_ray_yaw[i]);
			ang[ROLL]  = 0.f;
			AngleVectors(ang, fwd, NULL, NULL);
			VectorMA(start, TB_RAYLEN, fwd, stop);
			trap_Trace(&tr, start, mins, maxs, stop, ent->s.number,
			           CONTENTS_SOLID | CONTENTS_PLAYERCLIP);
			TB_EMIT("%s%.0f", i ? "," : "", tr.fraction * TB_RAYLEN);
		}
		TB_EMIT("]},");
	} else {
		TB_EMIT("\"agent\":{\"spawned\":0,\"alive\":0},");
	}

	/* every other combatant, visible or not */
	TB_EMIT("\"players\":[");
	n = 0;
	for (i = 0; i < level.maxclients; i++) {
		gentity_t *e = &g_entities[i];
		gclient_t *c = &level.clients[i];

		if (i == tb_agent || !e->inuse || c->pers.connected != CON_CONNECTED) {
			continue;
		}
		if (c->sess.sessionTeam == TEAM_SPECTATOR) {
			continue;
		}
		TB_NameEscape(c->pers.netname, nm, sizeof(nm));
		TB_EMIT("%s{\"cn\":%i,\"name\":\"%s\",\"bot\":%i,\"team\":%i,",
		        n ? "," : "", i, nm, (e->r.svFlags & SVF_BOT) ? 1 : 0,
		        (int)c->sess.sessionTeam);
		TB_EMIT("\"pos\":[%.1f,%.1f,%.1f],\"hp\":%i,",
		        c->ps.origin[0], c->ps.origin[1], c->ps.origin[2],
		        c->ps.stats[STAT_HEALTH]);
		TB_EMIT("\"alive\":%i,\"los\":%i}",
		        (c->ps.stats[STAT_HEALTH] > 0 && c->ps.pm_type != PM_DEAD) ? 1 : 0,
		        (ent && ent->inuse && ent->client && c->ps.stats[STAT_HEALTH] > 0)
		        ? TB_CanSee(ent, e) : 0);
		n++;
	}

	/* item availability mask, one char per entry of the ITEMS list */
	TB_EMIT("],\"items_up\":\"");
	for (i = MAX_CLIENTS; i < level.num_entities; i++) {
		gentity_t *e = &g_entities[i];

		if (e->inuse && e->item && e->s.eType == ET_ITEM && !(e->flags & FL_DROPPED_ITEM)) {
			TB_EMIT((e->r.svFlags & SVF_NOCLIENT) ? "0" : "1");
		}
	}
	TB_EMIT("\"}");
}

static void TB_BuildItems(void)
{
	int i, n = 0;

	TB_Begin();
	TB_EMIT("{\"items\":[");
	for (i = MAX_CLIENTS; i < level.num_entities; i++) {
		gentity_t *e = &g_entities[i];

		if (e->inuse && e->item && e->s.eType == ET_ITEM && !(e->flags & FL_DROPPED_ITEM)) {
			TB_EMIT("%s{\"class\":\"%s\",\"pos\":[%.1f,%.1f,%.1f]}", n ? "," : "",
			        e->item->classname, e->r.currentOrigin[0], e->r.currentOrigin[1],
			        e->r.currentOrigin[2]);
			n++;
		}
	}
	TB_EMIT("]}");
}

/* ----------------------------------------------------------------- actions */

static int TB_NextCarried(gclient_t *cl)
{
	int i, w;

	for (i = 1; i < WP_NUM_WEAPONS; i++) {
		w = (cl->ps.weapon + i) % WP_NUM_WEAPONS;
		if (w > WP_NONE && (cl->ps.stats[STAT_WEAPONS] & (1 << w))
		    && (cl->ps.ammo[w] != 0 || w == WP_GAUNTLET)) {
			return w;
		}
	}
	return 0;
}

static void TB_PushCmd(int subframe)
{
	usercmd_t  cmd;
	gentity_t *ent = &g_entities[tb_agent];
	gclient_t *cl  = ent->client;
	float      yaw, pitch, f;

	if (!cl) {
		return;
	}
	if (subframe == 0) {
		tb_yaw0   = cl->ps.viewangles[YAW];
		tb_pitch0 = cl->ps.viewangles[PITCH];
		if (tb_act.nextwep && cl->ps.stats[STAT_HEALTH] > 0) {
			tb_wwant = TB_NextCarried(cl);
		}
	}

	memset(&cmd, 0, sizeof(cmd));
	cmd.serverTime  = level.time;
	cmd.forwardmove = (signed char)tb_act.fwd;
	cmd.rightmove   = (signed char)tb_act.rgt;
	cmd.upmove      = (signed char)tb_act.up;
	cmd.buttons     = tb_act.buttons;
	/* A dead body presses attack, the stock respawn key (g_active.c, ClientThink_real). */
	if (cl->ps.stats[STAT_HEALTH] <= 0) {
		cmd.buttons |= BUTTON_ATTACK;
	}
	cmd.weapon = cl->ps.weapon;
	if (tb_wwant) {
		if (cl->ps.weapon == tb_wwant || cl->ps.stats[STAT_HEALTH] <= 0) {
			tb_wwant = 0;
		} else {
			cmd.weapon = tb_wwant;
		}
	}

	/* The step's rotation is spread over its frames, so the view moves at a rate
	 * and does not jump inside one physics frame. The end of step angle is exact. */
	f     = (float)(subframe + 1) / (float)tb_kticks;
	yaw   = AngleMod(tb_yaw0 + tb_act.dyaw * f);
	pitch = AngleNormalize180(tb_pitch0) + tb_act.dpitch * f;
	if (pitch > 89.f) {
		pitch = 89.f;
	}
	if (pitch < -89.f) {
		pitch = -89.f;
	}
	cmd.angles[YAW]   = ANGLE2SHORT(yaw) - cl->ps.delta_angles[YAW];
	cmd.angles[PITCH] = ANGLE2SHORT(pitch) - cl->ps.delta_angles[PITCH];
	cmd.angles[ROLL]  = 0;

	trap_BotUserCommand(tb_agent, &cmd);
}

static void TB_StepReset(void)
{
	tb_a_shots = tb_a_dmgout = tb_a_dmgin = tb_a_kills = tb_a_deaths = tb_a_pick = 0;
	if (tb_spawned && g_entities[tb_agent].client) {
		tb_prev_hits = g_entities[tb_agent].client->accuracy_hits;
	}
}

/* --------------------------------------------------------------- lifecycle */

void ThesisCtl_Init(void)
{
	int port = trap_Cvar_VariableIntegerValue("thesis_port");
	int k    = trap_Cvar_VariableIntegerValue("thesis_kticks");

	if (port <= 0) {
		tb_enabled = 0;
		return;
	}
	tb_kticks  = (k > 0) ? k : 7;
	tb_enabled = 1;
	trap_Cvar_Set("thesis_line", "");
	trap_Printf("@UFAR0 ready\n");
}

/* tokens of the ACT line; the QVM library has no sscanf */
static void TB_ParseAct(char *s)
{
	char *p = s;

	tb_act.fwd     = atoi(COM_Parse(&p));
	tb_act.rgt     = atoi(COM_Parse(&p));
	tb_act.up      = atoi(COM_Parse(&p));
	tb_act.dyaw    = atof(COM_Parse(&p));
	tb_act.dpitch  = atof(COM_Parse(&p));
	tb_act.buttons = atoi(COM_Parse(&p));
	tb_act.nextwep = atoi(COM_Parse(&p));
}

void ThesisCtl_PreFrame(void)
{
	static char line[MAX_CVAR_VALUE_STRING];

	if (!tb_enabled) {
		return;
	}
	if (tb_subframe == 0) {
		trap_Cvar_VariableStringBuffer("thesis_line", line, sizeof(line));
		if (!line[0]) {
			tb_active = 0;
			return;
		}
		tb_active = 1;
		if (!tb_spawned && level.time - level.startTime >= 500) {
			TB_SpawnAgent();
			if (!tb_enabled) {
				return;
			}
			TB_BuildItems();
			TB_Flush('I');
			TB_StepReset();
		}
		memset(&tb_act, 0, sizeof(tb_act));
		if (!Q_strncmp(line, "CMD ", 4)) {
			trap_SendConsoleCommand(EXEC_APPEND, va("%s\n", line + 4));
		} else if (!Q_strncmp(line, "ACT ", 4)) {
			TB_ParseAct(line + 4);
		}
		TB_StepReset();
	}
	if (!tb_active) {
		return;
	}
	if (tb_spawned) {
		TB_PushCmd(tb_subframe);
	}
}

void ThesisCtl_PostFrame(void)
{
	if (!tb_enabled || !tb_active) {
		return;
	}
	if (++tb_subframe < tb_kticks) {
		return;
	}
	tb_subframe = 0;
	tb_active   = 0;
	tb_steps++;
	if (tb_spawned && g_entities[tb_agent].client) {
		tb_d_hits = g_entities[tb_agent].client->accuracy_hits - tb_prev_hits;
	}
	TB_BuildState();
	TB_Flush('S');
}

void ThesisCtl_Shutdown(int restart)
{
	(void)restart;
	tb_enabled = 0;
	tb_spawned = 0;
}
