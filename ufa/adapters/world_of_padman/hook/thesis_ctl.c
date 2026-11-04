/*
 * thesis_ctl.c -- UFA lockstep control hook for the World of Padman qagame module.
 *
 * Written for the UFA adapter (uid R61940). Copied from the sibling OpenArena
 * hook (ufa/adapters/openarena/hook/thesis_ctl.c) and adapted to WoP 1.7.0.
 *
 * SCOPE: adds NO gameplay. It (a) opens a loopback TCP control port from inside
 * the native qagame shared object, (b) drives one server side client slot
 * through the stock trap_BotUserCommand seam, the seam botlib bots use, and
 * (c) writes the authoritative state as one JSON line per control step.
 *
 * Everything is inert unless the cvar thesis_port is nonzero. With it unset
 * every entry point returns on a cached int and the module is stock.
 *
 * CADENCE. One control step = thesis_kticks server frames. With sv_fps 52
 * (19 ms frames) and kticks 7 a step is exactly 133 ms of game time.
 *
 * LOCKSTEP. ThesisCtl_PreFrame blocks in recv until the controller sends a
 * line, so the world cannot advance without an action.
 *
 * Wire, one line each way:
 *   -> ACT fwd right up dyaw dpitch buttons nextweapon   one control step
 *   -> CMD console text                                  one no-op step
 *   -> ITEMS                                             no step, static item list
 *   -> QUIT
 *   <- one JSON state line
 */

#include "g_local.h"

#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <errno.h>
#include <stdio.h>

#define TB_RXBUF  4096
#define TB_TXBUF  65536
#define TB_NRAYS  9
#define TB_RAYLEN 512.0f

static int  tb_enabled  = 0;
static int  tb_listener = -1;
static int  tb_conn     = -1;
static int  tb_agent    = -1;     /* client slot of the agent */
static int  tb_spawned  = 0;
static int  tb_kticks   = 7;
static int  tb_autorespawn = 0; /* opt-in diagnostic: a dead agent presses attack */
static int  tb_subframe = 0;
static int  tb_steps    = 0;
static char tb_rx[TB_RXBUF];
static int  tb_rxlen = 0;
static char tb_tx[TB_TXBUF];

static const float tb_ray_yaw[TB_NRAYS] =
{ -90.f, -60.f, -35.f, -15.f, 0.f, 15.f, 35.f, 60.f, 90.f };

/* the action held for one control step */
static struct {
	int   fwd, rgt, up, buttons, nextwep;
	float dyaw, dpitch;
} tb_act;
static float tb_yaw0, tb_pitch0;     /* view at the start of the step */
static float tb_lyaw, tb_lpitch;     /* pass 3: view the previous subframe commanded */
static int   tb_wwant = 0;           /* pending weapon, held until it completes */

/* per step accumulators */
static int tb_a_shots, tb_a_dmgout, tb_a_dmgin, tb_a_kills, tb_a_deaths, tb_a_pick;
static int tb_a_hits, tb_a_dmgself, tb_a_dmgteam, tb_a_suicides;
static int tb_t_kills = 0, tb_t_deaths = 0;
static int tb_killed_by = -1, tb_last_victim = -1, tb_last_mod = 0;
static int tb_hit_mod = 0, tb_hit_target = -1, tb_dmg_from = -1, tb_dmg_mod = 0;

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

/* amount is health plus armour taken. Only a damaging application on ANOTHER client
 * counts as a hit; self damage and team damage are kept apart and never credited. */
void ThesisCtl_NoteDamage(int attacker, int target, int amount, int mod)
{
	if (!tb_enabled || target < 0 || target >= MAX_CLIENTS) {
		return;
	}
	if (attacker == tb_agent) {
		if (target == tb_agent) {
			tb_a_dmgself += amount;
		} else if (OnSameTeam(&g_entities[attacker], &g_entities[target])) {
			tb_a_dmgteam += amount;
		} else {
			tb_a_dmgout += amount;
			tb_a_hits++;
			tb_hit_mod    = mod;
			tb_hit_target = target;
		}
	}
	if (target == tb_agent) {
		tb_a_dmgin += amount;
		tb_dmg_from = attacker;
		tb_dmg_mod  = mod;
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
		if (attacker == tb_agent) {
			tb_a_suicides++;
		}
	} else if (attacker == tb_agent && victim >= 0 && victim < MAX_CLIENTS
	           && !OnSameTeam(&g_entities[attacker], &g_entities[victim])) {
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

/* --------------------------------------------------------------------- net */

static void TB_Fatal(const char *why)
{
	Com_Printf(S_COLOR_RED "thesis_ctl: %s, hook disabled\n", why);
	if (tb_conn >= 0) {
		close(tb_conn);
		tb_conn = -1;
	}
	if (tb_listener >= 0) {
		close(tb_listener);
		tb_listener = -1;
	}
	tb_enabled = 0;
}

static int TB_Listen(int port)
{
	struct sockaddr_in sa;
	int one = 1;

	tb_listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
	if (tb_listener < 0) {
		return 0;
	}
	setsockopt(tb_listener, SOL_SOCKET, SO_REUSEADDR, (const char *)&one, sizeof(one));
	memset(&sa, 0, sizeof(sa));
	sa.sin_family      = AF_INET;
	sa.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
	sa.sin_port        = htons((unsigned short)port);
	if (bind(tb_listener, (struct sockaddr *)&sa, sizeof(sa)) != 0) {
		return 0;
	}
	return listen(tb_listener, 1) == 0;
}

static int TB_SendLine(const char *s)
{
	int len = strlen(s), off = 0;

	while (off < len) {
		int n = send(tb_conn, s + off, len - off, MSG_NOSIGNAL);
		if (n <= 0) {
			if (n < 0 && errno == EINTR) {
				continue;
			}
			return 0;
		}
		off += n;
	}
	return 1;
}

/* blocking read of one line: this is the lockstep barrier */
static int TB_RecvLine(char *out, int outsz)
{
	for ( ;; ) {
		int i, n;

		for (i = 0; i < tb_rxlen; i++) {
			if (tb_rx[i] == '\n') {
				int cp = i < outsz - 1 ? i : outsz - 1;
				memcpy(out, tb_rx, cp);
				out[cp] = '\0';
				memmove(tb_rx, tb_rx + i + 1, tb_rxlen - i - 1);
				tb_rxlen -= i + 1;
				return 1;
			}
		}
		if (tb_rxlen >= TB_RXBUF) {
			tb_rxlen = 0;
			return 0;
		}
		n = recv(tb_conn, tb_rx + tb_rxlen, TB_RXBUF - tb_rxlen, 0);
		if (n <= 0) {
			if (n < 0 && errno == EINTR) {
				continue;
			}
			return 0;
		}
		tb_rxlen += n;
	}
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
	Info_SetValueForKey(userinfo, "model", "padman");
	Info_SetValueForKey(userinfo, "headmodel", "padman");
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
	Com_Printf("thesis_ctl: agent is client %i\n", cn);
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

#define TB_EMIT(...) do { p += snprintf(p, (size_t)(end - p), __VA_ARGS__); \
		if (p >= end) { p = end - 1; } } while (0)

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
	char      *p = tb_tx, *end = tb_tx + TB_TXBUF - 8;
	int        i, n;
	gentity_t *ent = tb_spawned ? &g_entities[tb_agent] : NULL;
	char       nm[40];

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
		TB_EMIT("\"agent\":{\"cn\":%i,\"spawned\":1,\"team\":%i,\"alive\":%i,\"pmtype\":%i,"
		        "\"pos\":[%.2f,%.2f,%.2f],\"vel\":[%.2f,%.2f,%.2f],"
		        "\"ang\":[%.3f,%.3f],\"hp\":%i,\"hpmax\":%i,\"armor\":%i,"
		        "\"weapon\":%i,\"ammo\":%i,\"weapons\":%i,\"wstate\":%i,"
		        "\"pmf\":%i,\"vh\":%i,\"ground\":%i,\"score\":%i,\"powerups\":%i,"
		        "\"holdable\":%i,\"kills\":%i,\"deaths\":%i,"
		        "\"shots\":%i,\"hits\":%i,\"dmg_out\":%i,\"dmg_in\":%i,"
		        "\"dmg_self\":%i,\"dmg_team\":%i,\"d_suicides\":%i,"
		        "\"d_kills\":%i,\"d_deaths\":%i,\"d_pickups\":%i,"
		        "\"acc_hits\":%i,\"acc_shots\":%i,"
		        "\"hit_mod\":%i,\"hit_target\":%i,\"dmg_from\":%i,\"dmg_mod\":%i,"
		        "\"killed_by\":%i,\"last_victim\":%i,\"last_mod\":%i,\"rays\":[",
		        tb_agent, (int)cl->sess.sessionTeam,
		        (ps->stats[STAT_HEALTH] > 0 && ps->pm_type != PM_DEAD) ? 1 : 0,
		        ps->pm_type,
		        ps->origin[0], ps->origin[1], ps->origin[2],
		        ps->velocity[0], ps->velocity[1], ps->velocity[2],
		        ps->viewangles[YAW], ps->viewangles[PITCH],
		        ps->stats[STAT_HEALTH], ps->stats[STAT_MAX_HEALTH], ps->stats[STAT_ARMOR],
		        w, (w > 0 && w < MAX_WEAPONS) ? ps->ammo[w] : 0, ps->stats[STAT_WEAPONS],
		        ps->weaponstate, ps->pm_flags, ps->viewheight,
		        ps->groundEntityNum != ENTITYNUM_NONE ? 1 : 0,
		        ps->persistant[PERS_SCORE], pw, ps->stats[STAT_HOLDABLE_ITEM],
		        tb_t_kills, tb_t_deaths,
		        tb_a_shots, tb_a_hits, tb_a_dmgout, tb_a_dmgin,
		        tb_a_dmgself, tb_a_dmgteam, tb_a_suicides,
		        tb_a_kills, tb_a_deaths, tb_a_pick,
		        cl->accuracy_hits, cl->accuracy_shots,
		        tb_hit_mod, tb_hit_target, tb_dmg_from, tb_dmg_mod,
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
		TB_EMIT("%s{\"cn\":%i,\"name\":\"%s\",\"bot\":%i,\"team\":%i,"
		        "\"pos\":[%.1f,%.1f,%.1f],\"hp\":%i,\"alive\":%i,\"los\":%i}",
		        n ? "," : "", i, nm, (e->r.svFlags & SVF_BOT) ? 1 : 0,
		        (int)c->sess.sessionTeam,
		        c->ps.origin[0], c->ps.origin[1], c->ps.origin[2],
		        c->ps.stats[STAT_HEALTH],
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
			TB_EMIT("%c", (e->r.svFlags & SVF_NOCLIENT) ? '0' : '1');
		}
	}
	TB_EMIT("\"}\n");
}

static void TB_BuildItems(void)
{
	char *p = tb_tx, *end = tb_tx + TB_TXBUF - 8;
	int   i, n = 0;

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
	TB_EMIT("]}\n");
}

/* ----------------------------------------------------------------- actions */

static int TB_NextCarried(gclient_t *cl)
{
	int i, w;

	for (i = 1; i < WP_NUM_WEAPONS; i++) {
		w = (cl->ps.weapon + i) % WP_NUM_WEAPONS;
		if (w > WP_NONE && (cl->ps.stats[STAT_WEAPONS] & (1 << w))
		    && (cl->ps.ammo[w] != 0 || w == WP_PUNCHY)) {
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
		tb_pitch0 = AngleNormalize180(cl->ps.viewangles[PITCH]);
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
	/* Pass 3: shipped default, the agent respawns only when its own action presses
	 * fire or use, or after g_forcerespawn (20 s), as a human does. thesis_autorespawn 1
	 * is an opt-in diagnostic that presses attack while dead (g_active.c ClientThink_real). */
	if (tb_autorespawn && cl->ps.stats[STAT_HEALTH] <= 0) {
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
	if (subframe > 0) {
		/* Pass 3 (as ET Legacy): the game itself moved the view inside this step. A
		 * respawn or a teleport sets the spawn or destination angles (SetClientViewAngle,
		 * g_client.c ClientSpawn, g_misc.c TeleportPlayer), and the engine clamps pitch
		 * (bg_pmove.c PM_UpdateViewAngles). Re-base on the game's view so the remaining
		 * shares apply from there, each still dyaw / kticks, instead of putting the
		 * step-start view back. The controlled slot thinks in the same server frame as
		 * its command (G_RunClient), so ps carries no frame lag and a small margin over
		 * the short-angle quantisation (0.0055 deg) is enough. */
		float share = (float)subframe / (float)tb_kticks;
		float vy    = cl->ps.viewangles[YAW];
		float vp    = AngleNormalize180(cl->ps.viewangles[PITCH]);

		if (fabs(AngleNormalize180(vy - tb_lyaw)) > 0.5f || fabs(vp - tb_lpitch) > 0.5f) {
			tb_yaw0   = vy - tb_act.dyaw * share;
			tb_pitch0 = vp - tb_act.dpitch * share;
		}
	}
	f     = (float)(subframe + 1) / (float)tb_kticks;
	yaw   = AngleMod(tb_yaw0 + tb_act.dyaw * f);
	pitch = tb_pitch0 + tb_act.dpitch * f;
	if (pitch > 89.f) {
		pitch = 89.f;
	}
	if (pitch < -89.f) {
		pitch = -89.f;
	}
	tb_lyaw   = yaw;
	tb_lpitch = pitch;
	cmd.angles[YAW]   = ANGLE2SHORT(yaw) - cl->ps.delta_angles[YAW];
	cmd.angles[PITCH] = ANGLE2SHORT(pitch) - cl->ps.delta_angles[PITCH];
	cmd.angles[ROLL]  = 0;

	trap_BotUserCommand(tb_agent, &cmd);
}

static void TB_StepReset(void)
{
	tb_a_shots = tb_a_dmgout = tb_a_dmgin = tb_a_kills = tb_a_deaths = tb_a_pick = 0;
	tb_a_hits = tb_a_dmgself = tb_a_dmgteam = tb_a_suicides = 0;
}

/* --------------------------------------------------------------- lifecycle */

void ThesisCtl_Init(void)
{
	int port = trap_Cvar_VariableIntegerValue("thesis_port");
	int k    = trap_Cvar_VariableIntegerValue("thesis_kticks");
	int one  = 1;

	if (port <= 0) {
		tb_enabled = 0;
		return;
	}
	tb_kticks = (k > 0) ? k : 7;
	tb_autorespawn = trap_Cvar_VariableIntegerValue("thesis_autorespawn") ? 1 : 0;
	tb_rxlen  = 0;
	if (!TB_Listen(port)) {
		TB_Fatal("listen failed");
		return;
	}
	Com_Printf("thesis_ctl: listening on 127.0.0.1:%i, kticks %i\n", port, tb_kticks);
	tb_conn = accept(tb_listener, NULL, NULL);
	if (tb_conn < 0) {
		TB_Fatal("accept failed");
		return;
	}
	setsockopt(tb_conn, IPPROTO_TCP, TCP_NODELAY, (const char *)&one, sizeof(one));
	tb_enabled = 1;
}

void ThesisCtl_PreFrame(void)
{
	char line[TB_RXBUF];

	if (!tb_enabled) {
		return;
	}
	if (!tb_spawned && level.time - level.startTime >= 500) {
		TB_SpawnAgent();
		if (!tb_enabled) {
			return;
		}
		TB_StepReset();
	}
	if (tb_subframe == 0) {
		for ( ;; ) {
			if (!TB_RecvLine(line, sizeof(line))) {
				TB_Fatal("controller disconnected");
				return;
			}
			if (!strncmp(line, "ITEMS", 5)) {
				TB_BuildItems();
				if (!TB_SendLine(tb_tx)) {
					TB_Fatal("send failed");
					return;
				}
				continue;
			}
			break;
		}
		if (!strncmp(line, "QUIT", 4)) {
			TB_Fatal("controller asked to quit");
			trap_SendConsoleCommand(EXEC_APPEND, "quit\n");
			return;
		}
		memset(&tb_act, 0, sizeof(tb_act));
		if (!strncmp(line, "CMD ", 4)) {
			trap_SendConsoleCommand(EXEC_APPEND, va("%s\n", line + 4));
		} else if (!strncmp(line, "ACT ", 4)) {
			sscanf(line + 4, "%i %i %i %f %f %i %i", &tb_act.fwd, &tb_act.rgt, &tb_act.up,
			       &tb_act.dyaw, &tb_act.dpitch, &tb_act.buttons, &tb_act.nextwep);
		}
		TB_StepReset();
	}
	if (tb_spawned) {
		TB_PushCmd(tb_subframe);
	}
}

void ThesisCtl_PostFrame(void)
{
	if (!tb_enabled) {
		return;
	}
	if (++tb_subframe < tb_kticks) {
		return;
	}
	tb_subframe = 0;
	tb_steps++;
	TB_BuildState();
	if (!TB_SendLine(tb_tx)) {
		TB_Fatal("send failed");
	}
}

void ThesisCtl_Shutdown(int restart)
{
	/* A native module is unloaded on map_restart too (VM_Restart), so the socket
	 * cannot survive either way. The adapter resets episodes by relaunching. */
	(void)restart;
	if (tb_conn >= 0) {
		close(tb_conn);
		tb_conn = -1;
	}
	if (tb_listener >= 0) {
		close(tb_listener);
		tb_listener = -1;
	}
	tb_enabled = 0;
	tb_spawned = 0;
}
