/*
 * UFA T1 hook for Digital Paint: Paintball 2. Compiled into the WORKING COPY of the engine only,
 * under -DUFA_HOOK, and active only when the environment variable UFA_HOOK_PORT is set.
 *
 * It replaces the free running main loop by a lockstep loop that speaks a line protocol on a
 * loopback TCP socket. The client side of the engine (a listen server plus its local client)
 * sends the agent's usercmd through the ordinary client to server path, so the agent is a normal
 * player of the closed game module. State is read from the server side edicts.
 *
 * Requests, one per line:
 *   reset <seed> <map> <bots> <team>
 *   step <move> <turn> <pitch> <fire> <jump> <crouch> <reload> <use> <next_weapon>
 *   cmd <console text>        (development only)
 *   render                    (draw one frame into the X window)
 *   quit
 * Replies are one JSON object per line.
 */
#ifdef UFA_HOOK

#define _GNU_SOURCE 1
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <math.h>
#include <time.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <errno.h>
#include <sys/time.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <netdb.h>

#include "../server/server.h"
#include "../bots/bot_importexport.h"

#define MS_NUM 400          /* 133.333 ms per control step = 400/3 */
#define MS_DEN 3
#define FRAMES_PER_STEP 8

int ufa_active = 0;         /* set before Qcommon_Init when the port variable exists */
int ufa_norender = 0;
int ufa_vtime = 1000;       /* the virtual millisecond clock */

static int  sock_fd = -1;
static long long frame_acc = 0;
static int  step_no = 0;
static int  frame_no = 0;
static char outbuf[1 << 17];
static struct { int move, turn, pitch, fire, jump, crouch, reload, use, next; } act;
static const float TURN[5] = { 0.0f, 9.2f, -9.2f, 27.5f, -27.5f };   /* left is positive yaw */
static const float PITCH_STEP = 9.2f;

static bot_import_t *bot = NULL;
static void *game_lib = NULL;

void *ufa_real_T_Damage = NULL, *ufa_real_fire = NULL, *ufa_real_Killed = NULL;

/* ------------------------------------------------------------------- event queue */
#define MAX_EV 128
#define EV_LEN 260
static char ev_q[MAX_EV][EV_LEN];
static int  ev_n = 0;
static int  ev_lost = 0;

static int ent_id (edict_t *e)
{
	int n;
	if (!e || !ge || !ge->edicts)
		return -1;
	n = NUM_FOR_EDICT(e);
	if (n >= 1 && n <= (int)maxclients->value)
		return n - 1;       /* 0 is the agent, the others are bots */
	return -2 - n;          /* world or a non player entity */
}

static int ent_alive (edict_t *e);

/* An eliminated player is not removed. The game moves the body to a jail room, where it can walk
 * and shoot without effect, until it is revived. The engine state cannot tell this from play, so
 * the jail flag follows the game's own kill and respawn events. */
#define MAX_UFA_CLIENTS 64
static char jailed[MAX_UFA_CLIENTS];
static int round_started = 0;

static void ev_add (const char *type, int src, int tgt, double amount, const char *detail)
{
	if (ev_n >= MAX_EV) { ev_lost++; return; }
	Com_sprintf(ev_q[ev_n++], EV_LEN, "{\"t\":\"%s\",\"src\":%d,\"tgt\":%d,\"amt\":%.2f,\"det\":\"%s\"}",
	            type, src, tgt, amount, detail ? detail : "");
}

/* Interposed game functions. The executable exports these names, so the closed game module's PLT
 * resolves to them. Each trampoline records and then jumps to the real function with the stack
 * untouched. */
void UFA_OnDamage (void *ret, edict_t *targ, edict_t *inflictor, edict_t *attacker, float *dir,
                   float *point, float *normal, int damage, int knockback, int dflags, int mod)
{
	char d[120];
	int ta = bot && bot->GetTeam && attacker && attacker->client ? bot->GetTeam(attacker) : -1;
	int tt = bot && bot->GetTeam && targ && targ->client ? bot->GetTeam(targ) : -1;
	int ti = inflictor && inflictor->owner ? ent_id(inflictor->owner) : -9;
	(void)ret;
	Com_sprintf(d, sizeof(d), "dmg=%d mod=%d ateam=%d tteam=%d inf=%d infowner=%d ajail=%d tjail=%d", damage, mod,
	            ta, tt, ent_id(inflictor), ti, ent_id(attacker) >= 0 ? jailed[ent_id(attacker)] : 0,
	            ent_id(targ) >= 0 ? jailed[ent_id(targ)] : 0);
	ev_add("raw_damage", ent_id(attacker), ent_id(targ), damage, d);
}

void UFA_OnFire (void *ret, edict_t *self)
{
	(void)ret;
	ev_add("raw_fire", ent_id(self), -1, 1, "");
}

void UFA_OnKilled (void *ret, edict_t *targ, edict_t *inflictor, edict_t *attacker, int damage)
{
	char d[64];
	(void)ret;
	Com_sprintf(d, sizeof(d), "dmg=%d", damage);
	ev_add("raw_killed", ent_id(attacker), ent_id(targ), damage, d);
}

__asm__(
	".text\n"
	".globl T_Damage\n.type T_Damage,@function\nT_Damage:\n"
	"  call UFA_OnDamage\n  jmp *ufa_real_T_Damage\n"
	".globl fire_paintball\n.type fire_paintball,@function\nfire_paintball:\n"
	"  call UFA_OnFire\n  jmp *ufa_real_fire\n"
	".globl Killed\n.type Killed,@function\nKilled:\n"
	"  call UFA_OnKilled\n  jmp *ufa_real_Killed\n"
);

void UFA_GameLoaded (void *lib)
{
	game_lib = lib;
	ufa_real_T_Damage = dlsym(lib, "T_Damage");
	ufa_real_fire = dlsym(lib, "fire_paintball");
	ufa_real_Killed = dlsym(lib, "Killed");
	if (ufa_active)
		printf("UFA: game loaded T_Damage=%p fire=%p Killed=%p\n", ufa_real_T_Damage, ufa_real_fire,
		       ufa_real_Killed);
}

/* called by the rebuilt bot library */
void UFA_SetBotImport (void *import)
{
	bot = (bot_import_t *)import;
}

void UFA_BotEvent (int event, edict_t *ent, void *data1, void *data2)
{
	char d[48];
	switch (event)
	{
	case EVENT_KILL:
		/* victim, inflictor, killer */
		Com_sprintf(d, sizeof(d), "ateam=%d tteam=%d",
		            bot && data2 && ((edict_t *)data2)->client ? bot->GetTeam((edict_t *)data2) : -1,
		            bot && ent && ent->client ? bot->GetTeam(ent) : -1);
		ev_add("raw_kill", ent_id((edict_t *)data2), ent_id(ent), 1, d);
		if (ent_id(ent) >= 0)
			jailed[ent_id(ent)] = 1;
		break;
	case EVENT_SUICIDE:   ev_add("raw_suicide", ent_id(ent), ent_id(ent), 1, ""); break;
	case EVENT_GRAB:      ev_add("objective", ent_id(ent), -1, 1, "flag_grab"); break;
	case EVENT_CAP:       ev_add("objective", ent_id(ent), -1, 1, "flag_capture"); break;
	case EVENT_DROPFLAG:  ev_add("objective", ent_id(ent), -1, 1, "flag_drop"); break;
	case EVENT_ROUNDSTART:
		memset(jailed, 0, sizeof(jailed));
		round_started = 1;
		ev_add("round_start", -1, -1, 0, "");
		break;
	case EVENT_ROUNDOVER: ev_add("round_end", -1, -1, 0, ""); break;
	case EVENT_RESPAWN:
		if (ent_id(ent) >= 0)
			jailed[ent_id(ent)] = 0;
		ev_add("respawn", ent_id(ent), ent_id(ent), 0, "");
		break;
	case EVENT_FFIRE:     ev_add("raw_ffire", ent_id(ent), -1, 1, ""); break;
	case EVENT_JOIN:      ev_add("raw_join", ent_id(ent), -1, 0, ""); break;
	default:
		Com_sprintf(d, sizeof(d), "event=%d", event);
		ev_add("raw_other", ent_id(ent), -1, 0, d);
	}
}

/* ------------------------------------------------------------------- virtual clock */
static time_t base_epoch = 1000000000;

int gettimeofday (struct timeval *tv, void *tz)
{
	static int (*real)(struct timeval *, void *) = NULL;
	if (ufa_active)
	{
		tv->tv_sec = base_epoch + ufa_vtime / 1000;
		tv->tv_usec = (ufa_vtime % 1000) * 1000;
		return 0;
	}
	if (!real)
		real = dlsym(RTLD_NEXT, "gettimeofday");
	return real(tv, tz);
}

time_t time (time_t *t)
{
	static time_t (*real)(time_t *) = NULL;
	time_t v;
	if (ufa_active)
	{
		v = base_epoch + ufa_vtime / 1000;
		if (t) *t = v;
		return v;
	}
	if (!real)
		real = dlsym(RTLD_NEXT, "time");
	return real(t);
}

/* ------------------------------------------------------------------- offline guard
 * The study runs offline. Name lookups fail and every packet or connection that leaves loopback
 * is refused here, whatever part of the engine or of the closed game module asks for it. */
static int blocked = 0;
static void blocked_note (const char *what)
{
	blocked++;
	if (blocked <= 20)
		printf("UFA: blocked outbound %s\n", what);
}

struct hostent *gethostbyname (const char *name)
{
	static struct hostent *(*real)(const char *) = NULL;
	if (ufa_active)
	{
		blocked_note(name ? name : "gethostbyname");
		return NULL;
	}
	if (!real)
		real = dlsym(RTLD_NEXT, "gethostbyname");
	return real(name);
}

static int is_remote (const struct sockaddr *a)
{
	const struct sockaddr_in *in = (const struct sockaddr_in *)a;
	if (!a || a->sa_family != AF_INET)
		return 0;
	return (ntohl(in->sin_addr.s_addr) >> 24) != 127;
}

int connect (int fd, const struct sockaddr *a, socklen_t len)
{
	static int (*real)(int, const struct sockaddr *, socklen_t) = NULL;
	if (ufa_active && is_remote(a))
	{
		blocked_note("connect");
		errno = ENETUNREACH;
		return -1;
	}
	if (!real)
		real = dlsym(RTLD_NEXT, "connect");
	return real(fd, a, len);
}

ssize_t sendto (int fd, const void *b, size_t n, int fl, const struct sockaddr *a, socklen_t len)
{
	static ssize_t (*real)(int, const void *, size_t, int, const struct sockaddr *, socklen_t) = NULL;
	if (ufa_active && is_remote(a))
	{
		blocked_note("sendto");
		return (ssize_t)n;
	}
	if (!real)
		real = dlsym(RTLD_NEXT, "sendto");
	return real(fd, b, n, fl, a, len);
}

/* ------------------------------------------------------------------- input */
int ufa_have_action = 0, ufa_forward = 0, ufa_side = 0, ufa_up = 0, ufa_buttons = 0;
extern void UFA_AddView (float dyaw, float dpitch);
extern void UFA_ClearView (void);
extern int  UFA_ClsState (void);
extern int  UFA_ClActive (void);
extern void UFA_DrawFrame (void);
extern int  curtime;

static void set_action (void)
{
	ufa_forward = act.move == 1 ? 400 : act.move == 2 ? -400 : 0;
	ufa_side = act.move == 3 ? -400 : act.move == 4 ? 400 : 0;
	ufa_up = act.jump ? 400 : act.crouch ? -400 : 0;
	ufa_buttons = (act.fire ? BUTTON_ATTACK : 0) | (act.use ? BUTTON_USE : 0);
	ufa_have_action = 1;
}

/* ------------------------------------------------------------------- loop helpers */
static void one_frame (void)
{
	/* the frame durations add up to exactly 400/3 ms per step, on average */
	long long target = ((long long)(frame_no + 1) * MS_NUM) / (MS_DEN * FRAMES_PER_STEP);
	int ms = (int)(target - frame_acc);
	frame_acc = target;
	frame_no++;
	ufa_vtime += ms;
	curtime = ufa_vtime;
	Qcommon_Frame(ms);
}

static edict_t *agent_ent (void)
{
	if (!ge || !ge->edicts || sv.state != ss_game)
		return NULL;
	return EDICT_NUM(1);
}

static int ent_alive (edict_t *e)
{
	if (!e || !e->inuse || !e->client)
		return 0;
	if (ent_id(e) >= 0 && jailed[ent_id(e)])
		return 0;
	if (bot && bot->CanInteract)
		return bot->CanInteract(e) ? 1 : 0;
	return e->client->ps.pmove.pm_type == PM_NORMAL;
}

static int los_to (edict_t *self, edict_t *other)
{
	vec3_t eye, tgt;
	trace_t tr;
	VectorAdd(self->s.origin, self->client->ps.viewoffset, eye);
	VectorCopy(other->s.origin, tgt);
	tgt[2] += other->client ? other->client->ps.viewoffset[2] : 22.0f;
	tr = SV_Trace(eye, NULL, NULL, tgt, self, CONTENTS_SOLID | CONTENTS_WINDOW);
	return tr.fraction >= 1.0f || tr.ent == other;
}

static int out_len;
#define OUT(...) (out_len += snprintf(outbuf + out_len, sizeof(outbuf) - out_len, __VA_ARGS__))

static void json_str (const char *s)
{
	OUT("\"");
	for (; s && *s; s++)
		if ((unsigned char)*s >= 32 && (unsigned char)*s < 127 && *s != '"' && *s != '\\')
			OUT("%c", *s);
	OUT("\"");
}

static void write_state (void)
{
	edict_t *me = agent_ent();
	int i, mc = (int)maxclients->value;

	out_len = 0;
	OUT("{\"ok\":1,\"step\":%d,\"vt\":%d,\"cls\":%d,\"sv\":%d,\"ingame\":%d", step_no, ufa_vtime,
	    UFA_ClsState(), (int)sv.state, me && me->inuse && me->client ? 1 : 0);
	OUT(",\"map\":");
	json_str(sv.name);
	OUT(",\"lvl\":%d,\"svrt\":%d,\"svt\":%d,\"htk\":%.0f", sv.framenum, svs.realtime, sv.time,
	    Cvar_VariableValue("g_hitstokill"));
	if (me && me->inuse && me->client)
	{
		gclient_t *c = me->client;
		OUT(",\"pos\":[%.3f,%.3f,%.3f]", me->s.origin[0], me->s.origin[1], me->s.origin[2]);
		OUT(",\"vel\":[%.3f,%.3f,%.3f]", c->ps.pmove.velocity[0] * 0.125, c->ps.pmove.velocity[1] * 0.125,
		    c->ps.pmove.velocity[2] * 0.125);
		OUT(",\"ang\":[%.3f,%.3f]", c->ps.viewangles[PITCH], c->ps.viewangles[YAW]);
		OUT(",\"voff\":%.2f,\"fov\":%.2f,\"pmt\":%d,\"pmf\":%d", c->ps.viewoffset[2], c->ps.fov,
		    (int)c->ps.pmove.pm_type, (int)c->ps.pmove.pm_flags);
		OUT(",\"alive\":%d,\"jail\":%d,\"team\":%d", ent_alive(me), (int)jailed[0], bot && bot->GetTeam ? bot->GetTeam(me) : -1);
		OUT(",\"gun\":");
		json_str(c->ps.gunindex > 0 ? sv.configstrings[CS_MODELS + c->ps.gunindex] : "");
		OUT(",\"solid\":%d,\"st\":[", (int)me->solid);
		for (i = 0; i < 32; i++)
			OUT("%s%d", i ? "," : "", (int)c->ps.stats[i]);
		OUT("]");
		OUT(",\"mins\":%.1f,\"maxs\":%.1f", me->mins[2], me->maxs[2]);
	}
	OUT(",\"actors\":[");
	{
		int first = 1;
		for (i = 2; me && i <= mc; i++)
		{
			edict_t *e = EDICT_NUM(i);
			int alive, enemy, team;
			if (!e->inuse || !e->client)
				continue;
			alive = ent_alive(e);
			team = bot && bot->GetTeam ? bot->GetTeam(e) : -1;
			enemy = (bot && bot->IsEnemy && me->inuse) ? (bot->IsEnemy(me, e) ? 1 : 0) : -1;
			OUT("%s{\"id\":%d,\"name\":", first ? "" : ",", i - 1);
			json_str(bot && bot->GetClientName ? bot->GetClientName(e) : "");
			OUT(",\"team\":%d,\"pos\":[%.3f,%.3f,%.3f],\"alive\":%d,\"enemy\":%d,\"los\":%d,\"pmt\":%d}", team,
			    e->s.origin[0], e->s.origin[1], e->s.origin[2], alive, enemy,
			    (alive && me->inuse && me->client) ? los_to(me, e) : 0, (int)e->client->ps.pmove.pm_type);
			first = 0;
		}
	}
	OUT("],\"ev\":[");
	for (i = 0; i < ev_n; i++)
		OUT("%s%s", i ? "," : "", ev_q[i]);
	OUT("],\"lost\":%d,\"blocked\":%d}\n", ev_lost, blocked);
	ev_n = 0;
	ev_lost = 0;
}

static void send_out (void)
{
	int off = 0;
	while (off < out_len)
	{
		int n = send(sock_fd, outbuf + off, out_len - off, 0);
		if (n <= 0)
			exit(0);
		off += n;
	}
}

static void send_err (const char *msg)
{
	out_len = 0;
	OUT("{\"ok\":0,\"error\":");
	json_str(msg);
	OUT("}\n");
	send_out();
}

/* ------------------------------------------------------------------- commands */
static void do_step (const char *args)
{
	int i;
	memset(&act, 0, sizeof(act));
	sscanf(args, "%d %d %d %d %d %d %d %d %d", &act.move, &act.turn, &act.pitch, &act.fire, &act.jump,
	       &act.crouch, &act.reload, &act.use, &act.next);
	set_action();
	UFA_AddView(act.turn >= 1 && act.turn <= 4 ? TURN[act.turn] : 0.0f,
	            act.pitch == 1 ? -PITCH_STEP : act.pitch == 2 ? PITCH_STEP : 0.0f);

	if (act.next)
		Cbuf_AddText("weapnext\n");

	for (i = 0; i < FRAMES_PER_STEP; i++)
		one_frame();
	step_no++;
	write_state();
	send_out();
}

static void seed_all (unsigned int seed)
{
	srand(seed);
	srand48(seed);
}

static int run_until_ingame (int max_frames)
{
	int i;
	for (i = 0; i < max_frames; i++)
	{
		edict_t *me;
		one_frame();
		me = agent_ent();
		if (UFA_ClActive() && svs.clients && svs.clients[0].state == cs_spawned && me && me->inuse
		    && me->client)
			return 1;
	}
	return 0;
}

/* A new episode is a new process image. The closed game module keeps teams, scores and spawn order
 * across a map change, never unloads the bot library, and an in-process reload moves the modules
 * to other addresses, and each of these changed the episode. execv keeps the pid and this socket,
 * and the personality set by setarch, so the episode starts from exactly the state of a launch. */
static char **saved_argv = NULL;
static int reset_used = 0;

static void reexec (const char *args)
{
	char fdtxt[16];
	int fl = fcntl(sock_fd, F_GETFD);
	fcntl(sock_fd, F_SETFD, fl & ~FD_CLOEXEC);
	Com_sprintf(fdtxt, sizeof(fdtxt), "%d", sock_fd);
	setenv("UFA_HOOK_FD", fdtxt, 1);
	setenv("UFA_HOOK_RESET", args, 1);
	fflush(stdout);
	execv("/proc/self/exe", saved_argv);
	send_err("execv failed");
	exit(4);
}

static void do_reset (const char *args)
{
	unsigned int seed = 1;
	char mapname[64] = "midnight";
	int bots = 3, team = 1, i, ok;
	char buf[128];

	if (reset_used)
		reexec(args);
	reset_used = 1;
	sscanf(args, "%u %63s %d %d", &seed, mapname, &bots, &team);
	ufa_have_action = 0;
	memset(&act, 0, sizeof(act));
	memset(jailed, 0, sizeof(jailed));
	seed_all(seed);
	UFA_ClearView();
	Com_sprintf(buf, sizeof(buf), "map %s\n", mapname);
	Cbuf_AddText(buf);
	ok = run_until_ingame(4000);
	if (!ok)
	{
		send_err("map did not reach the in-game state");
		return;
	}
	/* same RNG state and same clock phase at the same logical point of every episode */
	seed_all(seed);
	UFA_ClearView();

	for (i = 0; i < 40; i++)
		one_frame();
	(void)team;   /* the shipped autojoin places the agent; the team is read back every step */
	for (i = 0; i < bots; i++)
	{
		Com_sprintf(buf, sizeof(buf), "sv addbot ufabot%d\n", i + 1);
		Cbuf_AddText(buf);
	}
	/* the shipped warm up (about 28 game seconds) ends with the game's own round start */
	round_started = 0;
	for (i = 0; i < 3200 && !round_started; i++)
		one_frame();
	for (i = 0; i < 2400 && !ent_alive(agent_ent()); i++)
		one_frame();
	memset(jailed, 0, sizeof(jailed));
	seed_all(seed);
	frame_no = (frame_no + 7) / 8 * 8;     /* step phase */
	frame_acc = ((long long)frame_no * MS_NUM) / (MS_DEN * FRAMES_PER_STEP);
	step_no = 0;
	ev_n = 0;
	set_action();
	write_state();
	send_out();
}

static void do_render (void)
{
	ufa_norender = 0;
	UFA_DrawFrame();
	UFA_DrawFrame();
	ufa_norender = 1;
	out_len = 0;
	OUT("{\"ok\":1}\n");
	send_out();
}

void UFA_Main (char **argv)
{
	int srv, one = 1, port = atoi(getenv("UFA_HOOK_PORT"));
	struct sockaddr_in a;
	static char line[1024];
	int have = 0;

	ufa_norender = 1;
	saved_argv = argv;
	if (getenv("UFA_HOOK_FD"))
	{
		char pending[256];
		sock_fd = atoi(getenv("UFA_HOOK_FD"));
		Q_strncpyz(pending, getenv("UFA_HOOK_RESET"), sizeof(pending));
		unsetenv("UFA_HOOK_FD");
		unsetenv("UFA_HOOK_RESET");
		do_reset(pending);
		goto serve;
	}
	srv = socket(AF_INET, SOCK_STREAM, 0);
	setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	memset(&a, 0, sizeof(a));
	a.sin_family = AF_INET;
	a.sin_port = htons(port);
	a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
	if (bind(srv, (struct sockaddr *)&a, sizeof(a)) < 0 || listen(srv, 1) < 0)
	{
		printf("UFA: bind failed: %s\n", strerror(errno));
		exit(3);
	}
	printf("UFA: listening on %d\n", port);
	fflush(stdout);
	sock_fd = accept(srv, NULL, NULL);
	close(srv);
	setsockopt(sock_fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));

serve:
	for (;;)
	{
		char *nl;
		int n = recv(sock_fd, line + have, sizeof(line) - 1 - have, 0);
		if (n <= 0)
			exit(0);
		have += n;
		line[have] = 0;
		while ((nl = strchr(line, '\n')) != NULL)
		{
			int used = nl - line + 1;
			*nl = 0;
			if (!strncmp(line, "step ", 5))
				do_step(line + 5);
			else if (!strncmp(line, "reset ", 6))
				do_reset(line + 6);
			else if (!strncmp(line, "cmd ", 4))
			{
				int i;
				Cbuf_AddText(line + 4);
				Cbuf_AddText("\n");
				for (i = 0; i < 8; i++)
					one_frame();
				write_state();
				send_out();
			}
			else if (!strcmp(line, "render"))
				do_render();
			else if (!strcmp(line, "quit"))
				exit(0);
			else
				send_err("unknown request");
			memmove(line, line + used, have - used + 1);
			have -= used;
		}
	}
}

#endif /* UFA_HOOK */
