// UFA hook for Warsow 2.1.2. See ufa/adapters/warsow/ADAPTER.md.
//
// Armed only when UFA_PORT is set. Armed, the third engine call of ge->RunFrame does not
// return until the adapter says so: the hook owns the frame loop, runs 8 game frames per
// control step (16 or 17 ms each, 133.33 ms on average) and calls G_SnapFrame and G_ClearSnap
// every 3 frames, the 20 Hz the engine calls them at. The first bot that spawns is the
// agent body, driven from the wire instead of by the AI.
//
// Wire: one line of integers in, one JSON line out.
//   [0]                            lead in to play time, reply with the state
//   [1,mv,tn,pt,f,j,c,nw,dy,dp]    one control step (dy, dp in 1/100 deg per step)
//   [2]                            reply with the state, no step
//   [3]                            leave the loop, the engine runs in real time (viewer mode)
//   [4]                            exit the process
#include "g_local.h"
#include "ai/ai_local.h"
#include "ufa_hook.h"

#include <stdio.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>

int ufa_armed = 0;
unsigned int ufa_vclock = 1000;

#define FRAMES_PER_STEP 8
#define EV_CAP ( 1 << 16 )
#define OUT_CAP ( 1 << 18 )

static struct {
	int port, seed, sock;
	int calls, free_run, done, level_inited;
	char done_why[32];
	edict_t *agent;
	int was_alive;
	unsigned long frames;      // own frame counter
	unsigned int vt;           // virtual milliseconds since the hook took over
	unsigned int srv0;
	int mv, fire, jump, crouch, nextw;
	float dyaw, dpitch;        // degrees per control step
	char ev[EV_CAP];
	int ev_n;
	char out[OUT_CAP];
	char line[512];
} U;

void ufa_init( unsigned int *seed ) {
	const char *p = getenv( "UFA_PORT" );
	if( !p || !*p ) {
		ufa_armed = 0;
		return;
	}
	memset( &U, 0, sizeof( U ) );
	U.sock = -1;
	U.port = atoi( p );
	p = getenv( "UFA_SEED" );
	U.seed = p ? atoi( p ) : 1;
	*seed = (unsigned int)U.seed;
	ufa_vclock = 1000;
	ufa_armed = 1;
}

// The engine hands the level its own real and server clocks. Armed, they are fixed values, and
// rand() restarts here because the engine draws from it between G_Init and the level.
void ufa_init_level( unsigned int *levelTime, unsigned int *serverTime, unsigned int *realTime ) {
	if( !ufa_armed || U.level_inited )
		return;
	U.level_inited = 1;
	U.srv0 = 100000;
	*levelTime = 0;
	*serverTime = U.srv0;
	*realTime = 1000;
	srand( (unsigned int)U.seed );
}

// ---------------------------------------------------------------- events
static void ev_add( const char *type, const char *src, const char *tgt, float amount, const char *detail ) {
	if( U.ev_n > EV_CAP - 512 )
		return;
	U.ev_n += snprintf( U.ev + U.ev_n, EV_CAP - U.ev_n,
		"%s{\"type\":\"%s\",\"tick\":%d,\"source\":\"%s\",\"target\":\"%s\",\"amount\":%.3f,\"detail\":\"%s\"}",
		U.ev_n ? "," : "", type, (int)level.framenum, src, tgt, amount, detail );
}

static const char *ent_id( edict_t *e, char *buf, size_t n ) {
	if( !e || e == world )
		return "world";
	if( e == U.agent )
		return "agent";
	if( e->r.client )
		snprintf( buf, n, "client%d", PLAYERNUM( e ) );
	else
		snprintf( buf, n, "ent%d", ENTNUM( e ) );
	return buf;
}

void ufa_on_bot( edict_t *ent ) {
	if( !ufa_armed || U.agent )
		return;
	U.agent = ent;
}

int ufa_is_agent( edict_t *ent ) {
	return ufa_armed && ent == U.agent;
}

void ufa_on_damage( edict_t *targ, edict_t *attacker, float take, float asave, int mod ) {
	char a[32], b[32], d[64];
	if( !ufa_armed || !U.agent )
		return;
	if( attacker == U.agent && targ != U.agent && targ->r.client ) {
		snprintf( d, sizeof( d ), "mod=%d armor_saved=%.1f", mod, asave );
		ev_add( "hit", "agent", ent_id( targ, b, sizeof( b ) ), take, d );
		ev_add( "damage_dealt", "agent", ent_id( targ, b, sizeof( b ) ), take, d );
	}
	if( targ == U.agent ) {
		const char *kind = attacker == U.agent ? "self" : ( attacker && attacker->r.client ? "enemy" : "hazard" );
		snprintf( d, sizeof( d ), "%s mod=%d armor_saved=%.1f", kind, mod, asave );
		ev_add( "damage_taken", ent_id( attacker, a, sizeof( a ) ), "agent", take, d );
	}
}

void ufa_on_killed( edict_t *targ, edict_t *attacker, int mod ) {
	char a[32], b[32], d[64];
	if( !ufa_armed || !U.agent || !targ->r.client )
		return;
	snprintf( d, sizeof( d ), "mod=%d", mod );
	if( targ == U.agent ) {
		const char *kind = attacker == U.agent ? "self" : ( attacker && attacker->r.client ? "enemy" : "hazard" );
		snprintf( d, sizeof( d ), "%s mod=%d", kind, mod );
		ev_add( "death", ent_id( attacker, a, sizeof( a ) ), "agent", 0, d );
	} else if( attacker == U.agent ) {
		ev_add( "kill", "agent", ent_id( targ, b, sizeof( b ) ), 0, d );
	}
}

void ufa_on_fire( edict_t *ent, int parm ) {
	char d[64];
	if( !ufa_armed || ent != U.agent )
		return;
	gs_weapon_definition_t *w = GS_GetWeaponDef( parm & ~EV_INVERSE );
	snprintf( d, sizeof( d ), "%s %s", w ? w->name : "?", ( parm & EV_INVERSE ) ? "strong" : "weak" );
	ev_add( "weapon_fired", "agent", "", 0, d );
}

void ufa_on_pickup( edict_t *ent, const char *classname ) {
	if( !ufa_armed || ent != U.agent )
		return;
	ev_add( "pickup", "agent", "", 0, classname ? classname : "?" );
}

void ufa_on_respawn( edict_t *ent, int ghost ) {
	if( !ufa_armed || ent != U.agent )
		return;
	if( !ghost && !U.was_alive )
		ev_add( "respawn", "agent", "", 0, "" );
}

// ---------------------------------------------------------------- agent body
static int agent_alive( void ) {
	return U.agent && U.agent->r.inuse && !G_IsDead( U.agent ) && !G_ISGHOSTING( U.agent )
		&& U.agent->s.team != TEAM_SPECTATOR;
}

void ufa_agent_think( edict_t *self ) {
	usercmd_t ucmd;
	vec3_t view;
	gclient_t *cl = self->r.client;
	float frac = 1.0f / FRAMES_PER_STEP;

	if( G_ISGHOSTING( self ) ) {
		AI_Think( self );        // joining and respawning stay the shipped bot code
		return;
	}
	if( level.spawnedTimeStamp + 5000 > game.realtime || !level.canSpawnEntities ) {
		self->nextThink = level.time + game.snapFrameTime;
		return;
	}
	memset( &ucmd, 0, sizeof( ucmd ) );

	// same rule the bot uses to get ready for the match
	if( GS_MatchState() <= MATCH_STATE_WARMUP && !level.ready[PLAYERNUM( self )]
		&& cl->teamstate.timeStamp + 4000 < level.time )
		G_Match_Ready( self );

	VectorCopy( cl->ps.viewangles, view );
	view[YAW] += U.dyaw * frac;
	view[PITCH] -= U.dpitch * frac;   // quake pitch is positive down
	if( view[PITCH] > 180.0f )
		view[PITCH] -= 360.0f;
	// Pass 3: the shipped limit governs. PM_ApplyMouseAnglesClamp stops pitch at
	// +-(90 - 1 short unit); the earlier +-89 here was tighter than any player could set.
	// +-90 only keeps the sum inside short range so the engine's own clamp does the work.
	clamp( view[PITCH], -90.0f, 90.0f );
	for( int i = 0; i < 3; i++ )
		ucmd.angles[i] = ANGLE2SHORT( view[i] );
	VectorSet( cl->ps.pmove.delta_angles, 0, 0, 0 );

	if( U.mv == 1 ) ucmd.forwardmove = 1;
	else if( U.mv == 2 ) ucmd.forwardmove = -1;
	else if( U.mv == 3 ) ucmd.sidemove = -1;
	else if( U.mv == 4 ) ucmd.sidemove = 1;
	if( U.jump ) ucmd.upmove = 1;       // a jump step beats a held crouch
	else if( U.crouch ) ucmd.upmove = -1;
	if( U.fire ) ucmd.buttons |= BUTTON_ATTACK;

	if( U.nextw ) {
		U.nextw = 0;
		gsitem_t *it = GS_Cmd_NextWeapon_f( &cl->ps, 0 );
		if( it )
			G_UseItem( self, it );
	}
	ucmd.msec = game.frametime;
	ucmd.serverTimeStamp = game.serverTime;
	ClientThink( self, &ucmd, 0 );
	self->nextThink = level.time + 1;
}

// ---------------------------------------------------------------- state as JSON
static int out_append( int n, const char *fmt, ... ) __attribute__( ( format( printf, 2, 3 ) ) );
static int out_append( int n, const char *fmt, ... ) {
	va_list ap;
	if( n >= OUT_CAP - 1 )
		return n;
	va_start( ap, fmt );
	n += vsnprintf( U.out + n, OUT_CAP - n, fmt, ap );
	va_end( ap );
	return n < OUT_CAP ? n : OUT_CAP - 1;
}

static void sanitize( char *dst, const char *src, size_t n ) {
	size_t i = 0;
	for( ; src && *src && i + 1 < n; src++ )
		if( *src >= 32 && *src < 127 && *src != '"' && *src != '\\' && *src != '^' )
			dst[i++] = *src;
	dst[i] = 0;
}

static int state_json( void ) {
	int n = 0;
	edict_t *a = U.agent;
	n = out_append( n, "{\"frame\":%d,\"time_ms\":%d,\"match\":%d,\"done\":%d,\"why\":\"%s\"",
		(int)level.framenum, (int)level.time, GS_MatchState(), U.done, U.done_why );
	if( a && a->r.inuse ) {
		gclient_t *c = a->r.client;
		int w = c->ps.stats[STAT_WEAPON];
		gs_weapon_definition_t *wd = w > 0 ? GS_GetWeaponDef( w ) : NULL;
		firedef_t *fd = w > 0 ? GS_FiredefForPlayerState( &c->ps, w ) : NULL;
		int ammo = -1;
		if( fd && fd->ammo_id != AMMO_NONE && fd->usage_count > 0 )
			ammo = c->ps.inventory[fd->ammo_id];
		n = out_append( n, ",\"self\":{\"p\":[%.3f,%.3f,%.3f],\"v\":[%.3f,%.3f,%.3f],\"yaw\":%.3f,\"pitch\":%.3f,"
			"\"hp\":%.1f,\"maxhp\":%d,\"armor\":%.1f,\"weapon\":\"%s\",\"ammo\":%d,\"alive\":%d,\"duck\":%d,"
			"\"vh\":%d,\"score\":%d,\"team\":%d}",
			a->s.origin[0], a->s.origin[1], a->s.origin[2],
			a->velocity[0], a->velocity[1], a->velocity[2],
			c->ps.viewangles[YAW], c->ps.viewangles[PITCH],
			(float)a->health, (int)a->max_health, (float)c->resp.armor, wd ? wd->name : "",
			ammo, agent_alive(), ( c->ps.pmove.stats[PM_STAT_CROUCHTIME] > 0 ) ? 1 : 0,
			(int)c->ps.viewheight, (int)c->ps.stats[STAT_SCORE], (int)a->s.team );
	}
	n = out_append( n, ",\"actors\":[" );
	int first = 1;
	for( int i = 0; a && i < gs.maxclients; i++ ) {
		edict_t *e = game.edicts + 1 + i;
		char name[64];
		if( e == a || !e->r.inuse || !e->r.client || e->s.team == TEAM_SPECTATOR )
			continue;
		int alive = !G_IsDead( e ) && !G_ISGHOSTING( e );
		int los = ( alive && agent_alive() ) ? ( G_Visible( a, e ) ? 1 : 0 ) : 0;
		sanitize( name, e->r.client->netname, sizeof( name ) );
		n = out_append( n, "%s{\"id\":%d,\"name\":\"%s\",\"team\":%d,\"p\":[%.3f,%.3f,%.3f],\"hp\":%.1f,\"alive\":%d,\"los\":%d,\"vh\":%d}",
			first ? "" : ",", i, name, (int)e->s.team, e->s.origin[0], e->s.origin[1], e->s.origin[2],
			(float)e->health, alive, los, (int)e->viewheight );
		first = 0;
	}
	n = out_append( n, "],\"events\":[" );
	if( U.ev_n && n + U.ev_n + 8 < OUT_CAP ) {
		memcpy( U.out + n, U.ev, U.ev_n );
		n += U.ev_n;
	}
	U.ev_n = 0;
	n = out_append( n, "]}\n" );
	return n;
}

// ---------------------------------------------------------------- socket
static int write_all( const char *b, int n ) {
	while( n > 0 ) {
		ssize_t k = send( U.sock, b, n, MSG_NOSIGNAL );
		if( k <= 0 )
			return 0;
		b += k;
		n -= (int)k;
	}
	return 1;
}

static int read_line( int nonblocking ) {
	// 1 with U.line holding a line, 0 when none is ready, -1 on a closed peer
	static char buf[2048];
	static int have = 0;
	for( ;; ) {
		char *nl = (char *)memchr( buf, '\n', have );
		if( nl ) {
			int len = (int)( nl - buf );
			if( len >= (int)sizeof( U.line ) )
				len = (int)sizeof( U.line ) - 1;
			memcpy( U.line, buf, len );
			U.line[len] = 0;
			have -= (int)( nl + 1 - buf );
			memmove( buf, nl + 1, have );
			return 1;
		}
		ssize_t k = recv( U.sock, buf + have, sizeof( buf ) - have, nonblocking ? MSG_DONTWAIT : 0 );
		if( k > 0 ) {
			have += (int)k;
			continue;
		}
		if( k < 0 && ( errno == EAGAIN || errno == EWOULDBLOCK ) )
			return 0;
		if( k < 0 && errno == EINTR )
			continue;
		return -1;
	}
}

static int parse_ints( int *v, int cap ) {
	int n = 0;
	const char *p = U.line;
	while( *p && n < cap ) {
		if( ( *p >= '0' && *p <= '9' ) || *p == '-' ) {
			char *e;
			v[n++] = (int)strtol( p, &e, 10 );
			p = e;
		} else
			p++;
	}
	return n;
}

static void listen_accept( void ) {
	int s = socket( AF_INET, SOCK_STREAM, 0 ), one = 1;
	struct sockaddr_in a;
	memset( &a, 0, sizeof( a ) );
	a.sin_family = AF_INET;
	a.sin_port = htons( (unsigned short)U.port );
	a.sin_addr.s_addr = htonl( INADDR_LOOPBACK );
	setsockopt( s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof( one ) );
	if( bind( s, (struct sockaddr *)&a, sizeof( a ) ) || listen( s, 1 ) ) {
		fprintf( stderr, "[ufa] bind or listen failed on %d\n", U.port );
		_exit( 3 );
	}
	U.sock = accept( s, NULL, NULL );
	close( s );
	setsockopt( U.sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof( one ) );
}

// ---------------------------------------------------------------- frames
static void one_frame( void ) {
	unsigned long k = U.frames + 1;
	unsigned int t1 = (unsigned int)( ( k * 50 + 1 ) / 3 );
	unsigned int msec = t1 - U.vt;
	U.frames = k;
	U.vt = t1;
	ufa_vclock = 1000 + U.vt;
	U.was_alive = agent_alive();
	G_RunFrame( msec, U.srv0 + U.vt );
	if( k % 3 == 0 ) {
		if( level.exitNow ) {
			U.done = 1;
			snprintf( U.done_why, sizeof( U.done_why ), "level_exit" );
			level.exitNow = false;
		}
		G_SnapFrame();
		G_ClearSnap();
	}
}

static void apply_ints( const int *v ) {
	U.mv = v[1];
	U.fire = v[4];
	U.jump = v[5];
	U.crouch = v[6];
	if( v[7] )
		U.nextw = 1;
	U.dyaw = v[8] * 0.01f;
	U.dpitch = v[9] * 0.01f;
}

static void lead_in( void ) {
	// from map load to live play, at most 133 s of game time
	for( int i = 0; i < 8000; i++ ) {
		if( GS_MatchState() == MATCH_STATE_PLAYTIME && agent_alive() ) {
			int alive = 0;
			for( int k = 0; k < gs.maxclients; k++ ) {
				edict_t *e = game.edicts + 1 + k;
				if( e != U.agent && e->r.inuse && e->s.team != TEAM_SPECTATOR && !G_IsDead( e ) && !G_ISGHOSTING( e ) )
					alive++;
			}
			if( alive + 1 >= (int)g_numbots->integer )
				break;
		}
		one_frame();
	}
	// one idle step so the spawned bodies have their first pmove and weapon state
	for( int i = 0; i < FRAMES_PER_STEP; i++ )
		one_frame();
	U.dyaw = U.dpitch = 0;
	U.ev_n = 0;
}

static void hook_loop( void ) {
	int v[12];
	listen_accept();
	for( ;; ) {
		if( read_line( 0 ) <= 0 )
			_exit( 0 );
		int c = parse_ints( v, 12 );
		if( c < 1 )
			continue;
		if( v[0] == 0 )
			lead_in();
		else if( v[0] == 1 && c >= 10 ) {
			apply_ints( v );
			for( int i = 0; i < FRAMES_PER_STEP; i++ )
				one_frame();
		} else if( v[0] == 3 ) {
			U.free_run = 1;
			int n = state_json();
			write_all( U.out, n );
			return;
		} else if( v[0] == 4 )
			_exit( 0 );
		int n = state_json();
		if( !write_all( U.out, n ) )
			_exit( 0 );
	}
}

static void free_run_poll( void ) {
	// viewer mode: real engine frames, actions applied as they arrive
	int v[12];
	if( read_line( 1 ) == 1 ) {
		int c = parse_ints( v, 12 );
		if( c >= 10 && v[0] == 1 ) {
			apply_ints( v );
			int n = state_json();
			write_all( U.out, n );
		} else if( c >= 1 && v[0] == 4 )
			_exit( 0 );
		else if( c >= 1 && v[0] == 2 ) {
			int n = state_json();
			write_all( U.out, n );
		}
	}
	// a real client that joined follows the agent's own first person view
	for( int i = 0; U.agent && i < gs.maxclients; i++ ) {
		edict_t *e = game.edicts + 1 + i;
		if( e->r.inuse && e->r.client && !( e->r.svflags & SVF_FAKECLIENT ) && trap_GetClientState( i ) >= CS_SPAWNED
			&& e->s.team == TEAM_SPECTATOR && !e->r.client->resp.chase.active )
			G_ChasePlayer( e, va( "%i", PLAYERNUM( U.agent ) ), false, 0 );
	}
}

// Viewer mode only: cgame opens its join menu over a client whose real team is spectator, and no
// input reaches a client under a bare Xvfb. Reporting a player team to the viewer keeps the
// frame clear. The viewer is not a combatant and is not reported in actors.
void ufa_snap_frame( void ) {
	G_SnapFrame();
	if( !ufa_armed || !U.free_run )
		return;
	for( int i = 0; i < gs.maxclients; i++ ) {
		edict_t *e = game.edicts + 1 + i;
		if( e->r.inuse && e->r.client && !( e->r.svflags & SVF_FAKECLIENT ) )
			e->r.client->ps.stats[STAT_REALTEAM] = TEAM_PLAYERS;
	}
}

void ufa_run_frame( unsigned int msec, unsigned int serverTime ) {
	if( !ufa_armed ) {
		G_RunFrame( msec, serverTime );
		return;
	}
	U.calls++;
	if( U.calls <= 2 ) {        // the two frames SV_SpawnServer runs while the map settles
		G_RunFrame( 50, U.srv0 + 50 * U.calls );
		return;
	}
	if( !U.free_run ) {
		U.srv0 += 100;           // the two settling frames above
		// Com_Frame draws one rand() per engine frame "to keep the random time dependent", so
		// the number of draws between the level's srand and this call follows the wall clock
		// and the host load. Restart the stream where the hook takes the loop and Com_Frame
		// stops running.
		srand( (unsigned int)U.seed );
		hook_loop();
	}
	U.vt += msec;
	ufa_vclock = 1000 + U.vt;
	G_RunFrame( msec, U.srv0 + U.vt );
	free_run_poll();
}
