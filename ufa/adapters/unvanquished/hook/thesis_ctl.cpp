/*
 * thesis_ctl.cpp -- UFA lockstep control hook for the Unvanquished sgame.
 *
 * Written for the UFA adapter (uid N0035). Same seam family as the ET: Legacy and
 * OpenArena hooks. Built only into the NATIVE sgame (sgame-native-exe); the stock
 * NaCl nexe is untouched and a NaCl compile of this file reduces to stubs.
 *
 * SCOPE: adds NO gameplay. It (a) opens a loopback TCP control port from inside
 * the native sgame process, (b) drives one ordinary bot slot with its behaviour
 * tree bypassed, writing its usercmd in G_RunClient, and (c) writes the
 * authoritative state as one JSON line per control step.
 *
 * Inert unless the cvar thesis_port is nonzero: every entry point returns on a
 * cached int and the module is stock.
 *
 * CADENCE. One control step = thesis_kticks sgame frames. With sv_fps 52 (19 ms
 * frames) and kticks 7 a step is exactly 133 ms of game time.
 *
 * LOCKSTEP. The engine calls GameRunFrame synchronously over IPC, so blocking in
 * recv here stops the whole server (vm.timeout must exceed the controller's
 * longest pause). Lockstep starts when the cvar thesis_go reads 1, which the
 * command line sets AFTER +devmap, so the settle frames of SV_SpawnServer run
 * free and common.fixedFrameTime is already set when the barrier engages.
 *
 * Wire, one line each way:
 *   -> ACT fwd right up dyaw dpitch buttons nextweapon reload   one control step
 *   -> CMD console text                                         one no-op step
 *   -> QUIT
 *   <- one JSON state line
 */

#include "sg_local.h"
#include "sg_bot_public.h"
#include "Entities.h"
#include "common/Cvar.h"

#ifndef __native_client__
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <errno.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#endif

static Cvar::Cvar<int> thesis_port("thesis_port", "UFA control port, 0 = hook off", Cvar::NONE, 0);
static Cvar::Cvar<int> thesis_seed("thesis_seed", "UFA rng seed, 0 = stock", Cvar::NONE, 0);
static Cvar::Cvar<int> thesis_kticks("thesis_kticks", "sgame frames per control step", Cvar::NONE, 7);
static Cvar::Cvar<int> thesis_skill("thesis_skill", "skill of the agent bot slot (unused by the agent)", Cvar::NONE, 5);
/* pass 3 diagnostic, off by default: a new nonzero value v makes the game set the
 * agent's view to yaw v, pitch 0 through G_SetClientViewAngle (the call G_TeleportPlayer
 * makes) on frame 3 of the next step that turns, to test the in step re-base. Never
 * set in a run. */
static Cvar::Cvar<int> thesis_diag_setview("thesis_diag_setview", "pass 3 diagnostic only, 0 = off", Cvar::NONE, 0);
static int tb_diag_last = 0;
static Cvar::Cvar<std::string> thesis_team("thesis_team", "team of the agent slot", Cvar::NONE, "humans");

#ifdef __native_client__

void ThesisCtl_Init() {}
void ThesisCtl_PreFrame() {}
void ThesisCtl_PostFrame() {}
void ThesisCtl_Shutdown() {}
int  ThesisCtl_IsControlled(int) { return 0; }
void ThesisCtl_AgentThink(gentity_t *) {}
void ThesisCtl_FillCmd(gentity_t *) {}
void ThesisCtl_NoteShot(gentity_t *) {}
void ThesisCtl_NoteDamage(gentity_t *, gentity_t *, float, int) {}
void ThesisCtl_NoteDeath(gentity_t *, gentity_t *, int) {}

#else

#define TB_RXBUF  8192
#define TB_TXBUF  (256 * 1024)
#define TB_EVBUF  (32 * 1024)
#define TB_NRAYS  9
#define TB_RAYLEN 512.0f

static int  tb_enabled  = 0;
static int  tb_locked   = 0;
static int  tb_listener = -1;
static int  tb_conn     = -1;
static int  tb_agent    = -1;
static int  tb_kticks   = 7;
static int  tb_subframe = 0;
static int  tb_steps    = 0;
static char tb_rx[TB_RXBUF];
static int  tb_rxlen = 0;
static char tb_tx[TB_TXBUF];
static char tb_ev[TB_EVBUF];
static int  tb_evlen = 0;
static int  tb_shots = 0;
static int  tb_t_kills = 0, tb_t_deaths = 0;

static const float tb_ray_yaw[TB_NRAYS] =
{ -90.f, -60.f, -35.f, -15.f, 0.f, 15.f, 35.f, 60.f, 90.f };

static struct {
	int   fwd, rgt, up, buttons, nextwep, reload;
	float dyaw, dpitch;
} tb_act;
static float tb_yaw0, tb_pitch0;
static int   tb_rebase = 0;    /* a body appeared inside a step: restart the turn from its view */
/* pass 3 (look): the command written on the previous frame and the delta_angles it was
 * written against. The game sets a live body's view only through delta_angles
 * (G_SetClientViewAngle from G_TeleportPlayer, ClientSpawn, evolve; the PM_GRABBED pull),
 * so a change of delta_angles inside a step means the game moved the view. */
static int   tb_wlast[2], tb_dlast[2], tb_wvalid = 0;
static int   tb_rebases = 0;   /* in step re-bases on a game set view, cumulative */

/* ---------------------------------------------------------------------- net */

static void TB_Fatal(const char *why)
{
	Log::Warn("thesis_ctl: %s, hook disabled", why);
	if (tb_conn >= 0) {
		close(tb_conn);
		tb_conn = -1;
	}
	if (tb_listener >= 0) {
		close(tb_listener);
		tb_listener = -1;
	}
	tb_enabled = 0;
	tb_locked  = 0;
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
	int len = (int)strlen(s), off = 0;

	while (off < len) {
		int n = (int)send(tb_conn, s + off, len - off, MSG_NOSIGNAL);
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
		n = (int)recv(tb_conn, tb_rx + tb_rxlen, TB_RXBUF - tb_rxlen, 0);
		if (n <= 0) {
			if (n < 0 && errno == EINTR) {
				continue;
			}
			return 0;
		}
		tb_rxlen += n;
	}
}

/* ----------------------------------------------------------------- telemetry */

static void TB_Ev(const char *fmt, ...)
{
	va_list ap;
	int     n;

	if (tb_evlen >= TB_EVBUF - 256) {
		return;
	}
	if (tb_evlen) {
		tb_ev[tb_evlen++] = ',';
	}
	va_start(ap, fmt);
	n = vsnprintf(tb_ev + tb_evlen, TB_EVBUF - tb_evlen, fmt, ap);
	va_end(ap);
	if (n > 0) {
		tb_evlen += n;
	}
}

static const char *TB_Kind(const gentity_t *e)
{
	if (e->client) {
		return "client";
	}
	if (e->s.eType == entityType_t::ET_BUILDABLE) {
		return "buildable";
	}
	return "world";
}

static const char *TB_Rel(const gentity_t *agent, const gentity_t *other)
{
	team_t a, o;

	if (agent == other) {
		return "self";
	}
	if (other->s.number == ENTITYNUM_WORLD) {
		return "world";
	}
	a = G_Team(agent);
	o = G_Team(other);
	if (o == TEAM_NONE) {
		return "neutral";
	}
	return a == o ? "team" : "enemy";
}

void ThesisCtl_NoteShot(gentity_t *self)
{
	if (tb_enabled && tb_agent >= 0 && self->num() == tb_agent) {
		tb_shots++;
	}
}

void ThesisCtl_NoteDamage(gentity_t *target, gentity_t *source, float take, int mod)
{
	if (!tb_enabled || tb_agent < 0) {
		return;
	}
	gentity_t *ag = &g_entities[tb_agent];

	if (source == ag) {
		TB_Ev("{\"e\":\"%s\",\"tgt\":%i,\"kind\":\"%s\",\"rel\":\"%s\",\"amt\":%.2f,\"mod\":%i}",
		      target == ag ? "self" : "out", target->num(), TB_Kind(target), TB_Rel(ag, target), take, mod);
	} else if (target == ag) {
		TB_Ev("{\"e\":\"in\",\"src\":%i,\"kind\":\"%s\",\"rel\":\"%s\",\"amt\":%.2f,\"mod\":%i}",
		      source->num(), TB_Kind(source), TB_Rel(ag, source), take, mod);
	}
}

void ThesisCtl_NoteDeath(gentity_t *target, gentity_t *source, int mod)
{
	if (!tb_enabled || tb_agent < 0) {
		return;
	}
	gentity_t *ag = &g_entities[tb_agent];

	if (target == ag) {
		tb_t_deaths++;
		TB_Ev("{\"e\":\"died\",\"src\":%i,\"kind\":\"%s\",\"rel\":\"%s\",\"mod\":%i}",
		      source->num(), TB_Kind(source), TB_Rel(ag, source), mod);
	} else if (source == ag) {
		const char *rel = TB_Rel(ag, target);
		if (target->client && !strcmp(rel, "enemy")) {
			tb_t_kills++;
		}
		TB_Ev("{\"e\":\"killed\",\"tgt\":%i,\"kind\":\"%s\",\"rel\":\"%s\",\"mod\":%i,\"cls\":\"%s\"}",
		      target->num(), TB_Kind(target), rel, mod,
		      target->s.eType == entityType_t::ET_BUILDABLE
		          ? BG_Buildable(target->s.modelindex)->name : "player");
	}
}

/* --------------------------------------------------------------------- state */

/* game's own trace, from the agent's eye to the other body's eye, solid world only */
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
	trap_Trace(&tr, start, nullptr, nullptr, end, self->s.number, MASK_SOLID, 0);
	return tr.fraction == 1.0f;
}

/* same trace, from the agent's eye to the centre of a buildable */
static int TB_CanSeeBuildable(gentity_t *self, gentity_t *b)
{
	trace_t tr;
	vec3_t  start, end;

	VectorCopy(self->client->ps.origin, start);
	start[2] += self->client->ps.viewheight;
	VectorAdd(b->r.absmin, b->r.absmax, end);
	VectorScale(end, 0.5f, end);
	if (!trap_InPVS(start, end)) {
		return 0;
	}
	trap_Trace(&tr, start, nullptr, nullptr, end, self->s.number, MASK_SOLID, 0);
	return tr.fraction == 1.0f || tr.entityNum == b->s.number;
}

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
	gentity_t *ent = (tb_agent >= 0) ? &g_entities[tb_agent] : nullptr;
	char       nm[40];

	TB_EMIT("{\"step\":%i,\"time\":%i,\"match\":%i,\"intermission\":%i,\"lastwin\":%i,",
	        tb_steps, level.time, level.matchTime, level.intermissiontime ? 1 : 0, (int)level.lastWin);

	if (ent && ent->inuse && ent->client) {
		gclient_t     *cl = ent->client;
		playerState_t *ps = &cl->ps;
		int            w  = ps->weapon;
		int            spawned = cl->sess.spectatorState == SPECTATOR_NOT;

		TB_EMIT("\"agent\":{\"cn\":%i,\"spawned\":%i,\"team\":%i,\"alive\":%i,\"pmtype\":%i,"
		        "\"pos\":[%.2f,%.2f,%.2f],\"vel\":[%.2f,%.2f,%.2f],"
		        "\"ang\":[%.3f,%.3f],\"hp\":%i,\"hpmax\":%i,"
		        "\"class\":\"%s\",\"weapon\":\"%s\",\"ammo\":%i,\"clips\":%i,\"maxammo\":%i,\"wstate\":%i,"
		        "\"pmf\":%i,\"vh\":%i,\"ground\":%i,\"score\":%i,\"credits\":%i,\"stamina\":%i,"
		        "\"kills\":%i,\"deaths\":%i,\"shots\":%i,\"fovy\":%.2f,\"infammo\":%i,\"rebases\":%i,\"rays\":[",
		        tb_agent, spawned, (int)cl->pers.team,
		        (spawned && Entities::IsAlive(ent)) ? 1 : 0, ps->pm_type,
		        ps->origin[0], ps->origin[1], ps->origin[2],
		        ps->velocity[0], ps->velocity[1], ps->velocity[2],
		        ps->viewangles[YAW], ps->viewangles[PITCH],
		        ps->stats[STAT_HEALTH], ps->stats[STAT_CLASS] > PCL_NONE ? BG_Class(ps->stats[STAT_CLASS])->health : 0,
		        ps->stats[STAT_CLASS] > PCL_NONE ? BG_Class(ps->stats[STAT_CLASS])->name : "none",
		        w > WP_NONE ? BG_Weapon(w)->name : "none", ps->ammo, ps->clips,
		        w > WP_NONE ? BG_Weapon(w)->maxAmmo : 0, ps->weaponstate,
		        ps->pm_flags, ps->viewheight,
		        ps->groundEntityNum != ENTITYNUM_NONE ? 1 : 0,
		        ps->persistant[PERS_SCORE], ps->persistant[PERS_CREDIT], ps->stats[STAT_STAMINA],
		        tb_t_kills, tb_t_deaths, tb_shots,
		        ps->stats[STAT_CLASS] > PCL_NONE ? BG_Class(ps->stats[STAT_CLASS])->fov * 0.75f : 73.74f,
		        (w > WP_NONE && BG_Weapon(w)->infiniteAmmo) ? 1 : 0, tb_rebases);

		/* clearance probes in the agent's frame (engine traces, game units) */
		for (i = 0; i < TB_NRAYS; i++) {
			trace_t tr;
			vec3_t  ang, fwd, start, stop, mins = { -10, -10, -8 }, maxs = { 10, 10, 8 };

			VectorCopy(ps->origin, start);
			start[2] += 8.f;
			ang[PITCH] = 0.f;
			ang[YAW]   = AngleMod(ps->viewangles[YAW] + tb_ray_yaw[i]);
			ang[ROLL]  = 0.f;
			AngleVectors(ang, fwd, nullptr, nullptr);
			VectorMA(start, TB_RAYLEN, fwd, stop);
			trap_Trace(&tr, start, mins, maxs, stop, ent->s.number, MASK_PLAYERSOLID, 0);
			TB_EMIT("%s%.0f", i ? "," : "", tr.fraction * TB_RAYLEN);
		}
		TB_EMIT("]},");
	} else {
		TB_EMIT("\"agent\":{\"spawned\":0,\"alive\":0},");
	}

	/* every other combatant on a team, visible or not */
	TB_EMIT("\"players\":[");
	n = 0;
	for (i = 0; i < level.maxclients; i++) {
		gentity_t *e = &g_entities[i];
		gclient_t *c = &level.clients[i];

		if (i == tb_agent || !e->inuse || c->pers.connected != CON_CONNECTED) {
			continue;
		}
		if (c->pers.team == TEAM_NONE) {
			continue;
		}
		int alive = c->sess.spectatorState == SPECTATOR_NOT && Entities::IsAlive(e);
		int cs    = c->ps.stats[STAT_CLASS];

		TB_NameEscape(c->pers.netname, nm, sizeof(nm));
		TB_EMIT("%s{\"cn\":%i,\"name\":\"%s\",\"bot\":%i,\"team\":%i,\"class\":\"%s\","
		        "\"pos\":[%.1f,%.1f,%.1f],\"vh\":%i,\"hp\":%i,\"alive\":%i,\"los\":%i}",
		        n ? "," : "", i, nm, c->pers.isBot ? 1 : 0, (int)c->pers.team,
		        cs > PCL_NONE ? BG_Class(cs)->name : "none",
		        c->ps.origin[0], c->ps.origin[1], c->ps.origin[2], c->ps.viewheight,
		        c->ps.stats[STAT_HEALTH], alive,
		        (alive && ent && ent->inuse && ent->client
		         && ent->client->sess.spectatorState == SPECTATOR_NOT && Entities::IsAlive(ent))
		            ? TB_CanSee(ent, e) : 0);
		n++;
	}

	TB_EMIT("],\"buildables\":[");
	n = 0;
	for (i = MAX_CLIENTS; i < level.num_entities; i++) {
		gentity_t *e = &g_entities[i];

		if (e->inuse && e->s.eType == entityType_t::ET_BUILDABLE) {
			int bl = (ent && ent->inuse && ent->client
			          && ent->client->sess.spectatorState == SPECTATOR_NOT && Entities::IsAlive(ent))
			             ? TB_CanSeeBuildable(ent, e) : 0;

			TB_EMIT("%s{\"id\":%i,\"c\":\"%s\",\"team\":%i,\"pos\":[%.1f,%.1f,%.1f],\"hp\":%.0f,\"los\":%i}",
			        n ? "," : "", i, BG_Buildable(e->s.modelindex)->name, (int)G_Team(e),
			        e->r.currentOrigin[0], e->r.currentOrigin[1], e->r.currentOrigin[2],
			        Entities::HealthOf(e), bl);
			n++;
		}
	}
	tb_ev[tb_evlen] = '\0';
	TB_EMIT("],\"ev\":[%s]}\n", tb_ev);
}

/* ------------------------------------------------------------------- actions */

void ThesisCtl_AgentThink(gentity_t *self)
{
	char buf[MAX_STRING_CHARS];

	/* acknowledge server commands, as G_BotThink must; the behaviour tree is bypassed */
	while (trap_BotGetServerCommand(self->num(), buf, sizeof(buf))) {
	}
}

void ThesisCtl_FillCmd(gentity_t *ent)
{
	if (!tb_locked || ent->num() != tb_agent) {
		return;
	}
	gclient_t *cl  = ent->client;
	usercmd_t *cmd = &cl->pers.cmd;
	float      f, yaw, pitch;

	if (tb_subframe == 3) {
		int dv = thesis_diag_setview.Get();
		if (dv != 0 && dv != tb_diag_last && Entities::IsAlive(ent)
		    && cl->sess.spectatorState == SPECTATOR_NOT
		    && (tb_act.dyaw != 0.f || tb_act.dpitch != 0.f)) {
			vec3_t a = { 0.f, (float)dv, 0.f };
			G_SetClientViewAngle(ent, a);
			tb_diag_last = dv;
		}
	}
	if (!Entities::IsAlive(ent) || cl->sess.spectatorState != SPECTATOR_NOT) {
		tb_rebase = 1;
		tb_wvalid = 0;
	} else if (tb_subframe > 0) {
		/* pass 3 (look): re-base on the view the game set inside this step, so the
		 * remaining frames each still add delta/N from there (ruling R10), instead of
		 * writing start + k*delta/N over a teleport, spawn or grab view. Base = view -
		 * delta * (frames already done) / N, so this frame lands at view + delta/N.
		 * The game's view is read in the command frame, (last command + delta_angles),
		 * which is exact; the margin of 2 short units only admits quantisation. The
		 * respawn re-base of pass 1 used base = view, which put (k+1)/N of the turn on
		 * one frame; it now uses the same delta/N rule. */
		float share = (float)tb_subframe / (float)tb_kticks;
		int   moved = tb_rebase;
		float vy, vp;

		if (tb_wvalid) {
			int gy = (int)(short)(cl->ps.delta_angles[YAW] - tb_dlast[0]);
			int gp = (int)(short)(cl->ps.delta_angles[PITCH] - tb_dlast[1]);
			if (abs(gy) > 2 || abs(gp) > 2) {
				moved = 1;
			}
		}
		if (moved) {
			if (tb_wvalid && !tb_rebase) {
				vy = SHORT2ANGLE((tb_wlast[0] + cl->ps.delta_angles[YAW]) & 65535);
				vp = AngleNormalize180(SHORT2ANGLE((tb_wlast[1] + cl->ps.delta_angles[PITCH]) & 65535));
			} else {
				vy = cl->ps.viewangles[YAW];
				vp = AngleNormalize180(cl->ps.viewangles[PITCH]);
			}
			tb_yaw0   = vy - tb_act.dyaw * share;
			tb_pitch0 = vp - tb_act.dpitch * share;
			tb_rebases++;
		}
		tb_rebase = 0;
	} else {
		tb_rebase = 0;
	}
	if (tb_subframe == 0) {
		tb_yaw0   = cl->ps.viewangles[YAW];
		tb_pitch0 = AngleNormalize180(cl->ps.viewangles[PITCH]);
		if (Entities::IsAlive(ent) && cl->sess.spectatorState == SPECTATOR_NOT) {
			if (tb_act.reload) {    /* the rule of Cmd_Reload_f */
				const weaponAttributes_t *wa = BG_Weapon(cl->ps.weapon);
				if (!wa->infiniteAmmo && cl->ps.clips > 0 && cl->ps.ammo < wa->maxAmmo
				    && cl->ps.weaponstate != WEAPON_RELOADING) {
					cl->ps.pm_flags |= PMF_WEAPON_RELOAD;
				}
			}
			if (tb_act.nextwep) {   /* the toggle of "itemtoggle weapon" for humans */
				int primary = cl->ps.stats[STAT_WEAPON];
				int want = (cl->ps.weapon == primary) ? (int)WP_BLASTER : primary;
				/* pass 3: the shipped Cmd_ToggleItem_f refuses while BG_PlayerCanChangeWeapon is false */
				if (G_Team(ent) == TEAM_HUMANS && want != cl->ps.weapon
				    && BG_PlayerCanChangeWeapon(&cl->ps)
				    && BG_InventoryContainsWeapon(want, cl->ps.stats)) {
					G_ForceWeaponChange(ent, (weapon_t)want);
				}
			}
		}
	}

	memset(cmd->buttons, 0, sizeof(cmd->buttons));
	cmd->forwardmove = (signed char)tb_act.fwd;
	cmd->rightmove   = (signed char)tb_act.rgt;
	cmd->upmove      = (signed char)tb_act.up;
	cmd->doubleTap   = dtType_t::DT_NONE;
	cmd->flags       = 0;
	if (tb_act.buttons & 1) {
		usercmdPressButton(cmd->buttons, BTN_ATTACK);
	}
	if (tb_act.buttons & 2) {
		usercmdPressButton(cmd->buttons, BTN_ACTIVATE);
	}

	/* The step's rotation is spread over its frames, so the view moves at a rate
	 * and does not jump inside one physics frame. The end of step angle is exact. */
	f     = (float)(tb_subframe + 1) / (float)tb_kticks;
	yaw   = AngleMod(tb_yaw0 + tb_act.dyaw * f);
	pitch = tb_pitch0 + tb_act.dpitch * f;
	/* pass 3: the shipped bound, PM_UpdateViewAngles clamps to +-16000 short units
	 * (87.890625 deg); the pass 1 clamp of 85 deg was tighter than shipped input. */
	if (pitch > 87.890625f) {
		pitch = 87.890625f;
	}
	if (pitch < -87.890625f) {
		pitch = -87.890625f;
	}
	cmd->angles[YAW]   = (ANGLE2SHORT(yaw) - cl->ps.delta_angles[YAW]) & 65535;
	cmd->angles[PITCH] = (ANGLE2SHORT(pitch) - cl->ps.delta_angles[PITCH]) & 65535;
	cmd->angles[ROLL]  = 0;
	tb_wlast[0] = cmd->angles[YAW];
	tb_wlast[1] = cmd->angles[PITCH];
	tb_dlast[0] = cl->ps.delta_angles[YAW];
	tb_dlast[1] = cl->ps.delta_angles[PITCH];
	tb_wvalid   = Entities::IsAlive(ent) && cl->sess.spectatorState == SPECTATOR_NOT;
}

/* --------------------------------------------------------------- lifecycle */

int ThesisCtl_IsControlled(int clientNum)
{
	return (tb_enabled && clientNum == tb_agent) ? 1 : 0;
}

void ThesisCtl_Init()
{
	int port = thesis_port.Get();
	int k    = thesis_kticks.Get();

	if (port <= 0) {
		tb_enabled = 0;
		return;
	}
	tb_kticks = (k > 0) ? k : 7;
	tb_rxlen  = 0;
	if (!TB_Listen(port)) {
		TB_Fatal("listen failed");
		return;
	}
	Log::Notice("thesis_ctl: listening on 127.0.0.1:%i, kticks %i", port, tb_kticks);
	tb_enabled = 1;
}

static void TB_SpawnAgent(void)
{
	int i;

	if (!G_BotInit()) {
		TB_Fatal("no navmesh");
		return;
	}
	team_t team = BG_PlayableTeamFromString(thesis_team.Get().c_str());
	if (!G_BotAdd("agent", team, thesis_skill.Get(), "default", false)) {
		TB_Fatal("no free client slot");
		return;
	}
	for (i = 0; i < level.maxclients; i++) {
		if (level.clients[i].pers.connected != CON_DISCONNECTED && level.clients[i].pers.isBot
		    && !strcmp(level.clients[i].pers.netname, "agent")) {
			tb_agent = i;
			Log::Notice("thesis_ctl: agent is client %i", i);
			return;
		}
	}
	TB_Fatal("agent slot not found");
}

void ThesisCtl_PreFrame()
{
	char line[TB_RXBUF];
	int  one = 1;

	if (!tb_enabled) {
		return;
	}
	if (!tb_locked) {
		if (Cvar::GetValue("thesis_go") != "1") {
			return;
		}
		tb_conn = accept(tb_listener, nullptr, nullptr);
		if (tb_conn < 0) {
			TB_Fatal("accept failed");
			return;
		}
		setsockopt(tb_conn, IPPROTO_TCP, TCP_NODELAY, (const char *)&one, sizeof(one));
		tb_locked = 1;
		if (thesis_seed.Get() > 0) {   /* the first wall clock free point of the run */
			BG_RandomEngine().seed((unsigned)thesis_seed.Get());
			srand(BG_RandomEngine()());
		}
	}
	if (tb_subframe == 0) {
		if (tb_agent < 0) {
			TB_SpawnAgent();
			if (!tb_enabled) {
				return;
			}
		}
		if (!TB_RecvLine(line, sizeof(line))) {
			TB_Fatal("controller disconnected");
			return;
		}
		if (!strncmp(line, "QUIT", 4)) {
			trap_SendConsoleCommand("quit\n");
			TB_Fatal("controller asked to quit");
			return;
		}
		memset(&tb_act, 0, sizeof(tb_act));
		if (!strncmp(line, "CMD ", 4)) {
			trap_SendConsoleCommand(va("%s\n", line + 4));
		} else if (!strncmp(line, "ACT ", 4)) {
			sscanf(line + 4, "%i %i %i %f %f %i %i %i", &tb_act.fwd, &tb_act.rgt, &tb_act.up,
			       &tb_act.dyaw, &tb_act.dpitch, &tb_act.buttons, &tb_act.nextwep, &tb_act.reload);
		}
		tb_shots = 0;
		tb_evlen = 0;
	}
}

void ThesisCtl_PostFrame()
{
	if (!tb_locked) {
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

void ThesisCtl_Shutdown()
{
	if (tb_conn >= 0) {
		close(tb_conn);
		tb_conn = -1;
	}
	if (tb_listener >= 0) {
		close(tb_listener);
		tb_listener = -1;
	}
	tb_enabled = 0;
	tb_locked  = 0;
	tb_agent   = -1;
}

#endif /* __native_client__ */
