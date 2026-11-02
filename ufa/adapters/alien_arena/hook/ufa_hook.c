/*
 * ufa_hook.c: Universal FPS Adapter hook for Alien Arena (CRX). Compiled into the
 * game module by an #include at the end of game/g_main.c (see apply.py).
 *
 * INERT unless the environment variable UFA_PORT is set: ufa.armed stays false,
 * every entry point returns at once and no socket is opened.
 *
 * When armed it listens on 127.0.0.1:UFA_PORT, blocks the server frame between
 * control steps, drives one ACE bot slot from the line protocol, virtualises the
 * game's Sys_Milliseconds and answers with one JSON line of authoritative state.
 *
 *   -> "ACT <fwd> <side> <jump 1, crouch -1, else 0> <dyaw> <dpitch> <fire> <nextweapon>"
 *   -> "ITEMS"   no step, the item entity list
 *   -> "QUIT"
 *   <- one JSON line
 */
#include <errno.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>

static struct {
	int armed, init, conn, ticks_left, want_reply;
	long step;
	edict_t *agent;
	int fwd, side, updown, fire, wnext;
	float dyaw, dpitch;
	int k;			/* ticks in this control step */
	int shots_seen;
	int hits, dmg_out, dmg_in, dmg_self, dmg_world, d_kills, d_deaths, d_pickups;
	int last_victim, killer, last_mod, last_attacker;
	char pick[256];
	char rbuf[1024];
	int rlen;
} ufa;

static char ufa_out[1 << 17];

static int UFA_VirtualMs(void)
{
	/* game time, so antilag and attack stamps do not read the wall clock */
	return (int)(level.framenum * 1000.0 * FRAMETIME);
}

static void UFA_Die(const char *why)
{
	fprintf(stderr, "ufa_hook: %s (%s)\n", why, strerror(errno));
	fflush(NULL);
	_exit(3);
}

static void UFA_SendAll(const char *s, size_t n)
{
	while (n > 0) {
		ssize_t w = send(ufa.conn, s, n, 0);
		if (w <= 0) {
			if (w < 0 && errno == EINTR) continue;
			_exit(0);	/* controller went away */
		}
		s += w; n -= (size_t)w;
	}
}

static int UFA_ReadLine(char *line, int cap)
{
	for (;;) {
		char *nl = memchr(ufa.rbuf, '\n', ufa.rlen);
		if (nl) {
			int n = (int)(nl - ufa.rbuf);
			int used = n + 1;
			if (n >= cap) n = cap - 1;
			memcpy(line, ufa.rbuf, n);
			line[n] = 0;
			memmove(ufa.rbuf, ufa.rbuf + used, ufa.rlen - used);
			ufa.rlen -= used;
			return 1;
		}
		{
			ssize_t r = recv(ufa.conn, ufa.rbuf + ufa.rlen, sizeof(ufa.rbuf) - ufa.rlen, 0);
			if (r <= 0) {
				if (r < 0 && errno == EINTR) continue;
				_exit(0);
			}
			ufa.rlen += (int)r;
		}
	}
}

static int UFA_ShotsTotal(edict_t *e)
{
	int i, s = 0;
	for (i = 0; i < 9; i++) s += e->client->resp.weapon_shots[i];
	return s;
}

#define UFA_P(...) do { o += snprintf(ufa_out + o, sizeof(ufa_out) - o, __VA_ARGS__); } while (0)

static void UFA_JsonEsc(int *po, const char *s)
{
	int o = *po;
	for (; s && *s && o < (int)sizeof(ufa_out) - 8; s++) {
		unsigned char c = (unsigned char)*s;
		if (c == '"' || c == '\\' || c < 32 || c > 126) continue;
		ufa_out[o++] = c;
	}
	ufa_out[o] = 0;
	*po = o;
}

static void UFA_SendState(void)
{
	int o = 0, i;
	edict_t *a = ufa.agent;
	gclient_t *cl = a ? a->client : NULL;
	int spawned = cl && a->inuse && a->solid != SOLID_NOT && a->health > 0 && !a->deadflag;
	int shots = 0;

	UFA_P("{\"f\":%d,\"t\":%.3f,\"inter\":%d,\"cn\":%d,\"spawned\":%d",
		level.framenum, level.framenum * 1000.0 * FRAMETIME, level.intermissiontime > 0,
		a ? (int)(a - g_edicts) : 0, spawned);
	if (cl) {
		int ai = ArmorIndex(a);
		shots = UFA_ShotsTotal(a) - ufa.shots_seen;
		ufa.shots_seen += shots;
		UFA_P(",\"alive\":%d,\"pos\":[%.3f,%.3f,%.3f],\"vel\":[%.3f,%.3f,%.3f],\"ang\":[%.3f,%.3f]",
			a->health > 0 && !a->deadflag,
			a->s.origin[0], a->s.origin[1], a->s.origin[2],
			a->velocity[0], a->velocity[1], a->velocity[2],
			cl->ps.viewangles[YAW], cl->ps.viewangles[PITCH]);
		UFA_P(",\"hp\":%d,\"hpmax\":%d,\"armor\":%d,\"ammo\":%d,\"ammo_ok\":%d",
			a->health, cl->pers.max_health, ai ? cl->pers.inventory[ai] : 0,
			cl->ammo_index ? cl->pers.inventory[cl->ammo_index] : 0, cl->ammo_index != 0);
		UFA_P(",\"ducked\":%d,\"vh\":%d,\"fov\":%.2f,\"ground\":%d,\"score\":%d,\"weapon\":\"",
			(cl->ps.pmove.pm_flags & PMF_DUCKED) != 0, a->viewheight, cl->ps.fov,
			a->groundentity != NULL, cl->resp.score);
		UFA_JsonEsc(&o, cl->pers.weapon ? cl->pers.weapon->classname : "");
		UFA_P("\"");
	}
	UFA_P(",\"shots\":%d,\"hits\":%d,\"dmg_out\":%d,\"dmg_in\":%d,\"dmg_self\":%d,\"dmg_world\":%d,"
		"\"d_kills\":%d,\"d_deaths\":%d,\"d_pick\":%d,\"victim\":%d,\"killer\":%d,\"mod\":%d,\"attacker\":%d,\"pick\":\"",
		shots, ufa.hits, ufa.dmg_out, ufa.dmg_in, ufa.dmg_self, ufa.dmg_world,
		ufa.d_kills, ufa.d_deaths, ufa.d_pickups, ufa.last_victim, ufa.killer, ufa.last_mod, ufa.last_attacker);
	UFA_JsonEsc(&o, ufa.pick);
	UFA_P("\",\"p\":[");
	{
		int first = 1;
		for (i = 1; i <= game.maxclients; i++) {
			edict_t *e = &g_edicts[i];
			if (e == a || !e->inuse || !e->client || !e->client->pers.connected || !e->is_bot)
				continue;
			UFA_P("%s{\"cn\":%d,\"name\":\"", first ? "" : ",", i);
			UFA_JsonEsc(&o, e->client->pers.netname);
			UFA_P("\",\"team\":%d,\"pos\":[%.3f,%.3f,%.3f],\"hp\":%d,\"alive\":%d,\"los\":%d,\"score\":%d}",
				e->dmteam, e->s.origin[0], e->s.origin[1], e->s.origin[2], e->health,
				e->health > 0 && !e->deadflag && e->solid != SOLID_NOT,
				(cl && e->solid != SOLID_NOT) ? (visible(a, e) ? 1 : 0) : 0, e->client->resp.score);
			first = 0;
		}
	}
	UFA_P("]}\n");
	UFA_SendAll(ufa_out, o);
	ufa.hits = ufa.dmg_out = ufa.dmg_in = ufa.dmg_self = ufa.dmg_world = 0;
	ufa.d_kills = ufa.d_deaths = ufa.d_pickups = 0;
	ufa.pick[0] = 0;
}

static void UFA_SendItems(void)
{
	int o = 0, i, first = 1;
	UFA_P("{\"items\":[");
	for (i = game.maxclients + 1; i < globals.num_edicts; i++) {
		edict_t *e = &g_edicts[i];
		if (!e->inuse || !e->item || o > (int)sizeof(ufa_out) - 512) continue;
		UFA_P("%s{\"c\":\"", first ? "" : ",");
		UFA_JsonEsc(&o, e->classname);
		UFA_P("\",\"pos\":[%.1f,%.1f,%.1f]}", e->s.origin[0], e->s.origin[1], e->s.origin[2]);
		first = 0;
	}
	UFA_P("]}\n");
	UFA_SendAll(ufa_out, o);
}

static void UFA_Listen(void)
{
	int srv, yes = 1;
	struct sockaddr_in sa;
	srv = socket(AF_INET, SOCK_STREAM, 0);
	if (srv < 0) UFA_Die("socket");
	setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
	memset(&sa, 0, sizeof(sa));
	sa.sin_family = AF_INET;
	sa.sin_port = htons((unsigned short)atoi(getenv("UFA_PORT")));
	sa.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
	if (bind(srv, (struct sockaddr *)&sa, sizeof(sa)) < 0) UFA_Die("bind");
	if (listen(srv, 1) < 0) UFA_Die("listen");
	ufa.conn = accept(srv, NULL, NULL);
	if (ufa.conn < 0) UFA_Die("accept");
	close(srv);
	setsockopt(ufa.conn, IPPROTO_TCP, TCP_NODELAY, &yes, sizeof(yes));
}

static void UFA_SpawnAll(void)
{
	const char *names = getenv("UFA_BOTS");
	char buf[512], *t, *save = NULL;
	char skin[] = "martianenforcer/default", me[] = "ufa_agent";
	if (!ACESP_SpawnBot(me, skin, NULL))
		UFA_Die("agent slot refused");
	ufa.agent = ACESP_FindBot(me);
	if (!ufa.agent) UFA_Die("agent not found");
	if (!names) return;
	strncpy(buf, names, sizeof(buf) - 1);
	buf[sizeof(buf) - 1] = 0;
	for (t = strtok_r(buf, ",", &save); t; t = strtok_r(NULL, ",", &save))
		ACESP_SpawnBot(t, skin, NULL);
}

/* Top of G_RunFrame. Blocks between control steps. */
void UFA_FrameBegin(void)
{
	char line[256];
	if (!ufa.init) {
		ufa.init = 1;
		if (!getenv("UFA_PORT")) return;
		ufa.armed = 1;
		gi.Sys_Milliseconds = UFA_VirtualMs;
		UFA_Listen();
		srand((unsigned)atoi(getenv("UFA_SEED") ? getenv("UFA_SEED") : "1"));
		UFA_SpawnAll();
	}
	if (!ufa.armed) return;
	if (ufa.ticks_left > 0) { ufa.ticks_left--; return; }
	if (ufa.want_reply) { UFA_SendState(); ufa.want_reply = 0; }
	for (;;) {
		int f, s, u, fi, w; float dy, dp;
		UFA_ReadLine(line, sizeof(line));
		if (!strncmp(line, "ITEMS", 5)) { UFA_SendItems(); continue; }
		if (!strncmp(line, "QUIT", 4)) { fflush(NULL); _exit(0); }
		if (sscanf(line, "ACT %d %d %d %f %f %d %d", &f, &s, &u, &dy, &dp, &fi, &w) == 7) {
			double tr = 1.0 / FRAMETIME;
			long t0 = (long)(ufa.step * tr * 2.0 / 15.0 + 1e-6);
			long t1 = (long)((ufa.step + 1) * tr * 2.0 / 15.0 + 1e-6);
			ufa.step++;
			ufa.k = (int)(t1 - t0);
			ufa.fwd = f; ufa.side = s; ufa.updown = u; ufa.fire = fi; ufa.wnext = w;
			ufa.dyaw = dy / ufa.k; ufa.dpitch = dp / ufa.k;
			ufa.ticks_left = ufa.k - 1;
			ufa.want_reply = 1;
			return;
		}
		UFA_SendAll("{\"error\":\"bad line\"}\n", 21);
	}
}

/* Top of ACEAI_Think. Returns 1 when the agent's slot was driven here. */
int UFA_AgentThink(edict_t *self)
{
	usercmd_t uc;
	gclient_t *cl;
	float y, p;
	if (!ufa.armed || self != ufa.agent) return 0;
	cl = self->client;
	VectorCopy(cl->ps.viewangles, self->s.angles);
	VectorSet(cl->ps.pmove.delta_angles, 0, 0, 0);
	memset(&uc, 0, sizeof(uc));
	self->enemy = NULL;
	self->movetarget = NULL;
	if (self->deadflag) {		/* same forced respawn as every ACE bot */
		cl->buttons = 0;
		uc.buttons = BUTTON_ATTACK;
		ClientThink(self, &uc);
		self->nextthink = level.time + FRAMETIME;
		return 1;
	}
	if (level.time > cl->spawnprotecttime + g_spawnprotect->integer)
		cl->spawnprotected = false;
	if (ufa.wnext) { ufa.wnext = 0; Cmd_WeapNext_f(self); }
	y = self->s.angles[YAW] + ufa.dyaw;
	p = self->s.angles[PITCH];
	if (p > 180.0f) p -= 360.0f;
	p += ufa.dpitch;
	if (p > 89.0f) p = 89.0f;
	if (p < -89.0f) p = -89.0f;
	self->s.angles[YAW] = y;
	self->s.angles[PITCH] = p;
	uc.forwardmove = (short)ufa.fwd;
	uc.sidemove = (short)ufa.side;
	/* a jump is released on the step's last tick, so two jump steps in a row both jump */
	if (ufa.updown > 0) uc.upmove = (ufa.ticks_left > 0) ? 400 : 0;
	else if (ufa.updown < 0) uc.upmove = -400;
	if (ufa.fire) uc.buttons = BUTTON_ATTACK | BUTTON_ANY;
	uc.msec = 1000 * FRAMETIME;
	cl->ping = 0;
	uc.angles[PITCH] = ANGLE2SHORT(self->s.angles[PITCH]);
	uc.angles[YAW] = ANGLE2SHORT(self->s.angles[YAW]);
	uc.angles[ROLL] = ANGLE2SHORT(self->s.angles[ROLL]);
	ClientThink(self, &uc);
	self->nextthink = level.time + FRAMETIME;
	return 1;
}

/* In T_Damage, after armour and team checks. take is health removed. */
void UFA_OnDamage(edict_t *targ, edict_t *attacker, int take, int mod)
{
	if (!ufa.armed || !ufa.agent) return;
	if (targ == ufa.agent) {
		ufa.last_attacker = attacker ? (int)(attacker - g_edicts) : 0;
		ufa.last_mod = mod;
		if (attacker == ufa.agent) ufa.dmg_self += take;
		else if (!attacker || !attacker->client) ufa.dmg_world += take;
		else ufa.dmg_in += take;
	} else if (attacker == ufa.agent && targ->client) {
		ufa.hits++;
		ufa.dmg_out += take;
		ufa.last_mod = mod;
	}
}

/* Top of player_die. */
void UFA_OnDie(edict_t *self, edict_t *attacker)
{
	if (!ufa.armed || !ufa.agent || self->deadflag) return;
	if (self == ufa.agent) {
		ufa.d_deaths++;
		ufa.killer = attacker ? (int)(attacker - g_edicts) : 0;
		ufa.last_mod = meansOfDeath & ~MOD_FRIENDLY_FIRE;
	} else if (attacker == ufa.agent && self->client) {
		ufa.d_kills++;
		ufa.last_victim = (int)(self - g_edicts);
		ufa.last_mod = meansOfDeath & ~MOD_FRIENDLY_FIRE;
	}
}

/* In Touch_Item when an item was taken. */
void UFA_OnPickup(edict_t *item, edict_t *other)
{
	if (!ufa.armed || other != ufa.agent) return;
	ufa.d_pickups++;
	if (strlen(ufa.pick) + strlen(item->classname) + 2 < sizeof(ufa.pick)) {
		if (ufa.pick[0]) strcat(ufa.pick, " ");
		strcat(ufa.pick, item->classname);
	}
}

/* Before the frame is sent. Only with a human client attached, used for the screenshot: the
 * spectator's player state is overwritten with the agent's, so the real client renders the
 * agent's own first person view. No client is attached during measurement. */
void UFA_FrameEnd(void)
{
	int i;
	edict_t *a = ufa.agent;
	if (!ufa.armed || !a) return;
	for (i = 1; i <= game.maxclients; i++) {
		edict_t *e = &g_edicts[i];
		player_state_t *to, *from;
		if (e->is_bot || !e->inuse || !e->client || !e->client->pers.connected) continue;
		to = &e->client->ps;
		from = &a->client->ps;
		*to = *from;
		to->pmove.pm_type = PM_FREEZE;
		for (int j = 0; j < 3; j++) to->pmove.origin[j] = (short)(a->s.origin[j] * 8.0f);
		to->viewoffset[2] = a->viewheight;
		a->svflags |= SVF_NOCLIENT;
	}
}
