/*
 * UFA in-engine hook for Eidolon (GPL Q3-derived game module, qagame QVM).
 *
 * Guarded: every entry point returns immediately unless the cvar ufa_enable is 1,
 * so the module behaves exactly like the stock source when disarmed.
 *
 * Protocol (files inside fs_homepath/<fs_game>/ufa/):
 *   state.json  written by this module at every decision point (every 133.3 ms of
 *               game time). Ends with the line "@@END".
 *   act.txt     written atomically by the relay:
 *               "<seq> <cmd> <move> <turn> <pitch> <fire> <jump> <crouch> <use> <nextw> <seed> E"
 *               cmd 0 = step, 1 = reset (map_restart with srand(seed)).
 * The module blocks inside G_RunFrame until a newer act.txt arrives. Combined with
 * the engine's fixedtime cvar this gives exact lockstep: game time does not advance
 * while the agent decides.
 *
 * The agent is the bot client whose name is "UfaAgent". Its BotAI is skipped and its
 * usercmd is built directly from the canonical action.
 */
#include "g_local.h"

int trap_RealTime(qtime_t *qtime);    /* no prototype in the stock headers */

vmCvar_t ufa_enable;
vmCvar_t ufa_seed;
vmCvar_t ufa_lastseq;
vmCvar_t ufa_timeout;
vmCvar_t ufa_nbots;
vmCvar_t ufa_skill;
vmCvar_t ufa_frames;
vmCvar_t ufa_agentnum;   /* client number of the agent, kept over a reset */
vmCvar_t ufa_fullreset;  /* 1: a reset reloads the map, which also reloads botlib's level state */
static int ufa_fc = 0;          /* server frames since reset */

static int ufa_agent = -1;
static int ufa_started = 0;      /* first state of this level written */
static int ufa_t0 = 0;           /* level.time of the reset observation */
static int ufa_k = 0;            /* decision index since reset */
static int ufa_seq = 0;          /* last action seq consumed */
static int ufa_nstate = 0;       /* states written by this module instance */
static int ufa_restarting = 0;
static int ufa_botsadded = 0;
static int ufa_resumed = 0;      /* wall ms when the last step's action was read */
static int ufa_tf = 0, ufa_tw = 0;  /* wall ms in game frames, and waiting, for the last step */

/* current action, held for the whole step */
static int a_move, a_fire, a_jump, a_crouch, a_use, a_nextw;
static float a_yaw, a_pitch;     /* absolute Q3 view angles to hold */
static int a_weapon = 0;
static int a_nextw_done = 0;

static char ufa_ev[12000];
static int ufa_evlen = 0;
static char ufa_buf[24000];

#define UFA_AGENT_NAME "UfaAgent"

static const char *ufa_botnames[] = { "artemis", "famine", "gork", "warlock", "caustic",
	"ironside", "dragoon", "creech" };

static void UFA_Cat(char *dst, int size, const char *src) {
	int l = strlen(dst);
	int n = strlen(src);
	if (l + n >= size - 1) return;
	memcpy(dst + l, src, n + 1);
}

void UFA_Init(int restart) {
	int again;
	trap_Cvar_Register(&ufa_enable, "ufa_enable", "0", 0);
	trap_Cvar_Register(&ufa_seed, "ufa_seed", "0", 0);
	trap_Cvar_Register(&ufa_lastseq, "ufa_lastseq", "0", 0);
	trap_Cvar_Register(&ufa_timeout, "ufa_timeout", "60000", 0);
	trap_Cvar_Register(&ufa_nbots, "ufa_nbots", "3", 0);
	trap_Cvar_Register(&ufa_skill, "ufa_skill", "2", 0);
	trap_Cvar_Register(&ufa_frames, "ufa_frames", "4", 0);
	trap_Cvar_Register(&ufa_agentnum, "ufa_agentnum", "-1", 0);
	trap_Cvar_Register(&ufa_fullreset, "ufa_fullreset", "1", 0);
	if (!ufa_enable.integer) return;
	srand(ufa_seed.integer);
	/* The engine's botlib draws from the exe's C runtime rand. G_REAL_TIME is called by nothing in
	 * the stock module, and the working copy eidolon_ufa.exe turns it into srand(arg), see
	 * apply_hook.py. The stock exe would take this for a pointer, so the adapter never runs
	 * ufa_enable 1 on the stock exe. */
	trap_RealTime((qtime_t *)ufa_seed.integer);
	/* keep the agent's identity from the first frame of a restart, otherwise the stock bot AI
	 * drives the body until the name lookup runs */
	again = restart || ufa_agentnum.integer >= 0;
	ufa_agent = again ? ufa_agentnum.integer : -1;
	ufa_started = 0;
	ufa_k = 0;
	ufa_seq = ufa_lastseq.integer;
	ufa_restarting = 0;
	ufa_evlen = 0;
	ufa_ev[0] = 0;
	ufa_botsadded = again;   /* bots survive a reset of either kind */
	trap_Cvar_Set("bot_pause", "0");
	/* a map load drops sv_cheats for a moment, which clears this cheat cvar */
	trap_Cvar_Set("fixedtime", "66");
	/* inputs of the previous episode must not leak into the new one */
	a_move = a_fire = a_jump = a_crouch = a_use = a_nextw = a_nextw_done = a_weapon = 0;
}

static int UFA_IsAgent(gentity_t *ent) {
	return ufa_enable.integer && ufa_agent >= 0 && ent && ent->s.number == ufa_agent;
}

static void UFA_Event(const char *type, int src, int tgt, int amount, const char *detail) {
	char line[256];
	if (!ufa_enable.integer || !ufa_started) return;
	Com_sprintf(line, sizeof(line), "%s{\"t\":\"%s\",\"lt\":%i,\"s\":%i,\"g\":%i,\"a\":%i,\"d\":\"%s\"}",
		ufa_evlen ? "," : "", type, level.time - ufa_t0, src, tgt, amount, detail ? detail : "");
	if (ufa_evlen + (int)strlen(line) >= (int)sizeof(ufa_ev) - 2) return;
	UFA_Cat(ufa_ev, sizeof(ufa_ev), line);
	ufa_evlen = strlen(ufa_ev);
}

/* ---- hooks called from stock code ---- */
void UFA_OnDamage(gentity_t *targ, gentity_t *attacker, int take, int mod) {
	int a, t;
	if (!ufa_enable.integer || ufa_agent < 0) return;
	a = attacker ? attacker->s.number : -1;
	t = targ ? targ->s.number : -1;
	if (a == ufa_agent && t != ufa_agent) {
		UFA_Event("damage_dealt", a, t, take, va("mod%i", mod));
		if (targ && targ->client) UFA_Event("hit", a, t, take, va("mod%i", mod));
	}
	if (t == ufa_agent) UFA_Event("damage_taken", a, t, take, va("mod%i", mod));
}

void UFA_OnDeath(gentity_t *self, gentity_t *attacker, int mod) {
	int a, s;
	if (!ufa_enable.integer || ufa_agent < 0) return;
	a = attacker ? attacker->s.number : -1;
	s = self ? self->s.number : -1;
	if (a == ufa_agent && s != ufa_agent) UFA_Event("kill", a, s, 1, va("mod%i", mod));
	if (s == ufa_agent) UFA_Event("death", a, s, 1, va("mod%i", mod));
}

void UFA_OnFire(gentity_t *ent) {
	if (!UFA_IsAgent(ent)) return;
	UFA_Event("weapon_fired", ent->s.number, -1, 1, va("w%i", ent->s.weapon));
}

void UFA_OnPickup(gentity_t *item, gentity_t *other) {
	if (!UFA_IsAgent(other)) return;
	UFA_Event("pickup", other->s.number, item->s.number, 1, item->item ? item->item->classname : "");
}

void UFA_OnSpawn(gentity_t *ent) {
	if (!UFA_IsAgent(ent)) return;
	a_yaw = ent->client->ps.viewangles[YAW];
	a_pitch = ent->client->ps.viewangles[PITCH];
	UFA_Event("respawn", ent->s.number, ent->s.number, 0, "");
}

/* A reset must not depend on where the previous episode ended: the stock spawn choice avoids the
 * client's old origin, so before the first state of an episode the avoid point is the world origin. */
float *UFA_SpawnAvoid(float *origin) {
	if (ufa_enable.integer && !ufa_started) return vec3_origin;
	return origin;
}

/* After a restart the bot scheduler's first elapsed time is the absolute server time, which grows
 * from episode to episode and feeds the bots' think time. Make it one frame. Stock value when off. */
int UFA_FirstBotTime(int time) {
	return ufa_enable.integer ? time - 66 : 0;
}

/* map_restart keeps botlib's level item table (what was taken and when) from the last episode, so
 * bots would start with different goals. Rebuild it. */
void UFA_BotRestart(int restart) {
	if (ufa_enable.integer && restart) trap_BotInitLevelItems();
}

/* ---- agent control ---- */
static void UFA_FindAgent(void) {
	int i;
	char name[MAX_NETNAME];
	ufa_agent = -1;
	for (i = 0; i < level.maxclients; i++) {
		gclient_t *cl = &level.clients[i];
		if (cl->pers.connected != CON_CONNECTED) continue;
		if (!(g_entities[i].r.svFlags & SVF_BOT)) continue;
		Q_strncpyz(name, cl->pers.netname, sizeof(name));
		Q_CleanStr(name);
		if (!Q_stricmp(name, UFA_AGENT_NAME)) {
			ufa_agent = i;
			if (ufa_agentnum.integer != i) trap_Cvar_Set("ufa_agentnum", va("%i", i));
			return;
		}
	}
}

int UFA_IsAgentClient(int client) {
	return ufa_enable.integer && client == ufa_agent && client >= 0;
}

static int UFA_NextWeapon(playerState_t *ps, int cur) {
	int i, w;
	for (i = 1; i < WP_NUM_WEAPONS; i++) {
		w = (cur + i) % WP_NUM_WEAPONS;
		if (w == WP_NONE) continue;
		if (!(ps->stats[STAT_WEAPONS] & (1 << w))) continue;
		if (ps->ammo[w] == 0) continue;
		return w;
	}
	return cur;
}

/* Build the agent's usercmd for this server frame (replaces BotUpdateInput). */
void UFA_AgentUsercmd(int client, usercmd_t *uc, int time) {
	gclient_t *cl = &level.clients[client];
	playerState_t *ps = &cl->ps;
	int alive = ps->stats[STAT_HEALTH] > 0 && ps->pm_type != PM_DEAD;
	memset(uc, 0, sizeof(*uc));
	uc->serverTime = time;
	if (!ufa_started) {
		a_yaw = ps->viewangles[YAW];
		a_pitch = ps->viewangles[PITCH];
	}
	uc->angles[YAW] = ANGLE2SHORT(a_yaw) - ps->delta_angles[YAW];
	uc->angles[PITCH] = ANGLE2SHORT(a_pitch) - ps->delta_angles[PITCH];
	uc->angles[ROLL] = 0 - ps->delta_angles[ROLL];
	if (a_move == 1) uc->forwardmove = 127;
	else if (a_move == 2) uc->forwardmove = -127;
	else if (a_move == 3) uc->rightmove = -127;
	else if (a_move == 4) uc->rightmove = 127;
	if (a_jump) uc->upmove = 127;
	else if (a_crouch) uc->upmove = -127;
	if (a_fire) uc->buttons |= BUTTON_ATTACK;
	if (a_use) uc->buttons |= BUTTON_USE_HOLDABLE;
	if (!alive) {
		/* automatic respawn: press attack once the respawn delay is over */
		if (level.time > cl->respawnTime) uc->buttons |= BUTTON_ATTACK;
	}
	if (a_weapon <= WP_NONE || !(ps->stats[STAT_WEAPONS] & (1 << a_weapon))) a_weapon = ps->weapon;
	if (a_nextw && !a_nextw_done) {
		a_weapon = UFA_NextWeapon(ps, ps->weapon);
		a_nextw_done = 1;
	}
	uc->weapon = a_weapon;
}

/* ---- spectator camera for the local client ---- */
static void UFA_Camera(void) {
	int i;
	for (i = 0; i < level.maxclients; i++) {
		gclient_t *cl = &level.clients[i];
		gentity_t *ent = &g_entities[i];
		if (cl->pers.connected != CON_CONNECTED) continue;
		if (ent->r.svFlags & SVF_BOT) continue;
		if (cl->sess.sessionTeam != TEAM_SPECTATOR) {
			SetTeam(ent, "spectator");
			continue;
		}
		if (ufa_agent >= 0 && (cl->sess.spectatorState != SPECTATOR_FOLLOW || cl->sess.spectatorClient != ufa_agent)) {
			cl->sess.spectatorState = SPECTATOR_FOLLOW;
			cl->sess.spectatorClient = ufa_agent;
		}
	}
}

/* ---- state output ---- */
static void UFA_Vec(char *b, int size, const char *key, const vec3_t v) {
	UFA_Cat(b, size, va("\"%s\":[%.3f,%.3f,%.3f]", key, v[0], v[1], v[2]));
}

static int UFA_Los(gentity_t *from, gentity_t *to) {
	trace_t tr;
	vec3_t eye, tgt;
	VectorCopy(from->client->ps.origin, eye);
	eye[2] += from->client->ps.viewheight;
	VectorCopy(to->r.currentOrigin, tgt);
	if (to->client) tgt[2] += to->client->ps.viewheight > 0 ? to->client->ps.viewheight : 0;
	trap_Trace(&tr, eye, NULL, NULL, tgt, from->s.number, CONTENTS_SOLID);
	return tr.fraction >= 1.0f || tr.entityNum == to->s.number;
}

static void UFA_WriteState(void) {
	fileHandle_t f;
	gclient_t *cl = &level.clients[ufa_agent];
	gentity_t *ag = &g_entities[ufa_agent];
	playerState_t *ps = &cl->ps;
	char *b = ufa_buf;
	int size = sizeof(ufa_buf);
	int i, first = 1;
	int alive = ps->stats[STAT_HEALTH] > 0 && ps->pm_type != PM_DEAD;
	char info[MAX_INFO_STRING];
	char mapname[64];

	trap_GetServerinfo(info, sizeof(info));
	Q_strncpyz(mapname, Info_ValueForKey(info, "mapname"), sizeof(mapname));

	ufa_nstate++;
	b[0] = 0;
	UFA_Cat(b, size, va("{\"n\":%i,\"ack\":%i,\"k\":%i,\"lt\":%i,\"abs_lt\":%i,\"map\":\"%s\",\"agent\":%i,",
		ufa_nstate, ufa_seq, ufa_k, level.time - ufa_t0, level.time, mapname, ufa_agent));
	UFA_Cat(b, size, va("\"tf\":%i,\"tw\":%i,", ufa_tf, ufa_tw));
	UFA_Cat(b, size, va("\"inter\":%i,\"self\":{", level.intermissiontime ? 1 : 0));
	UFA_Vec(b, size, "pos", ps->origin); UFA_Cat(b, size, ",");
	UFA_Vec(b, size, "vel", ps->velocity); UFA_Cat(b, size, ",");
	UFA_Vec(b, size, "ang", ps->viewangles); UFA_Cat(b, size, ",");
	UFA_Cat(b, size, va("\"vh\":%i,\"hp\":%i,\"hpmax\":%i,\"armor\":%i,\"weapon\":%i,\"ammo\":%i,"
		"\"alive\":%i,\"duck\":%i,\"weapons\":%i,\"score\":%i,\"pmtype\":%i,\"ground\":%i},",
		ps->viewheight, ps->stats[STAT_HEALTH], ps->stats[STAT_MAX_HEALTH], ps->stats[STAT_ARMOR],
		ps->weapon, ps->ammo[ps->weapon], alive, (ps->pm_flags & PMF_DUCKED) ? 1 : 0,
		ps->stats[STAT_WEAPONS], ps->persistant[PERS_SCORE], ps->pm_type,
		ps->groundEntityNum != ENTITYNUM_NONE ? 1 : 0));
	UFA_Cat(b, size, "\"actors\":[");
	for (i = 0; i < level.maxclients; i++) {
		gclient_t *oc = &level.clients[i];
		gentity_t *oe = &g_entities[i];
		char name[MAX_NETNAME];
		int oalive;
		if (i == ufa_agent) continue;
		if (oc->pers.connected != CON_CONNECTED) continue;
		if (oc->sess.sessionTeam == TEAM_SPECTATOR) continue;
		oalive = oc->ps.stats[STAT_HEALTH] > 0 && oc->ps.pm_type != PM_DEAD;
		Q_strncpyz(name, oc->pers.netname, sizeof(name));
		Q_CleanStr(name);
		UFA_Cat(b, size, va("%s{\"id\":%i,\"name\":\"%s\",\"bot\":%i,\"team\":%i,", first ? "" : ",",
			i, name, (oe->r.svFlags & SVF_BOT) ? 1 : 0, oc->sess.sessionTeam));
		UFA_Vec(b, size, "pos", oc->ps.origin);
		UFA_Cat(b, size, va(",\"hp\":%i,\"alive\":%i,\"los\":%i}", oc->ps.stats[STAT_HEALTH], oalive,
			(alive && oalive) ? UFA_Los(ag, oe) : 0));
		first = 0;
	}
	UFA_Cat(b, size, "],\"ev\":[");
	UFA_Cat(b, size, ufa_ev);
	UFA_Cat(b, size, "]}\n@@END\n");
	ufa_ev[0] = 0;
	ufa_evlen = 0;

	trap_FS_FOpenFile("ufa/state.json", &f, FS_WRITE);
	if (f) {
		trap_FS_Write(b, strlen(b), f);
		trap_FS_FCloseFile(f);
	}
}

static int UFA_ParseInt(char **p) {
	int sign = 1, v = 0;
	while (**p == ' ' || **p == '\t' || **p == '\n' || **p == '\r') (*p)++;
	if (**p == '-') { sign = -1; (*p)++; }
	while (**p >= '0' && **p <= '9') { v = v * 10 + (**p - '0'); (*p)++; }
	return sign * v;
}

/* returns 1 when a new action was read into the out array */
static int UFA_ReadAct(int *out) {
	fileHandle_t f;
	char buf[256];
	char *p;
	int len, i;
	len = trap_FS_FOpenFile("ufa/act.txt", &f, FS_READ);
	if (!f) return 0;
	if (len <= 0 || len >= (int)sizeof(buf)) { trap_FS_FCloseFile(f); return 0; }
	trap_FS_Read(buf, len, f);
	trap_FS_FCloseFile(f);
	buf[len] = 0;
	if (!strchr(buf, 'E')) return 0;
	p = buf;
	for (i = 0; i < 11; i++) out[i] = UFA_ParseInt(&p);
	return out[0] > ufa_seq;
}

static void UFA_ApplyAct(int *a, playerState_t *ps) {
	float dyaw = 0, dpitch = 0;
	int turn = a[3], pitch = a[4];
	a_move = a[2];
	if (turn == 1) dyaw = 9.2f; else if (turn == 2) dyaw = -9.2f;
	else if (turn == 3) dyaw = 27.5f; else if (turn == 4) dyaw = -27.5f;
	if (pitch == 1) dpitch = -9.2f; else if (pitch == 2) dpitch = 9.2f;  /* Q3 pitch is positive down */
	a_yaw = AngleNormalize360(ps->viewangles[YAW] + dyaw);
	a_pitch = AngleNormalize180(ps->viewangles[PITCH]) + dpitch;
	if (a_pitch > 85.0f) a_pitch = 85.0f;
	if (a_pitch < -85.0f) a_pitch = -85.0f;
	a_fire = a[5]; a_jump = a[6]; a_crouch = a[7]; a_use = a[8]; a_nextw = a[9];
	a_nextw_done = 0;
}

static void UFA_AddBots(void) {
	int i, n = ufa_nbots.integer;
	int sk = ufa_skill.integer;
	if (sk < 1) sk = 1;
	if (sk > 5) sk = 5;
	trap_SendConsoleCommand(EXEC_APPEND, va("addbot artemis 4 free 0 %s\n", UFA_AGENT_NAME));
	for (i = 0; i < n && i < 8; i++) {
		trap_SendConsoleCommand(EXEC_APPEND, va("addbot %s %i free %i\n", ufa_botnames[i], sk, 200 * (i + 1)));
	}
}

/* bots other than the agent that are in the game and alive */
static int UFA_BotsIn(void) {
	int i, n = 0;
	for (i = 0; i < level.maxclients; i++) {
		gclient_t *c = &level.clients[i];
		if (i == ufa_agent || c->pers.connected != CON_CONNECTED) continue;
		if (!(g_entities[i].r.svFlags & SVF_BOT) || c->sess.sessionTeam == TEAM_SPECTATOR) continue;
		if (c->ps.stats[STAT_HEALTH] > 0) n++;
	}
	return n;
}

/* Called at the end of G_RunFrame. */
void UFA_Frame(void) {
	int act[11];
	int start;
	gclient_t *cl;
	if (!ufa_enable.integer) return;
	if (!ufa_botsadded && level.time - level.startTime > 1000) {
		ufa_botsadded = 1;
		UFA_AddBots();
	}
	UFA_FindAgent();
	UFA_Camera();
	if (ufa_restarting == 2) {
		ufa_restarting = 1;
		return;
	}
	if (ufa_restarting == 1) {
		ufa_restarting = 3;
		if (ufa_fullreset.integer) {
			char info[MAX_INFO_STRING];
			int i;
			trap_GetServerinfo(info, sizeof(info));
			/* this engine does not carry bots over a map load, so drop them and let UFA_Init
			 * add them again in the same order as at launch */
			for (i = 0; i < level.maxclients; i++) {
				if (level.clients[i].pers.connected != CON_DISCONNECTED && (g_entities[i].r.svFlags & SVF_BOT))
					trap_DropClient(i, "reset");
			}
			trap_Cvar_Set("ufa_agentnum", "-1");
			/* devmap keeps sv_cheats, and so fixedtime */
			trap_SendConsoleCommand(EXEC_APPEND, va("devmap %s\n", Info_ValueForKey(info, "mapname")));
		} else {
			trap_SendConsoleCommand(EXEC_APPEND, "map_restart 0\n");
		}
		return;
	}
	if (ufa_agent < 0 || ufa_restarting) return;
	cl = &level.clients[ufa_agent];
	if (!ufa_started) {
		if (cl->ps.stats[STAT_HEALTH] <= 0 || cl->sess.sessionTeam == TEAM_SPECTATOR) return;
		if (UFA_BotsIn() < ufa_nbots.integer) return;
		/* map_restart runs settle frames of 100 ms outside the fixed step, and reconnects clients
		 * after them, so the episode starts once those are behind it */
		if (level.time - level.startTime < 1000) return;
		ufa_started = 1;
		ufa_t0 = level.time;
		ufa_k = 0;
		ufa_fc = 0;
		a_yaw = cl->ps.viewangles[YAW];
		a_pitch = cl->ps.viewangles[PITCH];
		UFA_Event("round_start", ufa_agent, -1, 0, "");
	}
	if (ufa_fc++ % (ufa_frames.integer > 0 ? ufa_frames.integer : 1)) return;
	start = trap_Milliseconds();
	ufa_tf = start - ufa_resumed;
	UFA_WriteState();
	while (!UFA_ReadAct(act)) {
		if (trap_Milliseconds() - start > ufa_timeout.integer) {
			/* relay gone: keep the world running with a no-op */
			act[0] = ufa_seq; act[1] = 0; act[2] = act[3] = act[4] = act[5] = 0;
			act[6] = act[7] = act[8] = act[9] = 0;
			break;
		}
	}
	ufa_resumed = trap_Milliseconds();
	ufa_tw = ufa_resumed - start;
	ufa_seq = act[0];
	if (act[1] == 1) {
		trap_Cvar_Set("ufa_lastseq", va("%i", ufa_seq));
		trap_Cvar_Set("ufa_seed", va("%i", act[10]));
		/* The engine replays each client's last usercmd through the restart. Run one frame of
		 * neutral commands first, so the old episode's inputs cannot move a body in the new one. */
		a_move = a_fire = a_jump = a_crouch = a_use = a_nextw = 0;
		trap_Cvar_Set("bot_pause", "1");
		ufa_restarting = 2;
		return;
	}
	UFA_ApplyAct(act, &cl->ps);
	ufa_k++;
}
