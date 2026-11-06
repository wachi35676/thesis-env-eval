/*  UFA hook for The Communist Dogifesto: lockstep control and authoritative state
    over newline JSON on 127.0.0.1:$UFA_HOOK_PORT.

    Protocol (one line each way):
      reset <seed>                             -> state
      step m t p f j c r u n render            -> state (16 ticks at 120 Hz = 133.3 ms)
      step m t p f j c r u n render dy dp      -> same, with a continuous look (contract 1.1):
                                                  dy, dp degrees, + = left / up, spread
                                                  evenly over the 16 ticks as a rate
      draw                                     -> {"ok":1} after one rendered frame
      dump                                     -> every enemy, item and door
      close                                    -> {"ok":1}, process exits

    The game simulation is untouched: ticks run through the game's own
    bork_play_tick, input goes through the game's own control table and yaw and
    pitch through the game's own mouse_motion path. No wall clock is read.     */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <unistd.h>
#include <poll.h>
#include <errno.h>
#include <math.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include "procgl/procgl.h"
#include "bork.h"
#include "particle.h"
#include "entity.h"
#include "map_area.h"
#include "bullet.h"
#include "physics.h"
#include "upgrades.h"
#include "recycler.h"
#include "game_states.h"
#include "state_play.h"
#include "ufa_hook.h"

int ufa_active = 0;
int ufa_explosion_depth = 0;

#define TICKS_PER_STEP 16       /*  120 Hz * 133.33 ms  */
#define MAX_TRACK 4096
#define MAX_EV 1024
#define POOL_PRESIZE 16384

struct track {
    int ent_id, type, hp, hp_max, alive;
    int direct_tick_dmg;        /*  damage noted at agent sites this tick   */
    float pos[3];
};
struct uev {
    const char* type;
    double amount;
    char detail[48];
    int target;                 /*  actor index, -1 none, -2 the player */
    int tick;
    const char* source;
};

static struct pg_game_state* g_state;
static struct bork_game_core* g_core;
static struct bork_play_data* d;
static struct track tracks[MAX_TRACK];
static int n_tracks;
static int id_to_track[POOL_PRESIZE * 2];
static struct uev evs[MAX_EV];
static int n_ev;
static int prev_plr_hp, plr_hurt_noted, plr_hurt_expl;
static int prev_ammo, prev_item_ent;
static int episode_done;
static const char* done_reason;
static int menu_refused;
static char* out;
static size_t out_cap, out_len;
static int melee_noted;

static void ev_add(const char* type, double amount, const char* detail, int target,
                   const char* source)
{
    if(n_ev >= MAX_EV) return;
    struct uev* e = &evs[n_ev++];
    e->type = type;
    e->amount = amount;
    snprintf(e->detail, sizeof(e->detail), "%s", detail ? detail : "");
    e->target = target;
    e->tick = d ? d->play_ticks : 0;
    e->source = source;
}

static const char* bullet_name(int t)
{
    if(t >= 0 && t <= BORK_ITEM_PLAZMA_ICE - BORK_ITEM_BULLETS)
        return BORK_ENT_PROFILES[BORK_ITEM_BULLETS + t].name;
    return "melee";
}

static int track_of(struct bork_entity* ent)
{
    int id = bork_entity_id(ent);
    if(id < 0 || id >= POOL_PRESIZE * 2) return -1;
    int t = id_to_track[id] - 1;
    if(t >= 0 && tracks[t].ent_id == id && tracks[t].alive) return t;
    return -1;
}

static int track_add(struct bork_entity* ent)
{
    int id = bork_entity_id(ent);
    if(n_tracks >= MAX_TRACK || id < 0 || id >= POOL_PRESIZE * 2) return -1;
    struct track* t = &tracks[n_tracks];
    t->ent_id = id;
    t->type = ent->type;
    t->hp = ent->HP;
    t->hp_max = BORK_ENT_PROFILES[ent->type].base_hp;
    t->alive = ent->HP > 0;
    t->direct_tick_dmg = 0;
    t->pos[0] = ent->pos[0]; t->pos[1] = ent->pos[1]; t->pos[2] = ent->pos[2];
    id_to_track[id] = n_tracks + 1;
    return n_tracks++;
}

/*  Called from bullet.c where an agent projectile takes HP off an enemy.  Only
    the player fires BORK_BULLET_HURTS_ENEMY bullets.   */
void ufa_note_hit(struct bork_entity* ent, int damage, int blt_type, int splash)
{
    if(!d || !(ent->flags & BORK_ENTFLAG_ENEMY)) return;
    int t = track_of(ent);
    if(t < 0) t = track_add(ent);
    if(t < 0) return;
    tracks[t].direct_tick_dmg += damage;
    char det[48];
    snprintf(det, sizeof(det), "%s%s", bullet_name(blt_type), splash ? ":splash" : "");
    ev_add("hit", damage, det, t, "self");
    ev_add("damage_dealt", damage, det, t, "self");
}

void ufa_note_melee(void) { melee_noted = 1; }

void ufa_note_pickup(struct bork_entity* item)
{
    if(d) ev_add("pickup", 1, BORK_ENT_PROFILES[item->type].name, -1, "self");
}

/*  Contract 1.3 pass: a vent grate broken by a bullet (bullet.c).  Only the player
    fires BORK_BULLET_HURTS_ENEMY projectiles, so those are the agent's.  An event
    only: nothing in the game is written.   */
void ufa_note_grate(int by_player)
{
    if(d) ev_add("objective", 1, "grate_broken", -1, by_player ? "self" : "enemy");
}

void ufa_note_player_hurt(int damage)
{
    plr_hurt_noted += damage;
    if(ufa_explosion_depth) plr_hurt_expl += damage;
}

static struct bork_entity* held_entity(void)
{
    if(d->held_item < 0 || d->held_item >= d->inventory.len) return NULL;
    return bork_entity_get(d->inventory.data[d->held_item]);
}

/*  Every enemy in the game's own 4 x 4 x 4 buckets.    */
static void scan_enemies(void)
{
    int x, y, z, i;
    for(x = 0; x < 4; ++x) for(y = 0; y < 4; ++y) for(z = 0; z < 4; ++z) {
        bork_entity_t id;
        ARR_FOREACH(d->map.enemies[x][y][z], id, i) {
            struct bork_entity* ent = bork_entity_get(id);
            if(!ent || !(ent->flags & BORK_ENTFLAG_ENEMY)) continue;
            int t = track_of(ent);
            if(t < 0 && ent->HP > 0) t = track_add(ent);
        }
    }
}

static void after_tick(void)
{
    int i;
    scan_enemies();
    for(i = 0; i < n_tracks; ++i) {
        struct track* t = &tracks[i];
        if(!t->alive) continue;
        struct bork_entity* ent = bork_entity_get(t->ent_id);
        int gone = !ent || !(ent->flags & BORK_ENTFLAG_ENEMY) || (int)ent->type != t->type;
        int hp = gone ? 0 : ent->HP;
        if(!gone) { t->pos[0] = ent->pos[0]; t->pos[1] = ent->pos[1]; t->pos[2] = ent->pos[2]; }
        int lost = t->hp - hp;
        int residual = lost - t->direct_tick_dmg;
        if(!gone && residual > 0)
            ev_add("damage_dealt", residual, "indirect", i, "hazard");
        if(hp <= 0) {
            /*  Credited to the agent only if its own projectile did damage in
                the tick that finished the enemy.  Fire, explosions and enemy
                on enemy damage stay with the hazard.   */
            int by_agent = t->direct_tick_dmg > 0;
            ev_add("kill", 1, by_agent ? "direct" : "indirect", i,
                   by_agent ? "self" : "hazard");
            t->alive = 0;
            t->hp = 0;
            id_to_track[t->ent_id] = 0;
        } else t->hp = hp;
        t->direct_tick_dmg = 0;
    }
    /*  Player damage   */
    int hp = d->plr.HP;
    if(hp < prev_plr_hp) {
        int lost = prev_plr_hp - hp;
        int env = lost - plr_hurt_noted;
        int enemy = plr_hurt_noted - plr_hurt_expl;
        if(enemy > 0) ev_add("damage_taken", enemy, "enemy_attack", -2, "enemy");
        if(plr_hurt_expl > 0) ev_add("damage_taken", plr_hurt_expl, "explosion", -2, "explosion");
        if(env > 0) ev_add("damage_taken", env, "environment", -2, "hazard");
    }
    plr_hurt_noted = plr_hurt_expl = 0;
    prev_plr_hp = hp;
    /*  Weapon fire: the game's magazine counter, or the melee callback */
    struct bork_entity* held = held_entity();
    int ent_id = held ? bork_entity_id(held) : -1;
    int ammo = held ? held->ammo : 0;
    if(held && ent_id == prev_item_ent && ammo < prev_ammo)
        ev_add("weapon_fired", prev_ammo - ammo, BORK_ENT_PROFILES[held->type].name, -1, "self");
    if(melee_noted && held)
        ev_add("weapon_fired", 1, BORK_ENT_PROFILES[held->type].name, -1, "self");
    melee_noted = 0;
    prev_ammo = ammo;
    prev_item_ent = ent_id;
    /*  Menus the contract has no verbs for are refused at once, gameplay continues */
    if(d->menu.state == BORK_MENU_DOORPAD || d->menu.state == BORK_MENU_RECYCLER) {
        d->menu.state = BORK_MENU_CLOSED;
        ++menu_refused;
    }
    if(d->plr.HP <= 0 && !episode_done) {
        ev_add("death", 1, NULL, -2, NULL);
        episode_done = 1;
        done_reason = "death";
    } else if(d->menu.state == BORK_MENU_OUTRO && !episode_done) {
        ev_add("objective", 1, "escape_pod", -1, NULL);
        ev_add("round_end", 1, "escape_pod", -1, NULL);
        episode_done = 1;
        done_reason = "escaped";
    }
}

/* ------------------------------------------------------------ output */

static void put(const char* fmt, ...)
{
    for(;;) {
        va_list ap;
        va_start(ap, fmt);
        int n = vsnprintf(out + out_len, out_cap - out_len, fmt, ap);
        va_end(ap);
        if(n >= 0 && out_len + n < out_cap) { out_len += n; return; }
        out_cap *= 2;
        out = realloc(out, out_cap);
    }
}

static void send_all(int fd, const char* buf, size_t n)
{
    while(n) {
        ssize_t w = send(fd, buf, n, MSG_NOSIGNAL);
        if(w <= 0) { if(errno == EINTR) continue; _exit(0); }
        buf += w; n -= w;
    }
}

static void reply(int fd)
{
    put("\n");
    send_all(fd, out, out_len);
    out_len = 0;
}

static void put_state(void)
{
    struct bork_entity* plr = &d->plr;
    struct bork_entity* held = held_entity();
    vec3 eye;
    bork_entity_get_eye(plr, NULL, eye);
    int mag = -1, res = -1;
    const char* wname = NULL;
    if(held) {
        const struct bork_entity_profile* prof = &BORK_ENT_PROFILES[held->type];
        wname = prof->name;
        if(held->flags & BORK_ENTFLAG_IS_GUN) {
            mag = held->ammo;
            res = d->ammo[prof->use_ammo[held->ammo_type] - BORK_ITEM_BULLETS];
        }
    }
    /*  Contract 1.3 pass, observation only: reload state, the tile type under the
        player (vent duct), the game's own headroom test for standing up
        (tick_control_play), and the flashlight switch    */
    int px = (int)floor(plr->pos[0] / 2), py = (int)floor(plr->pos[1] / 2),
        pz = (int)floor(plr->pos[2] / 2);
    struct bork_tile* ptile = bork_map_tile_ptri(&d->map, px, py, pz);
    vec3 unc_pos;
    vec3_sub(unc_pos, plr->pos, (vec3){ 0, 0, 0.1 });
    int can_unc = bork_map_vis_dist(&d->map, unc_pos, (vec3){ 0, 0, 1 }, 1.5) >= 1;
    put("{\"rl\":%d,\"duct\":%d,\"unc\":%d,\"fl\":%d,", d->reload_ticks > 0,
        ptile ? ptile->type == BORK_TILE_DUCT : 0, can_unc, d->flashlight_on);
    put("\"t\":%d,\"p\":[%.5f,%.5f,%.5f],\"v\":[%.5f,%.5f,%.5f],\"dir\":[%.6f,%.6f],"
        "\"hp\":%d,\"ground\":%d,\"crouch\":%d,\"eye\":%.4f,\"mag\":%d,\"res\":%d,\"fhit\":%d,\"w\":",
        d->play_ticks, plr->pos[0], plr->pos[1], plr->pos[2],
        plr->vel[0], plr->vel[1], plr->vel[2], plr->dir[0], plr->dir[1], plr->HP,
        (plr->flags & BORK_ENTFLAG_GROUND) ? 1 : 0, (plr->flags & BORK_ENTFLAG_CROUCH) ? 1 : 0,
        eye[2] - plr->pos[2], mag, res,
        held ? (BORK_ENT_PROFILES[held->type].use_ctrl == PG_CONTROL_HIT) : 0);
    if(wname) put("\"%s\"", wname); else put("null");
    put(",\"done\":%d,\"reason\":", episode_done);
    if(done_reason) put("\"%s\"", done_reason); else put("null");
    struct bork_entity* li = d->looked_item >= 0 ? bork_entity_get(d->looked_item) : NULL;
    put(",\"refused\":%d,\"inv\":%d,\"flash\":%d,\"combat\":%d,\"looked_item\":", menu_refused,
        d->inventory.len, d->flashlight_power, d->in_combat_ticks);
    if(li) put("\"%s\"", BORK_ENT_PROFILES[li->type].name); else put("null");
    put(",\"looked_obj\":%d,\"ents\":[", d->looked_obj ? (int)d->looked_obj->type : -1);
    int i, first = 1;
    for(i = 0; i < n_tracks; ++i) {
        struct track* t = &tracks[i];
        int los = 0, aware = 0;
        if(t->alive) {
            struct bork_entity* ent = bork_entity_get(t->ent_id);
            if(ent) {
                vec3 tgt = { ent->pos[0], ent->pos[1], ent->pos[2] };
                los = bork_map_check_vis(&d->map, eye, tgt);
                aware = ent->aware_ticks > 0;
            }
        }
        put("%s[%d,\"%s\",%.4f,%.4f,%.4f,%d,%d,%d,%d,%d]", first ? "" : ",", i,
            BORK_ENT_PROFILES[t->type].name, t->pos[0], t->pos[1], t->pos[2],
            t->hp, t->hp_max, t->alive, los, aware);
        first = 0;
    }
    put("],\"items\":[");
    first = 1;
    bork_entity_t id;
    ARR_FOREACH(d->plr_item_query, id, i) {
        struct bork_entity* it = bork_entity_get(id);
        if(!it || (it->flags & (BORK_ENTFLAG_IN_INVENTORY | BORK_ENTFLAG_NOT_INTERACTIVE))) continue;
        if(vec3_dist(it->pos, plr->pos) > 12) continue;
        put("%s[%d,\"%s\",%.3f,%.3f,%.3f]", first ? "" : ",", id,
            BORK_ENT_PROFILES[it->type].name, it->pos[0], it->pos[1], it->pos[2]);
        first = 0;
    }
    /*  Doorpads in reach of a plan: the only way through a door is `use` on its pad */
    put("],\"pads\":[");
    first = 1;
    struct bork_map_object* pad;
    ARR_FOREACH_PTR(d->map.doorpads, pad, i) {
        if(vec3_dist(pad->pos, plr->pos) > 12) continue;
        struct bork_map_object* dr = &d->map.doors.data[pad->doorpad.door_idx];
        put("%s[%d,%.3f,%.3f,%.3f,%d,%d,%d]", first ? "" : ",", i, pad->pos[0], pad->pos[1],
            pad->pos[2], dr->door.locked, dr->door.open, pad->doorpad.locked_side);
        first = 0;
    }
    put("],\"ev\":[");
    for(i = 0; i < n_ev; ++i) {
        struct uev* e = &evs[i];
        put("%s[\"%s\",%.1f,\"%s\",%d,%d,", i ? "," : "", e->type, e->amount, e->detail,
            e->target, e->tick);
        if(e->source) put("\"%s\"]", e->source); else put("null]");
    }
    put("]}");
    n_ev = 0;
}

static void put_dump(void)
{
    int x, y, z, i, first = 1;
    put("{\"plr\":[%.3f,%.3f,%.3f],\"enemies\":[", d->plr.pos[0], d->plr.pos[1], d->plr.pos[2]);
    for(i = 0; i < n_tracks; ++i) {
        put("%s[%d,\"%s\",%.2f,%.2f,%.2f,%d]", first ? "" : ",", i,
            BORK_ENT_PROFILES[tracks[i].type].name, tracks[i].pos[0], tracks[i].pos[1],
            tracks[i].pos[2], tracks[i].hp);
        first = 0;
    }
    put("],\"items\":[");
    first = 1;
    for(x = 0; x < 4; ++x) for(y = 0; y < 4; ++y) for(z = 0; z < 4; ++z) {
        bork_entity_t id;
        ARR_FOREACH(d->map.items[x][y][z], id, i) {
            struct bork_entity* it = bork_entity_get(id);
            if(!it) continue;
            put("%s[%d,\"%s\",%.2f,%.2f,%.2f]", first ? "" : ",", id,
                BORK_ENT_PROFILES[it->type].name, it->pos[0], it->pos[1], it->pos[2]);
            first = 0;
        }
    }
    put("],\"doors\":[");
    first = 1;
    struct bork_map_object* obj;
    ARR_FOREACH_PTR(d->map.doors, obj, i) {
        put("%s[%d,%.2f,%.2f,%.2f,%d,%d,\"%d%d%d%d\"]", first ? "" : ",", i, obj->pos[0],
            obj->pos[1], obj->pos[2], obj->door.locked, obj->door.open, obj->door.code[0],
            obj->door.code[1], obj->door.code[2], obj->door.code[3]);
        first = 0;
    }
    put("],\"grates\":[");
    first = 1;
    ARR_FOREACH_PTR(d->map.grates, obj, i) {
        put("%s[%d,%.2f,%.2f,%.2f]", first ? "" : ",", i, obj->pos[0], obj->pos[1], obj->pos[2]);
        first = 0;
    }
    put("],\"doorpads\":[");
    first = 1;
    ARR_FOREACH_PTR(d->map.doorpads, obj, i) {
        put("%s[%d,%.2f,%.2f,%.2f,%d,%d]", first ? "" : ",", i, obj->pos[0], obj->pos[1],
            obj->pos[2], obj->doorpad.door_idx, obj->doorpad.locked_side);
        first = 0;
    }
    put("],\"tiles\":\"");
    /*  walkable floor connectivity for planning tests: the game's own travel flags  */
    int X, Y, Z;
    for(Z = 0; Z < 32; ++Z) for(Y = 0; Y < 32; ++Y) for(X = 0; X < 32; ++X) {
        struct bork_tile* tl = bork_map_tile_ptri(&d->map, X, Y, Z);
        put("%02x%02x", tl ? (unsigned)tl->travel_flags & 0xff : 0, tl ? (unsigned)tl->type & 0xff : 0);
    }
    put("\"}");
}

/* ------------------------------------------------------------ control */

static void do_reset(unsigned seed)
{
    if(!g_state->data) {
        /*  Presize the entity pool and mark it all DEAD, so entity ids (which the
            enemy AI's tick phase depends on) never rest on uninitialised memory */
        bork_entity_new(POOL_PRESIZE);
        bork_entpool_clear();
    }
    pg_ufa_reset_ctrl();
    if(g_state->data) bork_play_deinit(g_state->data);
    bork_entpool_clear();
    srand(seed);
    bork_play_start(g_state, g_core);
    d = g_state->data;
    /*  The shipped intro is a slide show with no simulation; it ends here  */
    d->menu.state = BORK_MENU_CLOSED;
    d->menu.intro.slide = 10;
    srand(seed);
    n_ev = 0;
    n_tracks = 0;
    memset(id_to_track, 0, sizeof(id_to_track));
    episode_done = 0;
    done_reason = NULL;
    menu_refused = 0;
    melee_noted = 0;
    plr_hurt_noted = plr_hurt_expl = 0;
    prev_plr_hp = d->plr.HP;
    prev_ammo = 0;
    prev_item_ent = -1;
    scan_enemies();
    /*  Settle: the body starts in the air above the floor  */
    int i;
    for(i = 0; i < 240 && !((d->plr.flags & BORK_ENTFLAG_GROUND) && i > 8); ++i) {
        ufa_play_tick(g_state);
        after_tick();
    }
    /*  The first thing a human does in this game: the shipped map lays a steel pipe
        2 units from the start, the only weapon in reach of the first room.  It is
        collected through the game's own pickup_item, so the fire action exists from
        step 0.  UFA_NO_START_WEAPON=1 leaves the start exactly as shipped.     */
    if(!getenv("UFA_NO_START_WEAPON")) {
        int x, y, z;
        for(x = 0; x < 4; ++x) for(y = 0; y < 4; ++y) for(z = 0; z < 4; ++z) {
            bork_entity_t id;
            ARR_FOREACH(d->map.items[x][y][z], id, i) {
                struct bork_entity* it = bork_entity_get(id);
                if(it && it->type == BORK_ITEM_LEADPIPE
                && !(it->flags & BORK_ENTFLAG_IN_INVENTORY)
                && vec3_dist(it->pos, d->plr.pos) < 4) pickup_item(d, it);
            }
        }
        clear_announce(d);
        prev_item_ent = -1;
    }
    n_ev = 0;
    ev_add("round_start", 1, NULL, -1, NULL);
}

static void draw_frame(void)
{
    glEnable(GL_DEPTH_TEST);
    glDepthMask(1);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    g_state->tick_over = 0;
    /*  The station is dark: the flashlight is lit for the frame only, the agent has
        no flashlight verb and nothing in the simulation reads this flag but the
        power counter, which is not ticked here     */
    int fl = d->flashlight_on;
    d->flashlight_on = 1;
    ufa_play_draw(g_state);
    d->flashlight_on = fl;
    pg_screen_swap();
}

static void do_step(int m, int t, int p, int f, int j, int c, int r, int u, int n, int render,
                    int has_look, float look_y, float look_p)
{
    static const float turn_deg[5] = { 0, 9.2f, -9.2f, 27.5f, -27.5f };
    static const float pitch_deg[3] = { 0, 9.2f, -9.2f };
    uint8_t* kmap = g_core->ctrl_map;
    if(episode_done) { if(render) draw_frame(); return; }
    pg_ufa_ctrl(kmap[BORK_CTRL_UP], m == 1);
    pg_ufa_ctrl(kmap[BORK_CTRL_DOWN], m == 2);
    pg_ufa_ctrl(kmap[BORK_CTRL_LEFT], m == 3);
    pg_ufa_ctrl(kmap[BORK_CTRL_RIGHT], m == 4);
    pg_ufa_ctrl(kmap[BORK_CTRL_FIRE], f);
    pg_ufa_ctrl(kmap[BORK_CTRL_CROUCH], c);
    pg_ufa_ctrl(kmap[BORK_CTRL_JUMP], j);
    pg_ufa_ctrl(kmap[BORK_CTRL_RELOAD], r);
    pg_ufa_ctrl(kmap[BORK_CTRL_INTERACT], u);
    pg_ufa_ctrl(kmap[BORK_CTRL_NEXT_ITEM], n);
    /*  Look is a RATE: the step's rotation is spread evenly over its 16 ticks through
        the game's own mouse_motion path (never assigned in one tick, ruling R10).
        The game's yaw (dir[0]) grows to the left and its pitch (dir[1]) grows up,
        as in the canonical contract; the game clamps pitch to +-90 deg itself.  */
    float dy_deg = has_look ? look_y : turn_deg[t];
    float dp_deg = has_look ? look_p : pitch_deg[p];
    float yaw_tick = dy_deg * (float)M_PI / 180.0f / TICKS_PER_STEP;
    float pitch_tick = dp_deg * (float)M_PI / 180.0f / TICKS_PER_STEP;
    int i;
    for(i = 0; i < TICKS_PER_STEP && !episode_done; ++i) {
        if(i == 1) {            /*  presses last one tick   */
            pg_ufa_ctrl(kmap[BORK_CTRL_JUMP], 0);
            pg_ufa_ctrl(kmap[BORK_CTRL_RELOAD], 0);
            pg_ufa_ctrl(kmap[BORK_CTRL_INTERACT], 0);
            pg_ufa_ctrl(kmap[BORK_CTRL_NEXT_ITEM], 0);
        }
        d->mouse_motion[0] = yaw_tick;
        d->mouse_motion[1] = pitch_tick;
        ufa_play_tick(g_state);
        after_tick();
    }
    d->mouse_motion[0] = d->mouse_motion[1] = 0;
    if(render) draw_frame();
}

void ufa_hook_main(struct pg_game_state* state, struct bork_game_core* core)
{
    int port = atoi(getenv("UFA_HOOK_PORT"));
    g_state = state;
    g_core = core;
    state->data = NULL;
    state->running = 1;
    out_cap = 1 << 20;
    out = malloc(out_cap);
    ufa_active = 1;
    int srv = socket(AF_INET, SOCK_STREAM, 0);
    int one = 1;
    setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in a;
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons(port);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if(bind(srv, (struct sockaddr*)&a, sizeof(a)) || listen(srv, 1)) {
        perror("ufa bind");
        exit(3);
    }
    printf("UFA_READY %d\n", port);
    fflush(stdout);
    struct pollfd pfd = { srv, POLLIN, 0 };
    if(poll(&pfd, 1, 120000) <= 0) exit(4);
    int fd = accept(srv, NULL, NULL);
    close(srv);
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    static char buf[4096];
    size_t have = 0;
    int debug = getenv("UFA_HOOK_DEBUG") != NULL;
    float tp[3];
    for(;;) {
        char* nl;
        while(!(nl = memchr(buf, '\n', have))) {
            ssize_t r = recv(fd, buf + have, sizeof(buf) - have - 1, 0);
            if(r <= 0) { if(r < 0 && errno == EINTR) continue; _exit(0); }
            have += r;
        }
        *nl = 0;
        unsigned seed = 0;
        int v[10] = { 0 };
        float lk[2] = { 0, 0 };
        int nf;
        if(sscanf(buf, "reset %u", &seed) == 1) {
            do_reset(seed);
            put_state();
        } else if((nf = sscanf(buf, "step %d %d %d %d %d %d %d %d %d %d %f %f", &v[0], &v[1],
                         &v[2], &v[3], &v[4], &v[5], &v[6], &v[7], &v[8], &v[9], &lk[0],
                         &lk[1])) == 10 || nf == 12) {
            if(!d) put("{\"error\":\"reset first\"}");
            else if(v[0] < 0 || v[0] > 4 || v[1] < 0 || v[1] > 4 || v[2] < 0 || v[2] > 2
                 || (nf == 12 && !(isfinite(lk[0]) && isfinite(lk[1]))))
                put("{\"error\":\"bad action\"}");
            else {
                do_step(v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8], v[9],
                        nf == 12, lk[0], lk[1]);
                put_state();
            }
        } else if(strcmp(buf, "draw") == 0) {
            if(d) draw_frame();
            put("{\"ok\":1}");
        } else if(debug && sscanf(buf, "tp %f %f %f", &tp[0], &tp[1], &tp[2]) == 3) {
            /*  test harness only, refused unless UFA_HOOK_DEBUG is set */
            if(d) {
                vec3_set(d->plr.pos, tp[0], tp[1], tp[2]);
                vec3_set(d->plr.vel, 0, 0, 0);
            }
            put("{\"ok\":1}");
        } else if(strcmp(buf, "dump") == 0) {
            if(d) put_dump(); else put("{\"error\":\"reset first\"}");
        } else if(strcmp(buf, "close") == 0) {
            put("{\"ok\":1}");
            reply(fd);
            _exit(0);
        } else put("{\"error\":\"bad command\"}");
        reply(fd);
        size_t used = (nl - buf) + 1;
        memmove(buf, buf + used, have - used);
        have -= used;
    }
}
