/*
 * UFA T1 hook for KTX (QuakeWorld game module). Compiled only with -DUFA_HOOK and armed only
 * when the environment variable UFA_PORT is set. Disarmed, every entry point is a no-op.
 *
 * The agent is a KTX bot client: the server runs it through the same SV_RunCmd and PM_PlayerMove
 * as a human's usercmd, but its command comes from this hook instead of the frogbot brain.
 *
 * One control step is 10 server frames of 1/75 s. At the first bot frame of each step the hook
 * sends one JSON observation and blocks until an action line arrives, so game time only advances
 * under the adapter's control.
 *
 * Action line (a compact JSON array, 9 numbers):
 *   [forward, side, dyaw_deg, dpitch_deg_up, fire, jump, impulse, pace, quit]
 */
#ifdef UFA_HOOK

#include "g_local.h"
#include "fb_globals.h"

#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#define UFA_FRAMES 10
#define UFA_MAXEV 256
#define UFA_MINPITCH -70.0f /* sv_minpitch, Quake sign (up is negative) */
#define UFA_MAXPITCH 80.0f

extern void FrogbotsAddbot(int skill_level, const char *specificteam, qbool error_messages);
extern char *death_type(deathType_t dt);

typedef struct
{
	const char *type;
	int tick;
	char src[12], tgt[12];
	float amount;
	char detail[64];
} ufa_ev_t;

static struct
{
	int armed, fd, listener, bots, skill, frames, tick, fi, ready, pace, first_obs, auto_respawn;
	float t0, yaw, pitch;
	float a_dyaw, a_dpitch;
	int a_fwd, a_side, a_fire, a_jump, a_imp;
	gedict_t *agent;
	int prev_alive;
	ufa_ev_t ev[UFA_MAXEV];
	int nev;
	char rbuf[512];
	int rlen;
	char out[1 << 16];
} U;

/* ---------------------------------------------------------------- init and socket */

void ufa_init(void)
{
	const char *p = getenv("UFA_PORT");
	struct sockaddr_in a;
	int one = 1;

	if (U.armed || !p || !*p)
	{
		return;
	}
	memset(&U, 0, sizeof(U));
	U.armed = 1;
	U.bots = getenv("UFA_BOTS") ? atoi(getenv("UFA_BOTS")) : 3;
	U.skill = getenv("UFA_SKILL") ? atoi(getenv("UFA_SKILL")) : 5;
	/* Opt-in diagnostic only: the hook presses jump for the dead agent. Off by default (shipped respawn). */
	U.auto_respawn = getenv("UFA_AUTO_RESPAWN") ? atoi(getenv("UFA_AUTO_RESPAWN")) : 0;
	U.listener = socket(AF_INET, SOCK_STREAM, 0);
	setsockopt(U.listener, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	memset(&a, 0, sizeof(a));
	a.sin_family = AF_INET;
	a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
	a.sin_port = htons((unsigned short)atoi(p));
	if (bind(U.listener, (struct sockaddr *)&a, sizeof(a)) || listen(U.listener, 1))
	{
		perror("ufa bind");
		_exit(3);
	}
}

static void ufa_accept(void)
{
	int one = 1;

	if (U.fd > 0)
	{
		return;
	}
	U.fd = accept(U.listener, NULL, NULL);
	if (U.fd < 0)
	{
		_exit(4);
	}
	setsockopt(U.fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
}

static void ufa_send(const char *s, int n)
{
	while (n > 0)
	{
		int w = (int)write(U.fd, s, n);

		if (w <= 0)
		{
			_exit(0); /* the adapter went away */
		}
		s += w;
		n -= w;
	}
}

static void ufa_readline(char *line, int cap)
{
	for (;;)
	{
		char *nl = memchr(U.rbuf, '\n', U.rlen);
		int r;

		if (nl)
		{
			int n = (int)(nl - U.rbuf);

			if (n >= cap)
			{
				n = cap - 1;
			}
			memcpy(line, U.rbuf, n);
			line[n] = 0;
			U.rlen -= (int)(nl - U.rbuf) + 1;
			memmove(U.rbuf, nl + 1, U.rlen);
			return;
		}
		r = (int)read(U.fd, U.rbuf + U.rlen, sizeof(U.rbuf) - U.rlen);
		if (r <= 0)
		{
			_exit(0);
		}
		U.rlen += r;
	}
}

/* ---------------------------------------------------------------- events */

static void ufa_ev(const char *type, const char *src, const char *tgt, float amount, const char *detail)
{
	ufa_ev_t *e;

	if (U.nev >= UFA_MAXEV)
	{
		return;
	}
	e = &U.ev[U.nev++];
	e->type = type;
	e->tick = U.tick;
	strlcpy(e->src, src, sizeof(e->src));
	strlcpy(e->tgt, tgt, sizeof(e->tgt));
	e->amount = amount;
	strlcpy(e->detail, detail, sizeof(e->detail));
}

static const char *ufa_id(gedict_t *e)
{
	static char b[4][12];
	static int k;
	char *s = b[k = (k + 1) & 3];

	if (e && e == U.agent)
	{
		return "agent";
	}
	if (e && e->ct == ctPlayer)
	{
		snprintf(s, sizeof(b[0]), "p%d", NUM_FOR_EDICT(e));
		return s;
	}
	return "world";
}

/* The real attacker of a damage or a kill: a player, or nobody (world, lava, slime, a trap). */
static const char *ufa_kind(gedict_t *targ, gedict_t *attacker)
{
	if (attacker == targ)
	{
		return "self";
	}
	if (attacker && attacker->ct == ctPlayer)
	{
		return "player";
	}
	return "hazard";
}

void ufa_on_damage(gedict_t *targ, gedict_t *attacker, float take, float save)
{
	char d[64];

	if (!U.armed || !U.agent || take + save <= 0)
	{
		return;
	}
	snprintf(d, sizeof(d), "%s:%s:take=%d:save=%d", ufa_kind(targ, attacker),
				death_type(targ->deathtype), (int)take, (int)save);
	if (targ == U.agent)
	{
		ufa_ev("damage_taken", ufa_id(attacker), "agent", take + save, d);
	}
	else if (attacker == U.agent && targ->ct == ctPlayer)
	{
		ufa_ev("hit", "agent", ufa_id(targ), take + save, d);
		ufa_ev("damage_dealt", "agent", ufa_id(targ), take + save, d);
	}
}

void ufa_on_killed(gedict_t *targ, gedict_t *attacker)
{
	char d[64];

	if (!U.armed || !U.agent)
	{
		return;
	}
	snprintf(d, sizeof(d), "%s:%s", ufa_kind(targ, attacker), death_type(targ->deathtype));
	if (targ == U.agent)
	{
		ufa_ev("death", ufa_id(attacker), "agent", 0, d);
	}
	else if (attacker == U.agent && targ->ct == ctPlayer)
	{
		ufa_ev("kill", "agent", ufa_id(targ), 0, d);
	}
}

static const char *ufa_weapon(int w)
{
	switch (w)
	{
		case IT_AXE: return "axe";
		case IT_SHOTGUN: return "shotgun";
		case IT_SUPER_SHOTGUN: return "super_shotgun";
		case IT_NAILGUN: return "nailgun";
		case IT_SUPER_NAILGUN: return "super_nailgun";
		case IT_GRENADE_LAUNCHER: return "grenade_launcher";
		case IT_ROCKET_LAUNCHER: return "rocket_launcher";
		case IT_LIGHTNING: return "lightning";
		case IT_HOOK: return "hook";
		default: return "none";
	}
}

void ufa_on_fired(gedict_t *shooter)
{
	if (U.armed && shooter == U.agent)
	{
		ufa_ev("weapon_fired", "agent", "", 1, ufa_weapon((int)shooter->s.v.weapon));
	}
}

void ufa_on_pickup(gedict_t *toucher, gedict_t *item)
{
	if (U.armed && toucher == U.agent)
	{
		ufa_ev("pickup", "agent", "", 0, item->classname ? item->classname : "item");
	}
}

/* ---------------------------------------------------------------- line of sight */

static int ufa_los(gedict_t *a, gedict_t *b)
{
	traceline(a->s.v.origin[0], a->s.v.origin[1], a->s.v.origin[2] + a->s.v.view_ofs[2],
				b->s.v.origin[0], b->s.v.origin[1], b->s.v.origin[2] + 22, true, a);
	return g_globalvars.trace_fraction >= 1.0f;
}

/* ---------------------------------------------------------------- observation */

static int ufa_alive(gedict_t *p)
{
	return p->s.v.deadflag == DEAD_NO && p->s.v.health > 0;
}

static void ufa_send_obs(int done, const char *reason)
{
	char *o = U.out;
	int cap = sizeof(U.out), n = 0, i, first = 1;
	gedict_t *a = U.agent, *p;
	int alive = ufa_alive(a);

#define P(...) n += snprintf(o + n, cap - n, __VA_ARGS__)
	P("{\"tick\":%d,\"t\":%.6f,\"done\":%d,\"reason\":\"%s\",\"map\":\"%s\",\"name\":\"%s\",", U.tick,
		g_globalvars.time - U.t0, done, reason, mapname, a->netname);
	P("\"s\":{\"pos\":[%.3f,%.3f,%.3f],\"vel\":[%.3f,%.3f,%.3f],\"yaw\":%.4f,\"pitch\":%.4f,"
		"\"hp\":%.1f,\"hpmax\":%.1f,\"armor\":%.1f,\"armortype\":%.2f,\"weapon\":\"%s\",\"ammo\":%d,"
		"\"shells\":%d,\"nails\":%d,\"rockets\":%d,\"cells\":%d,\"items\":%d,\"frags\":%d,"
		"\"alive\":%d,\"eye\":%.1f,\"ground\":%d,\"water\":%d},",
		a->s.v.origin[0], a->s.v.origin[1], a->s.v.origin[2],
		a->s.v.velocity[0], a->s.v.velocity[1], a->s.v.velocity[2],
		a->s.v.v_angle[1], a->s.v.v_angle[0], a->s.v.health, a->s.v.max_health,
		a->s.v.armorvalue, a->s.v.armortype, ufa_weapon((int)a->s.v.weapon),
		(int)a->s.v.currentammo, (int)a->s.v.ammo_shells, (int)a->s.v.ammo_nails,
		(int)a->s.v.ammo_rockets, (int)a->s.v.ammo_cells, (int)a->s.v.items, (int)a->s.v.frags,
		alive, a->s.v.view_ofs[2], ((int)a->s.v.flags & FL_ONGROUND) ? 1 : 0,
		(int)a->s.v.waterlevel);
	P("\"actors\":[");
	for (p = world; (p = find_plr(p));)
	{
		if (p == a)
		{
			continue;
		}
		P("%s{\"id\":\"p%d\",\"pos\":[%.3f,%.3f,%.3f],\"hp\":%.1f,\"alive\":%d,\"los\":%d,"
			"\"frags\":%d}", first ? "" : ",", NUM_FOR_EDICT(p),
			p->s.v.origin[0], p->s.v.origin[1], p->s.v.origin[2], p->s.v.health, ufa_alive(p),
			(alive && ufa_alive(p)) ? ufa_los(a, p) : 0, (int)p->s.v.frags);
		first = 0;
	}
	P("],\"events\":[");
	for (i = 0; i < U.nev; i++)
	{
		ufa_ev_t *e = &U.ev[i];

		P("%s{\"type\":\"%s\",\"tick\":%d,\"source\":\"%s\",\"target\":\"%s\",\"amount\":%.1f,"
			"\"detail\":\"%s\"}", i ? "," : "", e->type, e->tick, e->src, e->tgt, e->amount,
			e->detail);
	}
	P("]}\n");
#undef P
	U.nev = 0;
	ufa_send(o, n);
}

/* ---------------------------------------------------------------- the step loop */

static void ufa_setup(void)
{
	gedict_t *oself = self, *p;
	int players = 0;

	U.frames++;
	if (U.frames > 6000)
	{
		fprintf(stderr, "ufa: setup never finished\n");
		_exit(5);
	}
	self = world;
	/* The frogbot code loads the map's marker file at its 20th frame. The agent is added first. */
	if (U.frames >= 30 && (U.frames % 5) == 0 && U.first_obs <= U.bots)
	{
		FrogbotsAddbot(U.skill, "", false);
		U.first_obs++;
	}
	self = oself;
	for (p = world; (p = find_plr(p));)
	{
		players++;
		if (!U.agent && p->isBot)
		{
			U.agent = p; /* the first bot to join */
		}
	}
	if (U.agent && players == U.bots + 1 && match_in_progress == 2 && ufa_alive(U.agent))
	{
		U.ready = 1;
		U.t0 = g_globalvars.time;
		U.yaw = U.agent->s.v.v_angle[1];
		U.pitch = U.agent->s.v.v_angle[0];
		U.prev_alive = 1;
		U.nev = 0;
		U.tick = 0;
		U.fi = 0;
	}
}

/* Called at the start of each bot frame, before the frogbots think. */
void ufa_boundary(void)
{
	char line[256];
	float v[9];
	int done;

	if (!U.armed)
	{
		return;
	}
	if (!U.ready)
	{
		ufa_setup();
		if (!U.ready)
		{
			return;
		}
		ufa_accept();
	}
	if (U.pace)
	{
		usleep(13333);
	}
	if (U.fi != 0)
	{
		return;
	}
	done = (intermission_running || match_over) ? 1 : 0;
	ufa_send_obs(done, done ? "match_end" : "");
	ufa_readline(line, sizeof(line));
	memset(v, 0, sizeof(v));
	sscanf(line, "[%f,%f,%f,%f,%f,%f,%f,%f,%f", &v[0], &v[1], &v[2], &v[3], &v[4], &v[5], &v[6],
			&v[7], &v[8]);
	if (v[8] != 0)
	{
		_exit(0);
	}
	U.a_fwd = (int)v[0];
	U.a_side = (int)v[1];
	U.a_dyaw = v[2];
	U.a_dpitch = v[3];
	U.a_fire = (int)v[4];
	U.a_jump = (int)v[5];
	U.a_imp = (int)v[6];
	U.pace = (int)v[7];
}

int ufa_is_agent(gedict_t *p)
{
	return U.armed && p == U.agent;
}

/* One frame of the agent's usercmd, sent through the engine's own bot command path. */
void ufa_agent_cmd(gedict_t *p)
{
	int fi = U.fi;
	int msec = U.ready ? ((fi + 1) * 40 / 3 - fi * 40 / 3) : 13; /* 133.33 ms over 10 frames */
	int buttons = 0, fwd = 0, side = 0, imp = 0;

	p->fb.last_cmd_sent = g_globalvars.time;
	if (p->s.v.fixangle)
	{
		/* A teleport or a spawn sets the view; PF2_SetBotCMD takes it and clears the flag. */
		U.yaw = p->s.v.angles[1];
		U.pitch = p->s.v.angles[0] * -3;
	}
	else if (U.ready)
	{
		U.yaw += U.a_dyaw / UFA_FRAMES;
		U.pitch -= U.a_dpitch / UFA_FRAMES;
		if (U.pitch < UFA_MINPITCH)
		{
			U.pitch = UFA_MINPITCH;
		}
		if (U.pitch > UFA_MAXPITCH)
		{
			U.pitch = UFA_MAXPITCH;
		}
		if (U.yaw > 180)
		{
			U.yaw -= 360;
		}
		else if (U.yaw <= -180)
		{
			U.yaw += 360;
		}
	}
	if (ISDEAD(p) && U.auto_respawn)
	{
		/* Opt-in diagnostic: press jump on alternate frames once the body may respawn. */
		buttons = (p->s.v.deadflag == DEAD_RESPAWNABLE && (framecount & 1)) ? 2 : 0;
	}
	else if (ISDEAD(p))
	{
		/* Shipped respawn: the policy's own fire and jump buttons reach PlayerDeathThink, which waits
		   for every button released and then a fresh press, or respawns by itself after 5 s. */
		buttons = U.ready ? ((U.a_fire ? 1 : 0) | (U.a_jump ? 2 : 0)) : 0;
	}
	else if (U.ready)
	{
		fwd = U.a_fwd;
		side = U.a_side;
		buttons = (U.a_fire ? 1 : 0) | (U.a_jump ? 2 : 0);
		imp = (fi == 0) ? U.a_imp : 0;
	}
	trap_SetBotCMD(NUM_FOR_EDICT(p), msec, U.pitch, U.yaw, 0, fwd, side, 0, buttons, imp);
}

/* Called at the end of each bot frame. */
void ufa_end_frame(void)
{
	if (U.armed && U.ready)
	{
		int alive = ufa_alive(U.agent);

		if (alive && !U.prev_alive)
		{
			ufa_ev("respawn", "agent", "", 0, "derived_each_frame");
		}
		U.prev_alive = alive;
		U.tick++;
		U.fi = (U.fi + 1) % UFA_FRAMES;
	}
}

#endif /* UFA_HOOK */
