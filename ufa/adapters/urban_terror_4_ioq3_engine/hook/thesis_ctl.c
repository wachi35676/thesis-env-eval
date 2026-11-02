/*
 * thesis_ctl.c -- UFA lockstep control hook for the Urban Terror 4.3 ENGINE.
 *
 * Written for the UFA adapter (uid R52793). The game logic of Urban Terror is the
 * closed qagame.qvm, so unlike the OpenArena and ET: Legacy hooks this one lives
 * entirely in the GPL engine (ioq3-for-UrbanTerror-4). The QVM is loaded unchanged.
 *
 * SCOPE: adds NO gameplay. It (a) opens a loopback TCP control port, (b) steps the
 * server only when a line arrives, (c) gives one client slot usercmds through the
 * stock SV_ClientThink path a network client uses, (d) reads authoritative state
 * from the shared playerState_t and traces with the engine's own SV_Trace, (e) taps
 * the game's own log text at the G_FS_WRITE syscall, (f) virtualises the clocks the
 * QVM can read (G_MILLISECONDS, G_REAL_TIME) and pins the GAME_INIT random seed.
 *
 * Everything is inert unless the cvar thesis_port is nonzero.
 *
 * Wire, one line each way:
 *   -> ACT fwd right up dyaw dpitch buttons weapon     one control step
 *   -> CMD console text                                one no-op step
 *   -> CC client command text                          one no-op step, agent command
 *   -> QUIT
 *   <- one JSON state line
 */

#include "server.h"

#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <errno.h>
#include <stdio.h>

#define TB_RXBUF  4096
#define TB_TXBUF  (1 << 17)
#define TB_LOGBUF (1 << 15)
#define TB_NRAYS  9
#define TB_RAYLEN 512.0f
#define TB_NEV    128
#define TB_DEAD   3             /* PM_DEAD in the stock pmtype_t */
#define TB_STAT_HP 6            /* health percent in the QVM stats layout, found by measurement */

static int   tb_checked = 0, tb_enabled = 0;
static int   tb_listener = -1, tb_conn = -1;
static int   tb_agent = -1, tb_spawned = 0, tb_joined = 0;
/* The closed module forces sv_fps 20, so a frame is 50 ms and 133.3 ms is not a whole
 * number of frames. thesis_kticks 0 runs frames 2, 3, 3, which is exactly 400 ms per 3
 * steps. A positive thesis_kticks is a constant frame count. tb_acc is in thirds of a ms. */
static int   tb_kticks = 0, tb_steps = 0, tb_frames = 3, tb_acc = 0;
static int   tb_t0 = 0;
static char  tb_rx[TB_RXBUF];
static int   tb_rxlen = 0;
static char  tb_tx[TB_TXBUF];
static char  tb_log[TB_LOGBUF];
static int   tb_loglen = 0;
static int   tb_seq = 0;
static int   tb_evcount[TB_NEV];
static float tb_yaw0, tb_pitch0;
static int   tb_pitch_off = 0, tb_last_pitch = 0, tb_have_last = 0;

static const float tb_ray_yaw[TB_NRAYS] =
{ -90.f, -60.f, -35.f, -15.f, 0.f, 15.f, 35.f, 60.f, 90.f };

static struct {
	int   fwd, rgt, up, buttons, weapon;
	float dyaw, dpitch;
} tb_act;

int ThesisCtl_Enabled(void)
{
	if (!tb_checked) {
		tb_checked = 1;
		tb_enabled = Cvar_VariableIntegerValue("thesis_port") > 0 ? 1 : 0;
	}
	return tb_enabled;
}

/* GAME_INIT seed; also pins libc rand(), which botlib and the engine share */
int ThesisCtl_Seed(int fallback)
{
	int s = Cvar_VariableIntegerValue("thesis_seed");

	if (!ThesisCtl_Enabled() || s <= 0) {
		return fallback;
	}
	srand((unsigned int)s);
	return s;
}

/* the QVM's only clocks: game time instead of the wall clock */
int ThesisCtl_Millis(int real)
{
	return ThesisCtl_Enabled() ? sv.time : real;
}

int ThesisCtl_RealTime(qtime_t *qt, int real)
{
	if (!ThesisCtl_Enabled()) {
		return real;
	}
	/* a fixed calendar date plus game time */
	memset(qt, 0, sizeof(*qt));
	qt->tm_sec  = (sv.time / 1000) % 60;
	qt->tm_min  = (sv.time / 60000) % 60;
	qt->tm_hour = 12;
	qt->tm_mday = 1;
	qt->tm_year = 126;
	return 1789000000 + sv.time / 1000;
}

/* the game's own log text, at the G_FS_WRITE syscall */
void ThesisCtl_LogTap(const void *data, int len)
{
	if (!tb_enabled || len <= 0 || tb_loglen + len >= TB_LOGBUF - 1) {
		return;
	}
	memcpy(tb_log + tb_loglen, data, len);
	tb_loglen += len;
	tb_log[tb_loglen] = '\0';
}

/* --------------------------------------------------------------------- net */

static void TB_Fatal(const char *why)
{
	Com_Printf("thesis_ctl: %s, hook disabled\n", why);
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

static void TB_ClientCommand(const char *text)
{
	Cmd_TokenizeString(text);
	VM_Call(gvm, GAME_CLIENT_COMMAND, tb_agent);
}

static void TB_SpawnAgent(void)
{
	char      ui[MAX_INFO_STRING];
	char     *gear = Cvar_VariableString("thesis_gear");
	client_t *cl;
	intptr_t  denied;
	int       cn = SV_BotAllocateClient();

	if (cn < 0) {
		TB_Fatal("no free client slot");
		return;
	}
	tb_agent = cn;
	cl = &svs.clients[cn];
	ui[0] = '\0';
	Info_SetValueForKey(ui, "name", "agent");
	Info_SetValueForKey(ui, "rate", "25000");
	Info_SetValueForKey(ui, "snaps", "20");
	Info_SetValueForKey(ui, "ip", "localhost");
	Info_SetValueForKey(ui, "cl_guid", "00000000000000000000000000000001");
	Info_SetValueForKey(ui, "handicap", "100");
	Info_SetValueForKey(ui, "racered", "0");
	Info_SetValueForKey(ui, "raceblue", "0");
	Info_SetValueForKey(ui, "cg_rgb", "255 255 255");
	Info_SetValueForKey(ui, "cg_physics", "1");
	Info_SetValueForKey(ui, "cg_ghost", "0");
	Info_SetValueForKey(ui, "ut_timenudge", "0");
	Info_SetValueForKey(ui, "weapmodes", "00000110220000020002");
	if (gear[0]) {
		Info_SetValueForKey(ui, "gear", gear);
	}
	SV_SetUserinfo(cn, ui);
	Q_strncpyz(cl->userinfo, ui, sizeof(cl->userinfo));
	Q_strncpyz(cl->name, "agent", sizeof(cl->name));
	cl->deltaMessage = -1;
	denied = VM_Call(gvm, GAME_CLIENT_CONNECT, cn, qtrue, qfalse);
	if (denied) {
		TB_Fatal(VM_ExplicitArgPtr(gvm, denied));
		return;
	}
	VM_Call(gvm, GAME_CLIENT_BEGIN, cn);
	tb_spawned = 1;
	Com_Printf("thesis_ctl: agent is client %i\n", cn);
}

static int TB_InWorld(int i, client_t **pcl, playerState_t **pps)
{
	client_t *cl = &svs.clients[i];

	if (cl->state != CS_ACTIVE || !cl->gentity) {
		return 0;
	}
	*pcl = cl;
	*pps = SV_GameClientNum(i);
	return 1;
}

/* engine line of sight, eye to eye, world solid only, with the shared PVS test */
static int TB_CanSee(playerState_t *a, playerState_t *b, int pass)
{
	trace_t tr;
	vec3_t  start, end;

	VectorCopy(a->origin, start);
	start[2] += a->viewheight;
	VectorCopy(b->origin, end);
	end[2] += b->viewheight;
	if (!SV_inPVS(start, end)) {
		return 0;
	}
	SV_Trace(&tr, start, NULL, NULL, end, pass, CONTENTS_SOLID, qfalse);
	return tr.fraction == 1.0f;
}

/* ------------------------------------------------------------------- state */

#define TB_EMIT(...) do { p += snprintf(p, (size_t)(end - p), __VA_ARGS__); \
		if (p >= end) { p = end - 1; } } while (0)

static void TB_Sanitize(const char *in, char *out, int outsz)
{
	int o = 0;

	for ( ; *in && o < outsz - 1; in++) {
		if (*in == '^' && in[1]) {
			in++;
			continue;
		}
		if (*in != '\\' && *in != '"' && (unsigned char)*in >= 0x20 && (unsigned char)*in < 0x7f) {
			out[o++] = *in;
		}
	}
	out[o] = '\0';
}

#define TB_ARR(name, arr, cnt) do { TB_EMIT("\"" name "\":["); \
		for (i = 0; i < (cnt); i++) { TB_EMIT("%s%i", i ? "," : "", (arr)[i]); } TB_EMIT("],"); } while (0)

static void TB_BuildState(void)
{
	char          *p = tb_tx, *end = tb_tx + TB_TXBUF - 8;
	client_t      *cl = NULL, *ocl;
	playerState_t *ps = NULL, *ops;
	int            i, n;
	char           nm[64];

	TB_EMIT("{\"step\":%i,\"frames\":%i,\"time\":%i,\"map\":\"%s\",", tb_steps, tb_frames, sv.time,
	        Cvar_VariableString("mapname"));

	if (tb_spawned && TB_InWorld(tb_agent, &cl, &ps)) {
		TB_EMIT("\"agent\":{\"cn\":%i,\"spawned\":1,\"pmtype\":%i,\"pmf\":%i,"
		        "\"pos\":[%.2f,%.2f,%.2f],\"vel\":[%.2f,%.2f,%.2f],"
		        "\"ang\":[%.3f,%.3f],\"vh\":%i,\"ground\":%i,\"weapon\":%i,\"wstate\":%i,"
		        "\"wtime\":%i,\"eflags\":%i,\"svf\":%i,\"seq\":%i,",
		        tb_agent, ps->pm_type, ps->pm_flags,
		        ps->origin[0], ps->origin[1], ps->origin[2],
		        ps->velocity[0], ps->velocity[1], ps->velocity[2],
		        ps->viewangles[YAW], ps->viewangles[PITCH], ps->viewheight,
		        ps->groundEntityNum != ENTITYNUM_NONE ? 1 : 0,
		        ps->weapon, ps->weaponstate, ps->weaponTime, ps->eFlags,
		        cl->gentity->r.svFlags, ps->eventSequence);
		TB_ARR("st", ps->stats, MAX_STATS);
		TB_ARR("pe", ps->persistant, MAX_PERSISTANT);
		TB_ARR("pw", ps->powerups, MAX_POWERUPS);
		TB_ARR("am", ps->ammo, MAX_WEAPONS);
		TB_EMIT("\"gen1\":%i,\"poff\":%i,", ps->generic1, tb_pitch_off);
		TB_EMIT("\"ev\":{");
		n = 0;
		for (i = 0; i < TB_NEV; i++) {
			if (tb_evcount[i]) {
				TB_EMIT("%s\"%i\":%i", n ? "," : "", i, tb_evcount[i]);
				n++;
			}
		}
		TB_EMIT("},\"rays\":[");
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
			SV_Trace(&tr, start, mins, maxs, stop, tb_agent,
			         CONTENTS_SOLID | CONTENTS_PLAYERCLIP, qfalse);
			TB_EMIT("%s%.0f", i ? "," : "", tr.fraction * TB_RAYLEN);
		}
		TB_EMIT("]},");
	} else {
		TB_EMIT("\"agent\":{\"spawned\":0},");
	}

	TB_EMIT("\"players\":[");
	n = 0;
	for (i = 0; i < sv_maxclients->integer; i++) {
		if (i == tb_agent || !TB_InWorld(i, &ocl, &ops)) {
			continue;
		}
		TB_Sanitize(Info_ValueForKey(ocl->userinfo, "name"), nm, sizeof(nm));
		TB_EMIT("%s{\"cn\":%i,\"name\":\"%s\",\"bot\":%i,\"team\":%i,\"pmtype\":%i,"
		        "\"pos\":[%.1f,%.1f,%.1f],\"hp\":%i,\"vh\":%i,\"los\":%i}",
		        n ? "," : "", i, nm, (ocl->gentity->r.svFlags & SVF_BOT) ? 1 : 0,
		        ops->persistant[3], ops->pm_type,
		        ops->origin[0], ops->origin[1], ops->origin[2],
		        ops->stats[TB_STAT_HP], ops->viewheight,
		        (ps && ops->stats[TB_STAT_HP] > 0 && ops->pm_type != TB_DEAD) ? TB_CanSee(ps, ops, tb_agent) : 0);
		n++;
	}
	TB_EMIT("],\"log\":[");
	{
		char *s = tb_log, *nl;
		char  line[512];

		n = 0;
		while (tb_loglen && (nl = strchr(s, '\n')) != NULL) {
			*nl = '\0';
			TB_Sanitize(s, line, sizeof(line));
			if (!strstr(line, "ClientUserinfo")) {
				TB_EMIT("%s\"%s\"", n ? "," : "", line);
				n++;
			}
			s = nl + 1;
		}
		tb_loglen = 0;
	}
	TB_EMIT("]}\n");
}

/* ----------------------------------------------------------------- actions */

static void TB_PushCmd(int subframe, int frameMsec)
{
	usercmd_t      cmd;
	client_t      *cl;
	playerState_t *ps;
	float          yaw, pitch, f;

	if (!TB_InWorld(tb_agent, &cl, &ps)) {
		return;
	}
	if (subframe == 0) {
		tb_yaw0   = ps->viewangles[YAW];
		tb_pitch0 = ps->viewangles[PITCH];
	}
	memset(&cmd, 0, sizeof(cmd));
	cmd.serverTime  = sv.time + frameMsec;
	cmd.forwardmove = (signed char)tb_act.fwd;
	cmd.rightmove   = (signed char)tb_act.rgt;
	cmd.upmove      = (signed char)tb_act.up;
	cmd.buttons     = tb_act.buttons;
	cmd.weapon      = (byte)tb_act.weapon;

	f     = (float)(subframe + 1) / (float)tb_frames;
	yaw   = AngleMod(tb_yaw0 + tb_act.dyaw * f);
	pitch = AngleNormalize180(tb_pitch0) + tb_act.dpitch * f;
	if (pitch > 89.f) {
		pitch = 89.f;
	}
	if (pitch < -89.f) {
		pitch = -89.f;
	}
	/* The closed module adds a constant to the pitch of every usercmd (measured, 2000
	 * short units, see ADAPTER.md). Feedback on the last frame removes it, so the
	 * contract's pitch is the view the server fires along. */
	if (tb_have_last) {
		tb_pitch_off = (short)(ANGLE2SHORT(ps->viewangles[PITCH]) - tb_last_pitch - ps->delta_angles[PITCH]);
	}
	cmd.angles[YAW]   = ANGLE2SHORT(yaw) - ps->delta_angles[YAW];
	cmd.angles[PITCH] = (short)(ANGLE2SHORT(pitch) - ps->delta_angles[PITCH] - tb_pitch_off);
	cmd.angles[ROLL]  = 0;
	tb_last_pitch = cmd.angles[PITCH];
	tb_have_last  = 1;

	SV_ClientThink(cl, &cmd);
}

static void TB_CountEvents(void)
{
	client_t      *cl;
	playerState_t *ps;

	if (!tb_spawned || !TB_InWorld(tb_agent, &cl, &ps)) {
		return;
	}
	if (tb_seq < ps->eventSequence - MAX_PS_EVENTS) {
		tb_seq = ps->eventSequence - MAX_PS_EVENTS;
	}
	for ( ; tb_seq < ps->eventSequence; tb_seq++) {
		int e = ps->events[tb_seq & (MAX_PS_EVENTS - 1)] & 0x7f;

		tb_evcount[e]++;
	}
}

/* The agent has no network peer. Nothing ever acknowledges its reliable commands, and
 * nothing may send it a snapshot: a slot made by SV_BotAllocateClient has no netchan
 * queue, and the first fragmented snapshot ended the server with "netchan queue is not
 * properly initialized". This is what a bot slot gets from SV_BotGetConsoleMessage and
 * from the SVF_BOT test in SV_SendClientSnapshot. */
static void TB_ServiceAgent(void)
{
	client_t *cl;

	if (!tb_spawned || tb_agent < 0) {
		return;
	}
	cl = &svs.clients[tb_agent];
	cl->reliableAcknowledge    = cl->reliableSequence;
	cl->nextSnapshotTime       = 0x7fffffff;
	cl->netchan.unsentFragments = qfalse;
	cl->lastPacketTime         = svs.time;
}

/* Runs the whole control step inside one SV_Frame call. */
void ThesisCtl_Step(int frameMsec)
{
	char line[TB_RXBUF];
	int  k, one = 1;

	if (tb_conn < 0) {
		int port = Cvar_VariableIntegerValue("thesis_port");
		int kt   = Cvar_VariableIntegerValue("thesis_kticks");

		tb_kticks = kt > 0 ? kt : 0;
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
		tb_t0 = sv.time;
	}

	if (!TB_RecvLine(line, sizeof(line))) {
		TB_Fatal("controller disconnected");
		return;
	}
	if (!strncmp(line, "QUIT", 4)) {
		TB_Fatal("controller asked to quit");
		Cbuf_AddText("quit\n");
		return;
	}
	memset(&tb_act, 0, sizeof(tb_act));
	memset(tb_evcount, 0, sizeof(tb_evcount));
	if (!strncmp(line, "CMD ", 4)) {
		Cbuf_AddText(va("%s\n", line + 4));
	} else if (!strncmp(line, "CC ", 3)) {
		if (tb_spawned) {
			TB_ClientCommand(line + 3);
		}
	} else if (!strncmp(line, "ACT ", 4)) {
		sscanf(line + 4, "%i %i %i %f %f %i %i", &tb_act.fwd, &tb_act.rgt, &tb_act.up,
		       &tb_act.dyaw, &tb_act.dpitch, &tb_act.buttons, &tb_act.weapon);
	}
	if (tb_kticks > 0) {
		tb_frames = tb_kticks;
	} else {
		tb_acc   += 400;
		tb_frames = tb_acc / (frameMsec * 3);
		tb_acc   -= tb_frames * frameMsec * 3;
	}
	for (k = 0; k < tb_frames; k++) {
		if (!tb_spawned && sv.time - tb_t0 >= 500) {
			TB_SpawnAgent();
			if (!tb_enabled) {
				return;
			}
		}
		if (tb_spawned && tb_joined) {
			TB_PushCmd(k, frameMsec);
		}
		SV_BotFrame(sv.time);
		svs.time += frameMsec;
		sv.time  += frameMsec;
		VM_Call(gvm, GAME_RUN_FRAME, sv.time);
		TB_CountEvents();
		if (tb_spawned && !tb_joined) {
			const char *t = Cvar_VariableString("thesis_team");

			TB_ClientCommand(va("team %s", t[0] ? t : "free"));
			tb_joined = 1;
		}
	}
	TB_ServiceAgent();
	tb_steps++;
	TB_BuildState();
	if (!TB_SendLine(tb_tx)) {
		TB_Fatal("send failed");
	}
}
