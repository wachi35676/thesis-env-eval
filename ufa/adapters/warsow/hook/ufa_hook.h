// UFA hook for Warsow 2.1.2 (qfusion game module). Every entry point is a no-op unless
// ufa_armed is set, and ufa_armed is set only when the environment holds UFA_PORT.
#ifndef UFA_HOOK_H
#define UFA_HOOK_H
extern int ufa_armed;
extern unsigned int ufa_vclock;           // virtual Sys_Milliseconds while armed
void ufa_init( unsigned int *seed );
void ufa_init_level( unsigned int *levelTime, unsigned int *serverTime, unsigned int *realTime );
void ufa_run_frame( unsigned int msec, unsigned int serverTime );
void ufa_snap_frame( void );
void ufa_on_bot( edict_t *ent );
int ufa_is_agent( edict_t *ent );
void ufa_agent_think( edict_t *ent );
void ufa_on_damage( edict_t *targ, edict_t *attacker, float take, float asave, int mod );
void ufa_on_killed( edict_t *targ, edict_t *attacker, int mod );
void ufa_on_fire( edict_t *ent, int parm );
void ufa_on_pickup( edict_t *ent, const char *classname );
void ufa_on_respawn( edict_t *ent, int ghost );
#endif
