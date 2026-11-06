/*  UFA hook for The Communist Dogifesto. Everything here is inert unless the
    environment variable UFA_HOOK_PORT is set (ufa_active stays 0).  */
#ifndef UFA_HOOK_H
#define UFA_HOOK_H

struct bork_entity;
struct bork_game_core;
struct pg_game_state;

extern int ufa_active;
extern int ufa_explosion_depth;

#define UFA(call) do { if(ufa_active) { call; } } while(0)

void ufa_note_hit(struct bork_entity* ent, int damage, int blt_type, int splash);
void ufa_note_melee(void);
void ufa_note_pickup(struct bork_entity* item);
void ufa_note_player_hurt(int damage);
/*  a bullet broke a vent grate; by_player is 1 for the player's own projectiles  */
void ufa_note_grate(int by_player);
void ufa_hook_main(struct pg_game_state* state, struct bork_game_core* core);

/*  defined at the end of state_play.c, where the tick and draw are static  */
void ufa_play_tick(struct pg_game_state* state);
void ufa_play_draw(struct pg_game_state* state);
/*  defined in procgl_base.c    */
void pg_ufa_ctrl(unsigned char ctrl, int down);
void pg_ufa_reset_ctrl(void);

#endif
