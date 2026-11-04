/*
 * thesis_ctl.c -- Gym-style lockstep control bridge for the ET: Legacy qagame
 * module (id Tech 3 family; same seam family as
 * repos/openarena-gamecode/code/game/thesis_ctl.c).
 *
 * SCOPE: this file adds NO gameplay and defines NO game mode. It is a test
 * harness that (a) opens a loopback TCP control port from inside the native
 * qagame shared object, (b) drives one server-side client slot through the
 * stock `trap_BotUserCommand` seam -- the very same seam Omni-bot uses at
 * src/game/etbot/g_etbot_interface.cpp:2558 -- and (c) serialises the
 * authoritative per-control-step game state as one JSON line.
 *
 * Everything is inert unless the cvar `thesis_port` is set to a nonzero value.
 * With it unset, every entry point below returns on a cached int and the
 * module behaves exactly as stock ET: Legacy.  (Dormancy convention:
 * bridges/acr/patches/thesis_gate.h.)
 *
 * CADENCE. One control step = `thesis_kticks` server frames. At sv_fps 30 and
 * kticks 4 that is 7.5 Hz, the Stage-1 integration contract's control rate,
 * matching bridges/acr (13 x 10 ms) and bridges/solcloud (k_ticks 13).
 *
 * LOCKSTEP. ThesisCtl_PreFrame() blocks in recv() until the controller sends a
 * line, so the world cannot advance without an action. `trap_BotUserCommand`
 * dispatches GAME_CLIENT_THINK synchronously inside the trap
 * (src/server/sv_game.c:636 -> SV_ClientThink), exactly as for an Omni-bot.
 *
 * BUILD: the qagame CMake source list is a glob over "src/game/*.c"
 * (cmake/ETLSources.cmake:96), so dropping this file into src/game/ requires
 * no build-system edit at all.
 */

#include "g_local.h"

#define THESIS_GATE_OWNER   /* this TU owns the armed set and the counters */
#include "thesis_gate.h"

#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <errno.h>

typedef int tb_sock_t;
#define TB_INVALID (-1)
#define closesocket close

#define TB_MAXAGENTS 4
#define TB_RXBUF     8192
#define TB_TXBUF     131072
#define TB_MAXOBJ    16

/* ------------------------------------------------------------------ state */

static int       tb_enabled = 0;
static int       tb_seed    = 0;
static tb_sock_t tb_listener = TB_INVALID;
static tb_sock_t tb_conn     = TB_INVALID;
static int       tb_nagents = 0;
static int       tb_agent[TB_MAXAGENTS];
static int       tb_class[TB_MAXAGENTS];
static char      tb_teamstr[8];
static int       tb_spawned = 0;
static int       tb_have_slots = 0;   /* agent slots allocated at least once */
static int       tb_kticks  = 4;
static int       tb_respawn_jump = 0; /* pass 3: opt-in diagnostic, cvar thesis_respawn_jump */
static int       tb_subframe = 0;
static int       tb_steps    = 0;
static char      tb_rx[TB_RXBUF];
static int       tb_rxlen = 0;
static char      tb_tx[TB_TXBUF];

/*
 * ACTION CONTRACT v3 flag bits (PROTOCOL.md Addendum E item 1). They ride on a
 * ninth, OPTIONAL field of the ACT line, so a v1 controller that sends the
 * original eight fields still works unchanged (sscanf leaves flags at 0).
 */
#define TB_F_CROUCH  0x01   /* toggle the sticky crouch latch (edge)        */
#define TB_F_AIMFOE  0x02   /* aim at the nearest visible enemy, this step  */
#define TB_F_NEXTWEP 0x04   /* v3w: cycle to the next CARRIED weapon (edge) */
#define TB_F_CROUCHHOLD 0x08 /* UFA: crouch HELD for this step (no latch)    */
#define TB_F_LOOKRATE 0x10  /* UFA 1.1: dyaw/dpitch as a RATE over kticks   */

/* the action currently being held for the duration of one control step */
typedef struct
{
	int   fwd, rgt, up, buttons, wbutton, weapon, flags;
	float dyaw, dpitch;
} tb_act_t;
static tb_act_t tb_act[TB_MAXAGENTS];
static int      tb_crouch[TB_MAXAGENTS];   /* sticky crouch state */
static float    tb_look_base[TB_MAXAGENTS][2]; /* UFA 1.1: view at step start */
static float    tb_look_last[TB_MAXAGENTS][2]; /* pass 3: last commanded view */
/*
 * v3w NEXT_WEAPON (PROTOCOL.md Addendum H item 1). The pending selection is
 * held across control steps because ET's weapon change is an animation with a
 * lowering and a raising phase (PM_BeginWeaponChange, bg_pmove.c:2574) and it
 * refuses the change outright while reloading or firing. The target is cleared
 * as soon as ps->weapon reaches it.
 */
static int      tb_wwant[TB_MAXAGENTS];
static int      tb_wswitch[TB_MAXAGENTS];  /* completed switches, telemetry */

/*
 * Horizontal clearance probes in the agent's own frame. These are PERCEPTION,
 * not navigation: engine traces against the map's own collision data, reported
 * in the state line to EVERY arm. Addendum D item 2 makes bridge telemetry
 * ranges instrument parameters set to the candidate's map scale.
 */
#define TB_NRAYS   9
#define TB_RAYLEN  512.0f
static const float tb_ray_yaw[TB_NRAYS] =
{ -90.f, -60.f, -35.f, -15.f, 0.f, 15.f, 35.f, 60.f, 90.f };

/* per-control-step accumulators, reset at the start of every step */
static int   tb_acc_shots[TB_MAXAGENTS];
static int   tb_acc_hits[TB_MAXAGENTS];
static int   tb_acc_dmg_dealt[TB_MAXAGENTS];
static int   tb_acc_dmg_taken[TB_MAXAGENTS];
static int   tb_acc_kills[TB_MAXAGENTS];
static int   tb_acc_deaths[TB_MAXAGENTS];
static int   tb_acc_revives[TB_MAXAGENTS];
static int   tb_acc_pickups[TB_MAXAGENTS];
static int   tb_acc_plants[TB_MAXAGENTS];
/*
 * UFA event honesty. tb_acc_hits and tb_acc_dmg_dealt count LIVE ENEMY clients
 * only. Everything else the agent damages goes in its own bucket, and damage it
 * takes is split by who dealt it. d_kills stays the game's own sess.kills, which
 * already excludes team and self kills (G_addStats, g_match.c).
 */
static int   tb_acc_hits_team[TB_MAXAGENTS];
static int   tb_acc_dmg_team[TB_MAXAGENTS];
static int   tb_acc_dmg_self[TB_MAXAGENTS];
static int   tb_acc_dmg_corpse[TB_MAXAGENTS];   /* a downed client */
static int   tb_acc_dmg_world[TB_MAXAGENTS];    /* no client: bodies, movers, items */
static int   tb_acc_in_enemy[TB_MAXAGENTS];
static int   tb_acc_in_team[TB_MAXAGENTS];
static int   tb_acc_in_self[TB_MAXAGENTS];
static int   tb_acc_in_world[TB_MAXAGENTS];
static int   tb_acc_victim[TB_MAXAGENTS];       /* last enemy hit this step, or -1 */
static int   tb_acc_kill_vic[TB_MAXAGENTS];     /* last victim killed, or -1 */
static int   tb_acc_kill_mod[TB_MAXAGENTS];
static int   tb_acc_teamkills[TB_MAXAGENTS];
static int   tb_acc_selfkills[TB_MAXAGENTS];
static int   tb_acc_death_kind[TB_MAXAGENTS];   /* 0 none 1 enemy 2 team 3 self 4 world */
static int   tb_acc_death_by[TB_MAXAGENTS];
static int   tb_acc_death_mod[TB_MAXAGENTS];
static int   tb_tot_pickups[TB_MAXAGENTS];
static int   tb_tot_plants[TB_MAXAGENTS];
/* class procedures (Addendum H item 1: what the next_weapon verb unlocks) */
static int   tb_acc_defuse[TB_MAXAGENTS];
static int   tb_tot_defuse[TB_MAXAGENTS];
static int   tb_acc_constr[TB_MAXAGENTS];
static int   tb_tot_constr[TB_MAXAGENTS];
/*
 * Revives PERFORMED by the agent. ps.persistant[PERS_REVIVE_COUNT] counts
 * revives RECEIVED (g_client.c:3180), which is what pass 2 reported; the
 * procedure the agent EXECUTES is counted here, from a tap on the reviver
 * inside ReviveEntity.
 */
static int   tb_acc_revdone[TB_MAXAGENTS];
static int   tb_tot_revdone[TB_MAXAGENTS];
/*
 * HIT-LOCATION damage split (unguarded). The head-vs-body damage RATIO is
 * scale-invariant, so it separates bug 60 (headshots lose their multiplier)
 * from bug 63 (all damage scaled), which no predicate over mean damage per hit
 * alone can do -- pass 2's G8 exclusion of 60 existed for exactly this reason.
 */
static int   tb_tot_headhits[TB_MAXAGENTS];
static int   tb_tot_headdmg[TB_MAXAGENTS];
static int   tb_tot_bodyhits[TB_MAXAGENTS];
static int   tb_tot_bodydmg[TB_MAXAGENTS];
/* per-shot spread, in milli-degrees, summed over the episode */
static int   tb_spread_sum[TB_MAXAGENTS];
static int   tb_spread_n[TB_MAXAGENTS];

/* previous-step latches used to derive events without extra call-site hooks */
static int   tb_prev_kills[TB_MAXAGENTS];
static int   tb_prev_killed[TB_MAXAGENTS];
static int   tb_prev_hp[TB_MAXAGENTS];
static int   tb_prev_revive[TB_MAXAGENTS];
static char  tb_prev_obj[MAX_STRING_CHARS];

/* ------------------------------------------------------------ public API */

/*
 * True for a client slot the bridge owns. Used by the two guarded hunks in
 * g_client.c and g_main.c; returns 0 whenever the bridge is dormant, so those
 * hunks take their verbatim-original branch on a stock run.
 */
int ThesisCtl_IsControlled(int clientNum)
{
	int i;

	if (!tb_enabled)
	{
		return 0;
	}
	for (i = 0; i < tb_nagents; i++)
	{
		if (tb_agent[i] == clientNum)
		{
			return 1;
		}
	}
	return 0;
}

/* Pinned RNG seed, or 0 for "use the engine's Com_Milliseconds() seed". */
int ThesisCtl_Seed(void)
{
	return tb_seed;
}

/* Fire/hit telemetry taps -- unguarded, identical on clean and armed builds. */
void ThesisCtl_NoteShot(int clientNum)
{
	int i;

	if (!tb_enabled)
	{
		return;
	}
	for (i = 0; i < tb_nagents; i++)
	{
		if (tb_agent[i] == clientNum)
		{
			tb_acc_shots[i]++;
			return;
		}
	}
}

/* 1 enemy, 2 team, 3 self, 4 world, judged from sessionTeam at this instant */
static int TB_Kind(int who, int other)
{
	gentity_t *a, *b;

	if (who == other)
	{
		return 3;
	}
	if (other < 0 || other >= MAX_CLIENTS || who < 0 || who >= MAX_CLIENTS)
	{
		return 4;
	}
	a = &g_entities[who];
	b = &g_entities[other];
	if (!a->inuse || !a->client || !b->inuse || !b->client)
	{
		return 4;
	}
	return (a->client->sess.sessionTeam == b->client->sess.sessionTeam) ? 2 : 1;
}

void ThesisCtl_NoteDamage(int attacker, int target, int damage)
{
	int i, k;

	if (!tb_enabled)
	{
		return;
	}
	for (i = 0; i < tb_nagents; i++)
	{
		if (tb_agent[i] == attacker)
		{
			k = TB_Kind(attacker, target);
			if (k == 3)
			{
				tb_acc_dmg_self[i] += damage;
			}
			else if (k == 2)
			{
				tb_acc_hits_team[i]++;
				tb_acc_dmg_team[i] += damage;
			}
			else if (k == 4)
			{
				tb_acc_dmg_world[i] += damage;
			}
			else if (g_entities[target].health <= 0)
			{
				tb_acc_dmg_corpse[i] += damage;
			}
			else
			{
				tb_acc_hits[i]++;
				tb_acc_dmg_dealt[i] += damage;
				tb_acc_victim[i] = target;
			}
		}
		if (tb_agent[i] == target)
		{
			tb_acc_dmg_taken[i] += damage;
			k = TB_Kind(target, attacker);
			if (k == 1)
			{
				tb_acc_in_enemy[i] += damage;
			}
			else if (k == 2)
			{
				tb_acc_in_team[i] += damage;
			}
			else if (k == 3)
			{
				tb_acc_in_self[i] += damage;
			}
			else
			{
				tb_acc_in_world[i] += damage;
			}
		}
	}
}

/* UFA event honesty: who ended a life, read at player_die with the game's own MOD */
void ThesisCtl_NoteDeath(int victim, int attacker, int mod)
{
	int i, k;

	if (!tb_enabled)
	{
		return;
	}
	k = TB_Kind(victim, attacker);
	for (i = 0; i < tb_nagents; i++)
	{
		if (tb_agent[i] == victim)
		{
			tb_acc_death_kind[i] = k;
			tb_acc_death_by[i]   = (k == 1 || k == 2) ? attacker : -1;
			tb_acc_death_mod[i]  = mod;
			if (k == 3)
			{
				tb_acc_selfkills[i]++;
			}
		}
		else if (tb_agent[i] == attacker)
		{
			if (k == 2)
			{
				tb_acc_teamkills[i]++;
			}
			else if (k == 1)
			{
				tb_acc_kill_vic[i] = victim;
				tb_acc_kill_mod[i] = mod;
			}
		}
	}
}

/*
 * Objective / item event tap -- unguarded, identical on clean and armed
 * builds. kind 0 = item pickup (Touch_Item, g_items.c), 1 = dynamite armed
 * (G_ArmDynamite, g_weapon.c). Both are counted only for agent slots.
 */
void ThesisCtl_NoteEvent(int clientNum, int kind)
{
	int i;

	if (!tb_enabled)
	{
		return;
	}
	for (i = 0; i < tb_nagents; i++)
	{
		if (tb_agent[i] != clientNum)
		{
			continue;
		}
		if (kind == THESIS_EV_PICKUP)
		{
			tb_acc_pickups[i]++;
			tb_tot_pickups[i]++;
		}
		else if (kind == THESIS_EV_PLANT)
		{
			tb_acc_plants[i]++;
			tb_tot_plants[i]++;
		}
		else if (kind == THESIS_EV_DEFUSE)
		{
			tb_acc_defuse[i]++;
			tb_tot_defuse[i]++;
		}
		else if (kind == THESIS_EV_CONSTRUCT)
		{
			tb_acc_constr[i]++;
			tb_tot_constr[i]++;
		}
		else if (kind == THESIS_EV_REVIVE)
		{
			tb_acc_revdone[i]++;
			tb_tot_revdone[i]++;
		}
		return;
	}
}

/*
 * Hit-location damage split -- UNGUARDED, identical on clean and armed builds,
 * counted only for agent slots. `damage` is the authoritative `take` the game
 * is about to subtract from the target's health, and `headshot` is the game's
 * own hitEventType == HIT_HEADSHOT, both read at the single site where the
 * damage is applied (G_DamageExt, g_combat.c).
 */
/*
 * PER-SHOT SPREAD -- UNGUARDED, identical on clean and armed builds. The angle
 * between the shooter's aim vector and the bullet's actual end position is the
 * cone the game rolled for that shot: it is the authoritative spread, read at
 * the one site where the game computes it. Detector 61 reads the MEAN of this
 * per-shot angle; pass 2's per-episode accuracy ratio was too noisy at 60-150
 * shots and false-positived on clean-vs-clean, which is why G9 failed.
 *
 * Writers of the quantity this detector reads, for ORACLES.md: the weapon
 * table's base spread, aimSpreadScale (movement, crouch, airborne),
 * GetWeaponTableData()->spread, bug 61's guarded branch, and -- in the
 * selftest module only -- sabotage route S161 at the caller.
 */
void ThesisCtl_NoteSpread(int clientNum, const vec3_t muzzle,
                          const vec3_t aim, const vec3_t endpos)
{
	int    i;
	vec3_t d;
	float  len, dot;

	if (!tb_enabled)
	{
		return;
	}
	for (i = 0; i < tb_nagents; i++)
	{
		if (tb_agent[i] != clientNum)
		{
			continue;
		}
		VectorSubtract(endpos, muzzle, d);
		len = VectorLength(d);
		if (len < 1.f)
		{
			return;
		}
		VectorScale(d, 1.f / len, d);
		dot = DotProduct(d, aim);
		if (dot > 1.f)
		{
			dot = 1.f;
		}
		if (dot < -1.f)
		{
			dot = -1.f;
		}
		/* accumulate in milli-degrees so the wire stays integer */
		tb_spread_sum[i] += (int)(RAD2DEG(acos(dot)) * 1000.f);
		tb_spread_n[i]++;
		return;
	}
}

void ThesisCtl_NoteHitLoc(int attacker, int damage, int headshot)
{
	int i;

	if (!tb_enabled || damage <= 0)
	{
		return;
	}
	for (i = 0; i < tb_nagents; i++)
	{
		if (tb_agent[i] != attacker)
		{
			continue;
		}
		if (headshot)
		{
			tb_tot_headhits[i]++;
			tb_tot_headdmg[i] += damage;
		}
		else
		{
			tb_tot_bodyhits[i]++;
			tb_tot_bodydmg[i] += damage;
		}
		return;
	}
}

/* ------------------------------------------------------------------- net */

static void TB_Fatal(const char *why)
{
	G_Printf(S_COLOR_RED "thesis_ctl: %s -- bridge disabled\n", why);
	if (tb_conn != TB_INVALID)
	{
		closesocket(tb_conn);
		tb_conn = TB_INVALID;
	}
	if (tb_listener != TB_INVALID)
	{
		closesocket(tb_listener);
		tb_listener = TB_INVALID;
	}
	tb_enabled = 0;
}

static int TB_Listen(int port)
{
	struct sockaddr_in sa;
	int                one = 1;

	tb_listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
	if (tb_listener == TB_INVALID)
	{
		return 0;
	}
	setsockopt(tb_listener, SOL_SOCKET, SO_REUSEADDR, (const char *)&one, sizeof(one));
	Com_Memset(&sa, 0, sizeof(sa));
	sa.sin_family      = AF_INET;
	sa.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
	sa.sin_port        = htons((unsigned short)port);
	if (bind(tb_listener, (struct sockaddr *)&sa, sizeof(sa)) != 0)
	{
		return 0;
	}
	if (listen(tb_listener, 1) != 0)
	{
		return 0;
	}
	return 1;
}

static int TB_Accept(void)
{
	int one = 1;

	tb_conn = accept(tb_listener, NULL, NULL);
	if (tb_conn == TB_INVALID)
	{
		return 0;
	}
	setsockopt(tb_conn, IPPROTO_TCP, TCP_NODELAY, (const char *)&one, sizeof(one));
	return 1;
}

static int TB_SendLine(const char *s)
{
	int len = strlen(s);
	int off = 0;

	while (off < len)
	{
		int n = send(tb_conn, s + off, len - off, 0);

		if (n <= 0)
		{
			if (n < 0 && errno == EINTR)
			{
				continue;
			}
			return 0;
		}
		off += n;
	}
	return 1;
}

/* blocking read of one '\n'-terminated line -- this is the lockstep barrier */
static int TB_RecvLine(char *out, int outsz)
{
	for ( ;; )
	{
		int i, n;

		for (i = 0; i < tb_rxlen; i++)
		{
			if (tb_rx[i] == '\n')
			{
				int cp = i < outsz - 1 ? i : outsz - 1;

				Com_Memcpy(out, tb_rx, cp);
				out[cp] = '\0';
				memmove(tb_rx, tb_rx + i + 1, tb_rxlen - i - 1);
				tb_rxlen -= i + 1;
				return 1;
			}
		}
		if (tb_rxlen >= TB_RXBUF)
		{
			tb_rxlen = 0;
			return 0;
		}
		n = recv(tb_conn, tb_rx + tb_rxlen, TB_RXBUF - tb_rxlen, 0);
		if (n <= 0)
		{
			if (n < 0 && errno == EINTR)
			{
				continue;
			}
			return 0;
		}
		tb_rxlen += n;
	}
}

/* ------------------------------------------------------- agent lifecycle */

/*
 * Join the agent to a team with a class through the STOCK join path
 * (SetTeam, g_cmds.c:1478) -- the same call Cmd_Team_f makes for a human and
 * the Omni-bot interface makes for a bot. No gameplay is authored here.
 */
static void TB_JoinTeam(int idx)
{
	gentity_t *ent = &g_entities[tb_agent[idx]];
	int        pc  = tb_class[idx];

	if (!ent->client)
	{
		return;
	}
	if (pc < PC_SOLDIER || pc > PC_COVERTOPS)
	{
		pc = PC_SOLDIER;
	}

	ent->client->sess.latchPlayerType = pc;
	ent->client->sess.playerType      = pc;

	/* WP_NONE for both weapons makes SetTeam pick the class default loadout */
	SetTeam(ent, tb_teamstr, qtrue, WP_NONE, WP_NONE, qtrue);
}

static void TB_SpawnAgents(void)
{
	int  i;
	char userinfo[MAX_INFO_STRING];

	/*
	 * IDEMPOTENT ACROSS map_restart. ET keeps clients connected through a
	 * restart, so if our slot is still live we re-join it instead of
	 * allocating a second one (which would leak a client slot per episode).
	 */
	if (tb_have_slots)
	{
		int live = 0;

		for (i = 0; i < tb_nagents; i++)
		{
			gentity_t *ent = &g_entities[tb_agent[i]];

			if (ent->inuse && ent->client &&
			    ent->client->pers.connected == CON_CONNECTED)
			{
				TB_JoinTeam(i);
				live++;
			}
		}
		if (live == tb_nagents)
		{
			G_Printf("thesis_ctl: re-attached to %i agent slot(s) after restart\n", live);
			tb_spawned = 1;
			return;
		}
	}

	for (i = 0; i < tb_nagents; i++)
	{
		int   cn = trap_BotAllocateClient(0);
		char *denied;

		if (cn < 0)
		{
			G_Printf(S_COLOR_RED "thesis_ctl: no free client slot for agent %i\n", i);
			tb_nagents = i;
			break;
		}
		/* register BEFORE ClientConnect: the Omni-bot hand-off guard reads this */
		tb_agent[i] = cn;

		userinfo[0] = '\0';
		Info_SetValueForKey(userinfo, "name", va("agent%i", i));
		Info_SetValueForKey(userinfo, "rate", "25000");
		Info_SetValueForKey(userinfo, "snaps", "20");
		Info_SetValueForKey(userinfo, "ip", "localhost");
		Info_SetValueForKey(userinfo, "cl_guid", va("THESISAGENT%02i%*s", cn, 11, ""));
		trap_SetUserinfo(cn, userinfo);

		/*
		 * isBot must be qtrue: it is what sets SVF_BOT and ent->inuse
		 * (g_client.c:2514-2517), without which a client with no netchan is
		 * unusable. The Omni-bot notification is suppressed for this slot by
		 * the guarded hunk at g_client.c:2558 so the bot library never claims
		 * the agent and never overwrites its usercmds.
		 */
		denied = ClientConnect(cn, qtrue, qtrue);
		if (denied)
		{
			G_Printf(S_COLOR_RED "thesis_ctl: agent %i rejected: %s\n", i, denied);
			tb_nagents = i;
			break;
		}
		ClientBegin(cn);
		TB_JoinTeam(i);
		G_Printf("thesis_ctl: agent %i is client %i (team %s, class %i)\n",
		         i, cn, tb_teamstr, tb_class[i]);
	}
	tb_spawned    = 1;
	tb_have_slots = (tb_nagents > 0);
}

/* ------------------------------------------------------ state serialiser */

#define TB_EMIT(...)  do { Com_sprintf(p, cap, __VA_ARGS__); \
			   used = strlen(p); p += used; cap -= used; } while (0)

/*
 * ET configstrings are backslash-delimited info strings, and a raw backslash is
 * not a legal JSON escape. Copy one out with '\' and '"' escaped so the whole
 * CS_MULTI_OBJECTIVE string can be shipped verbatim inside a JSON string.
 */
static void TB_JsonEscape(const char *in, char *out, int outsz)
{
	int o = 0;

	for ( ; *in && o < outsz - 3; in++)
	{
		if (*in == '\\' || *in == '"')
		{
			out[o++] = '\\';
			out[o++] = *in;
		}
		else if ((unsigned char)*in >= 0x20)
		{
			out[o++] = *in;
		}
	}
	out[o] = '\0';
}

/* line-of-sight test from the agent's eye to another client's centre */
static int TB_CanSee(gentity_t *self, gentity_t *other)
{
	trace_t tr;
	vec3_t  start, end;

	VectorCopy(self->client->ps.origin, start);
	start[2] += self->client->ps.viewheight;
	VectorCopy(other->client->ps.origin, end);
	end[2] += other->client->ps.viewheight;

	if (!trap_InPVS(start, end))
	{
		return 0;
	}
	trap_Trace(&tr, start, NULL, NULL, end, self->s.number, CONTENTS_SOLID);
	return (tr.fraction == 1.0f) ? 1 : 0;
}

static int TB_AppendAgent(char *p, int cap, int idx)
{
	gentity_t     *ent = &g_entities[tb_agent[idx]];
	gclient_t     *cl;
	playerState_t *ps;
	int            ammo = 0, clip = 0, i, xp = 0, used, tb_carried = 0;

	/* not spawned yet (warm-up, or mid map_restart): report a dead placeholder
	 * rather than reading an unallocated slot */
	if (!tb_spawned || !ent->inuse || !ent->client)
	{
		Com_sprintf(p, cap, "{\"i\":%i,\"alive\":0,\"limbo\":0,\"spawned\":0}", idx);
		return strlen(p);
	}
	cl = ent->client;
	ps = &cl->ps;

	if (ps->weapon > 0 && ps->weapon < WP_NUM_WEAPONS)
	{
		ammo = ps->ammo[GetWeaponTableData(ps->weapon)->ammoIndex];
		clip = ps->ammoclip[GetWeaponTableData(ps->weapon)->clipIndex];
	}
	/* v3w: how many weapons this client actually carries, from the same
	 * authoritative bit array the weapon-change path validates against */
	for (i = 1; i < WP_NUM_WEAPONS; i++)
	{
		if (COM_BitCheck(ps->weapons, i))
		{
			tb_carried++;
		}
	}
	for (i = 0; i < SK_NUM_SKILLS; i++)
	{
		xp += cl->sess.skillpoints[i];
	}

	Com_sprintf(p, cap,
	            "{\"i\":%i,\"cn\":%i,\"alive\":%i,\"limbo\":%i,"
	            "\"pos\":[%.1f,%.1f,%.1f],\"vel\":[%.1f,%.1f,%.1f],"
	            "\"ang\":[%.1f,%.1f],\"hp\":%i,\"hpmax\":%i,"
	            "\"team\":%i,\"class\":%i,\"weapon\":%i,\"ammo\":%i,\"clip\":%i,"
	            "\"onground\":%i,\"sprint\":%i,\"score\":%i,\"xp\":%i,"
	            "\"kills\":%i,\"deaths\":%i,\"revives\":%i,"
	            "\"shots\":%i,\"hits\":%i,\"dmg_out\":%i,\"dmg_in\":%i,"
	            "\"d_kills\":%i,\"d_deaths\":%i,\"d_revives\":%i",
	            idx, tb_agent[idx],
	            (ps->pm_type == PM_NORMAL && ent->health > 0) ? 1 : 0,
	            (ps->pm_flags & PMF_LIMBO) ? 1 : 0,
	            ps->origin[0], ps->origin[1], ps->origin[2],
	            ps->velocity[0], ps->velocity[1], ps->velocity[2],
	            ps->viewangles[YAW], ps->viewangles[PITCH],
	            ps->stats[STAT_HEALTH], ps->stats[STAT_MAX_HEALTH],
	            (int)cl->sess.sessionTeam, (int)cl->sess.playerType,
	            ps->weapon, ammo, clip,
	            (ps->groundEntityNum != ENTITYNUM_NONE) ? 1 : 0,
	            ps->stats[STAT_SPRINTTIME],
	            ps->persistant[PERS_SCORE], xp,
	            cl->sess.kills, ps->persistant[PERS_KILLED],
	            ps->persistant[PERS_REVIVE_COUNT],
	            tb_acc_shots[idx], tb_acc_hits[idx],
	            tb_acc_dmg_dealt[idx], tb_acc_dmg_taken[idx],
	            tb_acc_kills[idx], tb_acc_deaths[idx], tb_acc_revives[idx]);
	used = strlen(p);
	Com_sprintf(p + used, cap - used,
	            ",\"crouch\":%i,\"d_pickups\":%i,\"pickups\":%i,"
	            "\"d_plants\":%i,\"plants\":%i,\"wswitch\":%i,\"nweap\":%i,"
	            "\"wwant\":%i,\"d_defuse\":%i,\"defuses\":%i,"
	            "\"d_constr\":%i,\"constructs\":%i,"
	            "\"d_revdone\":%i,\"revdone\":%i,"
	            "\"headhits\":%i,\"headdmg\":%i,\"bodyhits\":%i,\"bodydmg\":%i,"
	            "\"spread_mdeg\":%i,\"spread_n\":%i,"
	            /* PASS 4, UNGUARDED. `client->combatState` is stock ET state
	             * (set in G_DamageExt at g_combat.c:1479-1482, cooled back to
	             * COMBATSTATE_COLD on the 45-second battle-sense timer at
	             * g_active.c:1473). Detector 65 needs it because the cause it
	             * watches is conditioned on the same latch: without it a
	             * detector window spans cool-downs during which regeneration
	             * legitimately resumes. Reported for every body, clean and
	             * armed alike. */
	            "\"cstate\":%i,\"eflags\":%i,\"vh\":%i,\"pmf\":%i",
	            tb_crouch[idx], tb_acc_pickups[idx], tb_tot_pickups[idx],
	            tb_acc_plants[idx], tb_tot_plants[idx],
	            tb_wswitch[idx], tb_carried, tb_wwant[idx],
	            tb_acc_defuse[idx], tb_tot_defuse[idx],
	            tb_acc_constr[idx], tb_tot_constr[idx],
	            tb_acc_revdone[idx], tb_tot_revdone[idx],
	            tb_tot_headhits[idx], tb_tot_headdmg[idx],
	            tb_tot_bodyhits[idx], tb_tot_bodydmg[idx],
	            tb_spread_sum[idx], tb_spread_n[idx],
	            (int)cl->combatState, ps->eFlags, ps->viewheight, ps->pm_flags);
	used = strlen(p);
	Com_sprintf(p + used, cap - used,
	            ",\"h_team\":%i,\"d_team\":%i,\"d_self\":%i,\"d_corpse\":%i,\"d_world\":%i,"
	            "\"in_enemy\":%i,\"in_team\":%i,\"in_self\":%i,\"in_world\":%i,"
	            "\"vic\":%i,\"k_vic\":%i,\"k_mod\":%i,\"d_tk\":%i,\"d_sk\":%i,"
	            "\"dth\":%i,\"dth_by\":%i,\"dth_mod\":%i,"
	            "\"rays\":[",
	            tb_acc_hits_team[idx], tb_acc_dmg_team[idx], tb_acc_dmg_self[idx],
	            tb_acc_dmg_corpse[idx], tb_acc_dmg_world[idx],
	            tb_acc_in_enemy[idx], tb_acc_in_team[idx], tb_acc_in_self[idx], tb_acc_in_world[idx],
	            tb_acc_victim[idx], tb_acc_kill_vic[idx], tb_acc_kill_mod[idx],
	            tb_acc_teamkills[idx], tb_acc_selfkills[idx],
	            tb_acc_death_kind[idx], tb_acc_death_by[idx], tb_acc_death_mod[idx]);
	used = strlen(p);

	/* clearance probes, agent frame, in world units (TB_RAYLEN = clear) */
	for (i = 0; i < TB_NRAYS; i++)
	{
		trace_t tr;
		vec3_t  ang, fwd, start, end, mins = { -10, -10, -8 }, maxs = { 10, 10, 8 };

		VectorCopy(ps->origin, start);
		start[2] += 28.f;                     /* waist height, above steps */
		ang[PITCH] = 0.f;
		ang[YAW]   = AngleMod(ps->viewangles[YAW] + tb_ray_yaw[i]);
		ang[ROLL]  = 0.f;
		AngleVectors(ang, fwd, NULL, NULL);
		VectorMA(start, TB_RAYLEN, fwd, end);
		trap_Trace(&tr, start, mins, maxs, end, ent->s.number,
		           CONTENTS_SOLID | CONTENTS_PLAYERCLIP);
		Com_sprintf(p + used, cap - used, "%s%.0f", i ? "," : "",
		            tr.fraction * TB_RAYLEN);
		used = strlen(p);
	}
	Com_sprintf(p + used, cap - used, "]}");
	return strlen(p);
}

static void TB_BuildState(void)
{
	int   i, n;
	char *p   = tb_tx;
	int   cap = TB_TXBUF;
	int   used;
	char  objcs[MAX_STRING_CHARS];
	char  objesc[MAX_STRING_CHARS * 2];
	char  nameesc[64];

	trap_GetConfigstring(CS_MULTI_OBJECTIVE, objcs, sizeof(objcs));

	TB_EMIT("{\"step\":%i,\"time\":%i,\"gamestate\":%i,\"agents\":[",
	        tb_steps, level.time, g_gamestate.integer);

	for (i = 0; i < tb_nagents; i++)
	{
		if (i)
		{
			TB_EMIT(",");
		}
		used = TB_AppendAgent(p, cap, i);
		p   += used;
		cap -= used;
	}

	/* ---- other players, with an authoritative line-of-sight flag -------- */
	TB_EMIT("],\"players\":[");
	n = 0;
	for (i = 0; i < level.maxclients; i++)
	{
		gentity_t *e = &g_entities[i];
		gentity_t *self;

		if (!e->inuse || !e->client)
		{
			continue;
		}
		if (ThesisCtl_IsControlled(i))
		{
			continue;
		}
		if (e->client->sess.sessionTeam != TEAM_AXIS &&
		    e->client->sess.sessionTeam != TEAM_ALLIES)
		{
			continue;
		}
		if (cap < 240)
		{
			break;
		}
		self = tb_spawned ? &g_entities[tb_agent[0]] : NULL;
		TB_EMIT("%s{\"cn\":%i,\"pos\":[%.0f,%.0f,%.0f],\"hp\":%i,\"team\":%i,"
		        "\"class\":%i,\"alive\":%i,\"wounded\":%i,\"visible\":%i,\"ef\":%i}",
		        n ? "," : "", i,
		        e->client->ps.origin[0], e->client->ps.origin[1], e->client->ps.origin[2],
		        e->client->ps.stats[STAT_HEALTH],
		        (int)e->client->sess.sessionTeam,
		        (int)e->client->sess.playerType,
		        (e->health > 0 && !(e->client->ps.pm_flags & PMF_LIMBO)) ? 1 : 0,
		        /* revivable: down but not yet gone to limbo -- a medic's
		         * syringe target (ReviveEntity, g_weapon.c:341) */
		        (e->health <= 0 && !(e->client->ps.pm_flags & PMF_LIMBO)) ? 1 : 0,
		        (self && self->inuse && self->client && e->health > 0)
		        ? TB_CanSee(self, e) : 0,
		        e->client->ps.eFlags);
		n++;
	}

	/* ---- objective info displays: position + who holds them ------------- */
	TB_EMIT("],\"objectives\":[");
	n = 0;
	for (i = MAX_CLIENTS; i < level.num_entities && n < TB_MAXOBJ; i++)
	{
		gentity_t *e = &g_entities[i];
		vec3_t     opos;

		if (!e->inuse || e->s.eType != ET_OID_TRIGGER)
		{
			continue;
		}
		if (cap < 200)
		{
			break;
		}
		/*
		 * An OID trigger is a brush entity: its currentOrigin is (0,0,0) and
		 * the place a player must reach is the centre of its linked bounding
		 * box. Reading r.absmin/absmax is the authoritative position of the
		 * trigger volume, not a reconstruction.
		 */
		VectorCopy(e->r.currentOrigin, opos);
		if (!opos[0] && !opos[1] && !opos[2])
		{
			VectorAdd(e->r.absmin, e->r.absmax, opos);
			VectorScale(opos, 0.5f, opos);
		}
		TB_JsonEscape(e->message ? e->message : "", nameesc, sizeof(nameesc));
		TB_EMIT("%s{\"n\":%i,\"pos\":[%.0f,%.0f,%.0f],\"team\":%i,"
		        "\"spawnflags\":%i,\"count\":%i,\"name\":\"%s\"}",
		        n ? "," : "", i, opos[0], opos[1], opos[2],
		        (int)e->s.teamNum, e->spawnflags, e->count, nameesc);
		n++;
	}

	/*
	 * The authoritative objective state machine: configstring CS_MULTI_OBJECTIVE
	 * carries keys x1..xN (axis) / a1..aN (allies) with values
	 * 0 = default, 1 = complete, 2 = failed, written by the map script action
	 * wm_objective_status (g_script_actions.c:3451-3453). Shipped verbatim so
	 * the Python side can diff it into objective events.
	 */
	TB_JsonEscape(objcs, objesc, sizeof(objesc));
	TB_EMIT("],\"obj_cs\":\"%s\",\"obj_changed\":%i,\"fired\":{",
	        objesc, strcmp(objcs, tb_prev_obj) ? 1 : 0);

	/* the direct causal oracle: how many times each armed defect executed */
	n = 0;
	for (i = 0; i < THESIS_GATE_MAXBUG; i++)
	{
		if (thesis_fire_count[i] && cap > 48)
		{
			TB_EMIT("%s\"%i\":%li", n ? "," : "", i, thesis_fire_count[i]);
			n++;
		}
	}
	/* ... and, per section 1.5 rule 4, how many of those firings were caused
	 * by an agent body rather than by a bot or by the map script. */
	TB_EMIT("},\"fired_ag\":{");
	n = 0;
	for (i = 0; i < THESIS_GATE_MAXBUG; i++)
	{
		if (thesis_fire_agent[i] && cap > 48)
		{
			TB_EMIT("%s\"%i\":%li", n ? "," : "", i, thesis_fire_agent[i]);
			n++;
		}
	}
	TB_EMIT("}}\n");

	Q_strncpyz(tb_prev_obj, objcs, sizeof(tb_prev_obj));
	(void)used;
}

/* ------------------------------------------------------------- action in */

/*
 * One agent's action:
 *   fwd right up dyaw dpitch buttons wbuttons weapon [flags]
 * `flags` is the v3 extension (TB_F_*) and is OPTIONAL: a controller speaking
 * the original eight-field v1 line leaves it at 0 and gets v1 behaviour.
 */
/*
 * v3w: the next weapon this client ACTUALLY OWNS, resolved server-side from
 * ps->weapons so that no arm needs game knowledge to use the verb. Scan order
 * is the engine's own weapon enumeration, wrapping once; the current weapon is
 * returned only when it is the only one carried (the verb is then a no-op).
 * Reads ps->weapons, the same authoritative bit array PM_BeginWeaponChange
 * validates against; writes nothing.
 */
static int TB_NextCarriedWeapon(gclient_t *cl)
{
	int w, i;

	if (!cl)
	{
		return 0;
	}
	for (i = 1; i < WP_NUM_WEAPONS; i++)
	{
		w = (cl->ps.weapon + i) % WP_NUM_WEAPONS;
		if (w <= WP_NONE)
		{
			continue;
		}
		if (COM_BitCheck(cl->ps.weapons, w))
		{
			return w;
		}
	}
	return 0;
}

static void TB_ParseAction(int idx, const char *tok)
{
	tb_act_t *a = &tb_act[idx];
	int       was_crouch_req = a->flags & TB_F_CROUCH;
	int       was_wep_req    = a->flags & TB_F_NEXTWEP;

	a->fwd     = 0;
	a->rgt     = 0;
	a->up      = 0;
	a->dyaw    = 0.f;
	a->dpitch  = 0.f;
	a->buttons = 0;
	a->wbutton = 0;
	a->weapon  = 0;
	a->flags   = 0;
	sscanf(tok, "%i %i %i %f %f %i %i %i %i",
	       &a->fwd, &a->rgt, &a->up, &a->dyaw, &a->dpitch,
	       &a->buttons, &a->wbutton, &a->weapon, &a->flags);

	/* crouch is a TOGGLE: it flips on the rising edge of the request bit, so
	 * holding the crouch action down does not chatter. */
	if ((a->flags & TB_F_CROUCH) && !was_crouch_req)
	{
		tb_crouch[idx] = !tb_crouch[idx];
	}

	/* v3w NEXT_WEAPON, edge-triggered for the same reason as crouch: holding
	 * the verb would otherwise cycle the whole kit inside one control step. */
	if ((a->flags & TB_F_NEXTWEP) && !was_wep_req)
	{
		gentity_t *ent = &g_entities[tb_agent[idx]];

		if (ent->inuse && ent->client && ent->client->ps.stats[STAT_HEALTH] > 0)
		{
			tb_wwant[idx] = TB_NextCarriedWeapon(ent->client);
		}
	}
}

/*
 * Nearest enemy that passes the bridge's own server-side visibility test.
 * Used by the v3 aim macro; the SAME routine backs the `visible` flag every
 * arm reads in the state line, so no arm can see an enemy the macro cannot
 * aim at, or vice versa.
 */
static gentity_t *TB_NearestVisibleEnemy(gentity_t *self)
{
	gentity_t *best = NULL;
	float      bestd = 0.f;
	int        i;

	if (!self->inuse || !self->client)
	{
		return NULL;
	}
	for (i = 0; i < level.maxclients; i++)
	{
		gentity_t *e = &g_entities[i];
		vec3_t     d;
		float      len;

		if (!e->inuse || !e->client || e == self)
		{
			continue;
		}
		if (ThesisCtl_IsControlled(i))
		{
			continue;
		}
		if (e->client->sess.sessionTeam == self->client->sess.sessionTeam)
		{
			continue;
		}
		if (e->client->sess.sessionTeam != TEAM_AXIS &&
		    e->client->sess.sessionTeam != TEAM_ALLIES)
		{
			continue;
		}
		if (e->health <= 0)
		{
			continue;
		}
		if (!TB_CanSee(self, e))
		{
			continue;
		}
		VectorSubtract(e->client->ps.origin, self->client->ps.origin, d);
		len = VectorLength(d);
		if (!best || len < bestd)
		{
			best  = e;
			bestd = len;
		}
	}
	return best;
}

/*
 * Push the held action as one usercmd_t. Mirrors UpdateBotInput
 * (etbot/g_etbot_interface.cpp:2302-2558) field for field, including the
 * delta_angles correction botlib uses.
 *
 * Pass 3 (ruling R10): every view change, the discrete turn and pitch verbs as
 * well as the contract 1.1 look rate, is spread evenly over the step's kticks
 * sub-frames (delta / kticks on each), so the total per control step is the
 * same whatever kticks is set to and no sub-frame snaps.
 */
static void TB_PushCmd(int idx, int first_subframe)
{
	usercmd_t  cmd;
	gentity_t *ent = &g_entities[tb_agent[idx]];
	gclient_t *cl  = ent->client;
	tb_act_t  *a   = &tb_act[idx];
	float      yaw, pitch;

	if (!cl)
	{
		return;
	}

	Com_Memset(&cmd, 0, sizeof(cmd));
	cmd.identClient = tb_agent[idx];
	cmd.serverTime  = level.time;
	cmd.forwardmove = (signed char)a->fwd;
	cmd.rightmove   = (signed char)a->rgt;
	cmd.upmove      = (signed char)a->up;

	/*
	 * RESPAWN INPUT. A dead ET player is not respawned by a timer: g_active.c
	 * :1600-1611 only moves a corpse into limbo when `ucmd->upmove > 0` -- the
	 * stock "press jump to respawn" keypress -- or when g_forcerespawn is a
	 * positive timeout. With g_forcerespawn -1 (instant respawn out of limbo)
	 * neither fires, so without this the agent would lie dead for the rest of
	 * the episode. This presses the same key a human presses; it adds no
	 * gameplay and is only reachable while the agent is already dead.
	 */
	if (cl->ps.stats[STAT_HEALTH] <= 0 && !(cl->ps.pm_flags & PMF_LIMBO))
	{
		/* Pass 3: the automatic press is an opt-in diagnostic only. By default
		 * the policy's own jump (upmove from the action) reaches limbo, as a
		 * human's keypress does, and a body that never presses it stays down
		 * for a medic, as in the shipped game. */
		if (tb_respawn_jump)
		{
			cmd.upmove = 127;
		}
	}
	else if (tb_crouch[idx] || (a->flags & TB_F_CROUCHHOLD))
	{
		/* v3 CROUCH: the stock duck input is ucmd->upmove < 0
		 * (PM_CheckDuck, bg_pmove.c:2046). Only applied while alive so it can
		 * never fight the respawn keypress above. */
		cmd.upmove = -127;
	}
	cmd.buttons     = a->buttons;
	cmd.wbuttons    = a->wbutton;
	cmd.weapon      = a->weapon ? a->weapon : cl->ps.weapon;

	/*
	 * v3w NEXT_WEAPON. The request is held until the stock weapon-change state
	 * machine actually completes it (it refuses while reloading, firing or
	 * holding a primed grenade) or until the weapon is no longer carried.
	 */
	if (tb_wwant[idx])
	{
		if (cl->ps.weapon == tb_wwant[idx])
		{
			tb_wswitch[idx]++;
			tb_wwant[idx] = 0;
		}
		else if (!COM_BitCheck(cl->ps.weapons, tb_wwant[idx])
		         || cl->ps.stats[STAT_HEALTH] <= 0)
		{
			tb_wwant[idx] = 0;
		}
		else
		{
			cmd.weapon = tb_wwant[idx];
		}
	}

	/*
	 * v3 ACTIVATE is EDGE-triggered in the stock game
	 * (g_active.c:711/720 test buttons & ~oldbuttons), so it is delivered on
	 * the first sub-frame only. Holding it across a whole control step would
	 * make every repeat of the action a no-op.
	 */
	if (!first_subframe)
	{
		cmd.buttons &= ~BUTTON_ACTIVATE;
	}

	{
		/*
		 * UFA contract 1.1 LOOK (ruling R10). The step's view change is spread
		 * evenly over its kticks sub-frames: sub-frame k (0 based) commands the
		 * step-start view plus (k + 1) / kticks of the delta, so the view never
		 * moves more than delta / kticks in one server frame. The base is taken
		 * once, at the first sub-frame, so a stale ps read cannot drop a share.
		 */
		float frac;

		if (first_subframe)
		{
			tb_look_base[idx][0] = cl->ps.viewangles[YAW];
			tb_look_base[idx][1] = AngleNormalize180(cl->ps.viewangles[PITCH]);
		}
		else
		{
			/*
			 * Pass 3: the game itself moved the view inside this step (a spawn
			 * or respawn sets the spawn point's angles, prone clamps the range).
			 * Re-base on the game's view so the remaining shares apply from
			 * there instead of overwriting it with the stale step-start view.
			 * The margin admits a one sub-frame ps lag without re-basing.
			 */
			float share = (float)tb_subframe / (float)tb_kticks;
			float tol_y = fabs(a->dyaw) / (float)tb_kticks + 2.f;
			float tol_p = fabs(a->dpitch) / (float)tb_kticks + 2.f;
			float vy    = cl->ps.viewangles[YAW];
			float vp    = AngleNormalize180(cl->ps.viewangles[PITCH]);

			if (fabs(AngleNormalize180(vy - tb_look_last[idx][0])) > tol_y
			    || fabs(vp - tb_look_last[idx][1]) > tol_p)
			{
				tb_look_base[idx][0] = vy - a->dyaw * share;
				tb_look_base[idx][1] = vp - a->dpitch * share;
			}
		}
		frac  = (float)(tb_subframe + 1) / (float)tb_kticks;
		yaw   = AngleMod(tb_look_base[idx][0] + a->dyaw * frac);
		pitch = tb_look_base[idx][1] + a->dpitch * frac;
	}

	/*
	 * v3 AIM MACRO. Sets the view angles at the nearest visible enemy's upper
	 * chest for the duration of this control step (recomputed each sub-frame
	 * so a moving target is tracked). The macro AIMS ONLY -- it presses no
	 * button; firing costs a separate action, which also happens to be what
	 * ET's PM_Weapon state machine needs (the attack button must be released
	 * between shots). Available to EVERY arm, random included.
	 */
	if (a->flags & TB_F_AIMFOE)
	{
		gentity_t *foe = TB_NearestVisibleEnemy(ent);

		if (foe)
		{
			vec3_t eye, tgt, dir, ang;

			VectorCopy(cl->ps.origin, eye);
			eye[2] += cl->ps.viewheight;
			VectorCopy(foe->client->ps.origin, tgt);
			tgt[2] += (float)foe->client->ps.viewheight * 0.75f;
			VectorSubtract(tgt, eye, dir);
			vectoangles(dir, ang);
			yaw   = AngleMod(ang[YAW]);
			pitch = AngleNormalize180(ang[PITCH]);
		}
	}

	if (pitch > 89.f)
	{
		pitch = 89.f;
	}
	if (pitch < -89.f)
	{
		pitch = -89.f;
	}

	tb_look_last[idx][0] = yaw;
	tb_look_last[idx][1] = pitch;
	cmd.angles[YAW]   = ANGLE2SHORT(yaw) - cl->ps.delta_angles[YAW];
	cmd.angles[PITCH] = ANGLE2SHORT(pitch) - cl->ps.delta_angles[PITCH];
	cmd.angles[ROLL]  = 0;

	trap_BotUserCommand(tb_agent[idx], &cmd);
}

/* --------------------------------------------------------- step bookkeeping */

static void TB_StepReset(void)
{
	int i;

	for (i = 0; i < tb_nagents; i++)
	{
		gentity_t *ent = &g_entities[tb_agent[i]];

		tb_acc_shots[i]     = 0;
		tb_acc_hits[i]      = 0;
		tb_acc_dmg_dealt[i] = 0;
		tb_acc_dmg_taken[i] = 0;
		tb_acc_kills[i]     = 0;
		tb_acc_deaths[i]    = 0;
		tb_acc_revives[i]   = 0;
		tb_acc_pickups[i]   = 0;
		tb_acc_plants[i]    = 0;
		tb_acc_defuse[i]    = 0;
		tb_acc_constr[i]    = 0;
		tb_acc_revdone[i]   = 0;
		tb_acc_hits_team[i] = 0;
		tb_acc_dmg_team[i]  = 0;
		tb_acc_dmg_self[i]  = 0;
		tb_acc_dmg_corpse[i] = 0;
		tb_acc_dmg_world[i] = 0;
		tb_acc_in_enemy[i]  = 0;
		tb_acc_in_team[i]   = 0;
		tb_acc_in_self[i]   = 0;
		tb_acc_in_world[i]  = 0;
		tb_acc_victim[i]    = -1;
		tb_acc_kill_vic[i]  = -1;
		tb_acc_kill_mod[i]  = 0;
		tb_acc_teamkills[i] = 0;
		tb_acc_selfkills[i] = 0;
		tb_acc_death_kind[i] = 0;
		tb_acc_death_by[i]  = -1;
		tb_acc_death_mod[i] = 0;

		if (ent->inuse && ent->client)
		{
			tb_prev_kills[i]  = (int)ent->client->sess.kills;
			tb_prev_killed[i] = ent->client->ps.persistant[PERS_KILLED];
			tb_prev_revive[i] = ent->client->ps.persistant[PERS_REVIVE_COUNT];
			tb_prev_hp[i]     = ent->client->ps.stats[STAT_HEALTH];
		}
	}
}

static void TB_StepLatch(void)
{
	int i;

	for (i = 0; i < tb_nagents; i++)
	{
		gentity_t *ent = &g_entities[tb_agent[i]];

		if (!ent->inuse || !ent->client)
		{
			continue;
		}
		tb_acc_kills[i]   = (int)ent->client->sess.kills - tb_prev_kills[i];
		tb_acc_deaths[i]  = ent->client->ps.persistant[PERS_KILLED] - tb_prev_killed[i];
		tb_acc_revives[i] = ent->client->ps.persistant[PERS_REVIVE_COUNT] - tb_prev_revive[i];
		if (tb_acc_kills[i] < 0)
		{
			tb_acc_kills[i] = 0;
		}
		if (tb_acc_deaths[i] < 0)
		{
			tb_acc_deaths[i] = 0;
		}
		if (tb_acc_revives[i] < 0)
		{
			tb_acc_revives[i] = 0;
		}
	}
}

/* ------------------------------------------------------------- lifecycle */

void ThesisCtl_Init(void)
{
	int  port = trap_Cvar_VariableIntegerValue("thesis_port");
	int  n    = trap_Cvar_VariableIntegerValue("thesis_agents");
	int  k    = trap_Cvar_VariableIntegerValue("thesis_kticks");
	int  i;
	char buf[16];
	char bugbuf[128];

	tb_spawned = 0;
	tb_prev_obj[0] = '\0';
	for (i = 0; i < TB_MAXAGENTS; i++)
	{
		tb_crouch[i]       = 0;
		tb_tot_pickups[i]  = 0;
		tb_tot_plants[i]   = 0;
		tb_tot_defuse[i]   = 0;
		tb_tot_constr[i]   = 0;
		tb_tot_revdone[i]  = 0;
		tb_tot_headhits[i] = 0;
		tb_tot_headdmg[i]  = 0;
		tb_tot_bodyhits[i] = 0;
		tb_tot_bodydmg[i]  = 0;
		tb_spread_sum[i]   = 0;
		tb_spread_n[i]     = 0;
		tb_wwant[i]        = 0;
		tb_wswitch[i]      = 0;
		tb_act[i].flags    = 0;
	}
	/*
	 * tb_subframe is deliberately NOT reset here. G_InitGame runs again on
	 * every map_restart, which can land in the MIDDLE of a control step; the
	 * step must still finish and emit exactly one state line, or the
	 * controller waits for a reply that never comes while the game waits for
	 * an action that never comes. One recv, one send, always.
	 */

	tb_seed = trap_Cvar_VariableIntegerValue("thesis_seed");

	/* arm the per-episode bug set; empty cvar => fully dormant, stock game */
	trap_Cvar_VariableStringBuffer("thesis_bugs", bugbuf, sizeof(bugbuf));
	thesis_gate_set(bugbuf);
	if (bugbuf[0])
	{
		G_Printf("thesis_ctl: armed bug set [%s]\n", bugbuf);
	}

#ifdef THESIS_SABOTAGE
	/*
	 * SABOTAGE ROUTES (section 1.5 rule 2). Compiled in ONLY when the module
	 * is built with -DTHESIS_SABOTAGE. The evaluation binary contains neither
	 * this read nor any sabotage branch nor the cvar name -- verified with
	 * `strings qagame.mp.x86_64.so | grep -c thesis_sabotage` == 0.
	 */
	trap_Cvar_VariableStringBuffer("thesis_sabotage", bugbuf, sizeof(bugbuf));
	thesis_sab_set(bugbuf);
	if (bugbuf[0])
	{
		G_Printf("thesis_ctl: SABOTAGE set [%s] (selftest binary only)\n",
		         bugbuf);
	}
#endif

	if (port <= 0)
	{
		tb_enabled = 0;
		tb_nagents = 0;
		return;     /* DORMANT: stock ET: Legacy from here on */
	}

	/*
	 * EPISODE RESET. G_InitGame runs again on every map_restart / map change.
	 * The control socket must SURVIVE that: re-listening would fail on an
	 * already-bound port and would strand the controller. So when a connection
	 * is already up we keep it, and only the per-episode state above is reset
	 * -- the agents are re-spawned lazily by ThesisCtl_PreFrame.
	 */
	if (tb_conn != TB_INVALID)
	{
		G_Printf("thesis_ctl: level reinitialised, controller still attached\n");
		tb_enabled = 1;
		return;
	}

	tb_enabled = 0;
	tb_rxlen   = 0;
	tb_nagents = 0;

	if (n <= 0)
	{
		n = 1;
	}
	if (n > TB_MAXAGENTS)
	{
		n = TB_MAXAGENTS;
	}
	tb_nagents = n;
	tb_kticks  = (k > 0) ? k : 4;
	tb_respawn_jump = trap_Cvar_VariableIntegerValue("thesis_respawn_jump") ? 1 : 0;

	trap_Cvar_VariableStringBuffer("thesis_team", buf, sizeof(buf));
	Q_strncpyz(tb_teamstr, (buf[0] == 'b' || buf[0] == 'a') ? "b" : "r", sizeof(tb_teamstr));

	for (i = 0; i < TB_MAXAGENTS; i++)
	{
		tb_class[i] = trap_Cvar_VariableIntegerValue("thesis_class");
	}

	if (!TB_Listen(port))
	{
		TB_Fatal("listen failed");
		return;
	}
	G_Printf("thesis_ctl: listening on 127.0.0.1:%i (%i agent(s), kticks %i), "
	         "waiting for controller...\n", port, tb_nagents, tb_kticks);
	if (!TB_Accept())
	{
		TB_Fatal("accept failed");
		return;
	}
	G_Printf("thesis_ctl: controller attached\n");
	tb_enabled = 1;
}

void ThesisCtl_PreFrame(void)
{
	char  line[TB_RXBUF];
	char *p;
	int   i;

	if (!tb_enabled)
	{
		return;
	}

	/*
	 * Best-effort (re)spawn once the level has settled. If it is not ready yet
	 * we still run the recv/send exchange below with an "alive: 0" state, so
	 * the controller's loop keeps turning at a fixed 1:1 cadence instead of
	 * stalling through the warm-up and the warmup->playing map_restart.
	 */
	if (!tb_spawned && level.time - level.startTime >= 500)
	{
		TB_SpawnAgents();
		if (tb_nagents == 0)
		{
			TB_Fatal("no agents could be spawned");
			return;
		}
		TB_StepReset();
	}

	if (tb_subframe == 0)
	{
		/* ---- THE LOCKSTEP BARRIER: the world cannot advance without us --- */
		if (!TB_RecvLine(line, sizeof(line)))
		{
			TB_Fatal("controller disconnected");
			return;
		}

		if (!Q_strncmp(line, "QUIT", 4))
		{
			TB_Fatal("controller asked to quit");
			trap_SendConsoleCommand(EXEC_APPEND, "quit\n");
			return;
		}
		if (!Q_strncmp(line, "RESTART", 7))
		{
			trap_SendConsoleCommand(EXEC_APPEND, "map_restart 0\n");
			return;
		}
		/* UFA: "CMD <console text>" appends a console command (stock command
		 * buffer, e.g. `bot maxbots 6`) and holds a no-op action for this
		 * control step, so the one-recv/one-send cadence is unchanged. */
		if (!Q_strncmp(line, "CMD ", 4))
		{
			trap_SendConsoleCommand(EXEC_APPEND, va("%s\n", line + 4));
			for (i = 0; i < tb_nagents; i++)
			{
				TB_ParseAction(i, "0 0 0 0 0 0 0 0 0");
			}
			goto tb_push;
		}

		p = line;
		if (!Q_strncmp(p, "ACT ", 4))
		{
			p += 4;
		}
		for (i = 0; i < tb_nagents; i++)
		{
			char *sep;

			if (!p || !*p)
			{
				break;
			}
			sep = strchr(p, ';');
			if (sep)
			{
				*sep = '\0';
			}
			TB_ParseAction(i, p);
			p = sep ? sep + 1 : NULL;
		}
	}

tb_push:
	if (tb_spawned)
	{
		for (i = 0; i < tb_nagents; i++)
		{
			TB_PushCmd(i, tb_subframe == 0);
		}
	}
}

void ThesisCtl_PostFrame(void)
{
	if (!tb_enabled)
	{
		return;
	}

	tb_subframe++;
	if (tb_subframe < tb_kticks)
	{
		return;
	}
	tb_subframe = 0;
	tb_steps++;

	if (tb_spawned)
	{
		TB_StepLatch();
	}
	TB_BuildState();
	if (!TB_SendLine(tb_tx))
	{
		TB_Fatal("send failed");
		return;
	}
	/*
	 * UFA: zero the step counters here, not in PreFrame. Bot_Interface_Update runs
	 * before PreFrame and bots think inside it, so a reset in PreFrame erased any
	 * damage or death a bot dealt in the first frame of a step.
	 */
	TB_StepReset();
}

/*
 * `restart` is G_ShutdownGame's own argument: nonzero for a map_restart (the
 * warmup -> playing transition does one unprompted, and episode reset uses the
 * same path). The control socket must survive those; only a real server
 * shutdown tears it down.
 */
void ThesisCtl_Shutdown(int restart)
{
	if (restart)
	{
		tb_spawned = 0;     /* re-attach to the agent slot on the next frame */
		return;
	}

	if (tb_conn != TB_INVALID)
	{
		closesocket(tb_conn);
		tb_conn = TB_INVALID;
	}
	if (tb_listener != TB_INVALID)
	{
		closesocket(tb_listener);
		tb_listener = TB_INVALID;
	}
	tb_enabled    = 0;
	tb_spawned    = 0;
	tb_have_slots = 0;
}
