// ufa_hook.h: UFA T1 lockstep hook for Quest For Nothing (uid R29142).
//
// Included by a WORKING COPY of src/qfn/main.c (see hook/apply.sh); the pristine tree is
// never written. It is inert unless the environment variable UFA_HOOK_PORT is set: os_main
// calls ufa_maybe_run(app) once, which returns at once when the variable is unset, so the
// shipped loop runs unchanged.
//
// When armed the hook never returns. It replaces the shipped main loop with a lockstep loop
// on one TCP connection (127.0.0.1:UFA_HOOK_PORT, one text command per line, one JSON reply
// line per command). No game logic is changed or duplicated:
//   * every tick is one call of the game's own game_update() with the shipped fixed step
//     G->dt = 1/120 s; one control step is 16 ticks, exactly 133.33 ms of game time;
//   * input goes through the game's own Input struct (keys through input_emit, view through
//     the mouse_rel path that player_parse_input reads);
//   * G->time, the only clock the simulation reads, is virtual. It advances by the shipped
//     increment of time_update, (u64)(G->dt * 1e6) = 8333 us per tick, and the reply carries
//     it as "gt", so game_time_s is read from the engine and is not a counter times a constant;
//   * audio is never started: its callback draws from G->rand on another thread, and the
//     level reset frees memory that thread reads;
//   * GL work happens only on a "draw" command. Hit tests never depend on it, because
//     monster_update adds the hit quads to the collision world from the update itself.
//
// Commands: reset <seed> | step <move> <yaw_mrad> <pitch_mrad> <fire> <jump> <render>
//           | draw | close

extern char *getenv(const char *name);
extern i32 atoi(const char *s);
extern i32 socket(i32 domain, i32 type, i32 protocol);
extern i32 setsockopt(i32 fd, i32 level, i32 name, const void *val, u32 len);
extern i32 bind(i32 fd, const void *addr, u32 len);
extern i32 listen(i32 fd, i32 backlog);
extern i32 accept(i32 fd, void *addr, u32 *len);
extern i64 recv(i32 fd, void *buf, u64 len, i32 flags);
extern i64 send(i32 fd, const void *buf, u64 len, i32 flags);
extern i32 snprintf(char *buf, u64 size, const char *format, ...);
extern i32 sscanf(const char *str, const char *format, ...);

#define UFA_TICKS_PER_STEP 16
#define UFA_MAX_MON 512
#define UFA_MAX_EV 256
#define UFA_OUT_SIZE (1 << 18)
// Far clip plane of gfx_end: nothing beyond it is drawn, so the view cannot reach it
#define UFA_FAR 15.0f

typedef struct {
    Monster *mon;
    f32 prev_health;
} Ufa_Mon;

typedef struct {
    m4 inv;
    Image *img;
} Ufa_Wall;

typedef struct {
    const char *type;
    f32 amount;
    i32 target;
    u32 tick;
} Ufa_Event;

static struct {
    i32 fd;
    char in[4096];
    u32 in_len;
    char out[UFA_OUT_SIZE];
    u32 out_len;

    u32 ticks;
    u32 steps;
    bool frame_pending;

    u32 mon_count;
    Ufa_Mon mons[UFA_MAX_MON];
    u32 wall_count;
    Ufa_Wall *walls;

    u32 prev_health;
    f32 prev_shoot;
    u32 ev_count;
    u32 ev_dropped;
    Ufa_Event ev[UFA_MAX_EV];
    bool over_sent;
    bool win_sent;
} UFA;

static void ufa_event(const char *type, f32 amount, i32 target) {
    if (UFA.ev_count >= UFA_MAX_EV) {
        UFA.ev_dropped++;
        return;
    }
    UFA.ev[UFA.ev_count++] = (Ufa_Event){type, amount, target, UFA.ticks};
}

static bool ufa_mon_alive(Monster *mon) {
    return mon->state != Monster_State_Dead && mon->health > 0;
}

// Free the memory of the frame that was kept for a possible "draw"
static void ufa_frame_release(App *app) {
    if (!UFA.frame_pending) return;
    Gfx *gfx = app->eng->gfx;
    mem_free(gfx->tmp);
    gfx->tmp = 0;
    mem_free(G->tmp);
    G->tmp = 0;
    UFA.frame_pending = false;
}

// Compare the game's own state after a tick and raise the events it implies
static void ufa_sample(Game *game) {
    Player *p = game->player;
    bool any_alive = false;
    // The rising edge only: player_update stops once the game is over or won, so a shot on
    // the last live tick would leave the timer at 1 and read as a shot on every later tick.
    if (p->shoot_timeout == 1.0f && UFA.prev_shoot != 1.0f) ufa_event("weapon_fired", 1, -1);
    UFA.prev_shoot = p->shoot_timeout;
    for (u32 i = 0; i < UFA.mon_count; ++i) {
        Ufa_Mon *m = UFA.mons + i;
        f32 h = m->mon->health;
        // Only the player's shot lowers monster health (player_update)
        if (h < m->prev_health && m->prev_health > 0) {
            f32 dealt = m->prev_health - (h > 0 ? h : 0);
            ufa_event("hit", 1, (i32)i);
            ufa_event("damage_dealt", dealt, (i32)i);
            if (h <= 0) ufa_event("kill", 1, (i32)i);
        }
        m->prev_health = h > 0 ? h : 0;
        if (ufa_mon_alive(m->mon)) any_alive = true;
    }
    if (p->health != UFA.prev_health) {
        ufa_event("damage_taken", (f32)(u32)(UFA.prev_health - p->health), -1);
        UFA.prev_health = p->health;
    }
    if (p->health == 0 && any_alive && !UFA.over_sent) {
        UFA.over_sent = true;
        ufa_event("death", 1, -1);
        ufa_event("round_end", 0, -1);
    }
    if (!any_alive && !UFA.win_sent) {
        UFA.win_sent = true;
        ufa_event("objective", 1, -1);
        ufa_event("round_end", 1, -1);
    }
}

// One tick of the shipped game: same order of operations as the shipped loop, without GL
static void ufa_tick(App *app, u32 move, f32 yaw_mrad, f32 pitch_mrad, bool fire, bool jump) {
    Engine *eng = app->eng;
    Gfx *gfx = eng->gfx;
    ufa_frame_release(app);

    G->tmp = mem_new();
    gfx->tmp = mem_new();
    gfx->pass_3d = (Gfx_Pass_List){};
    gfx->pass_ui = (Gfx_Pass_List){};

    Input *in = &gfx->input;
    input_reset(in);
    eng->input = in;
    in->mouse_is_grabbed = 1;
    input_emit(in, KEY_W, move == 1);
    input_emit(in, KEY_S, move == 2);
    input_emit(in, KEY_A, move == 3);
    input_emit(in, KEY_D, move == 4);
    input_emit(in, KEY_SPACE, jump);
    input_emit(in, KEY_MOUSE_LEFT, fire);
    // player_parse_input: look.y -= rel.x / 1000, look.x -= rel.y / 1000
    in->mouse_rel.x = -yaw_mrad;
    in->mouse_rel.y = pitch_mrad;

    game_update(app->game, eng);

    G->time += (u64)(G->dt * 1e6); // the increment of the shipped time_update
    UFA.ticks++;
    UFA.frame_pending = true;
    ufa_sample(app->game);
}

// The game's shot test (player_update), without its paint side effect: is there a wall
// quad with a solid pixel on the segment? Wall inverses are cached to keep this cheap.
static bool ufa_los(v3 eye, v3 target) {
    v3 diff = target - eye;
    f32 dist = v3_length(diff);
    if (dist > UFA_FAR) return false;
    if (dist <= 0) return true;
    v3 dir = diff / dist;
    for (u32 i = 0; i < UFA.wall_count; ++i) {
        Ufa_Wall *w = UFA.walls + i;
        v3 pos_local = m4_mul_pos(w->inv, eye);
        if (pos_local.z < 0) continue;
        v3 dir_local = m4_mul_dir(w->inv, dir);
        if (dir_local.z > 0) continue;
        f32 d = pos_local.z / -dir_local.z;
        if (d >= dist) continue;
        v3 hit = pos_local + dir_local * d;
        if (hit.x > 0.5 || hit.x < -0.5 || hit.y > 0.5 || hit.y < -0.5) continue;
        v4 *px = image_get(w->img, (v2i){(hit.x + .5) * w->img->size.x, (.5 - hit.y) * w->img->size.y});
        if (!px) continue;
        if (px->w < .9f) continue;
        return false;
    }
    return true;
}

static void ufa_put(const char *format, f64 a, f64 b, f64 c, f64 d) {
    i32 room = UFA_OUT_SIZE - UFA.out_len;
    i32 n = snprintf(UFA.out + UFA.out_len, room, format, a, b, c, d);
    assert(n >= 0 && n < room, "ufa reply overflow");
    UFA.out_len += n;
}

static void ufa_reply(void) {
    UFA.out[UFA.out_len++] = '\n';
    u32 sent = 0;
    while (sent < UFA.out_len) {
        i64 n = send(UFA.fd, UFA.out + sent, UFA.out_len - sent, 0);
        if (n <= 0) os_exit(0);
        sent += n;
    }
    UFA.out_len = 0;
}

static void ufa_reply_state(App *app) {
    Game *game = app->game;
    Player *p = game->player;
    v3 eye = p->pos + (v3){0, 0.5f, 0};
    u32 alive = 0;

    ufa_put("{\"steps\":%.0f,\"ticks\":%.0f,\"p\":[%.5f,%.5f,", UFA.steps, UFA.ticks, p->pos.x, p->pos.y);
    ufa_put("%.5f],\"pitch\":%.6f,\"yaw\":%.6f,\"hp\":%.0f,", p->pos.z, p->look.x, p->look.y, p->health);
    ufa_put("\"gt\":%.0f,\"dt\":%.9f,", G->time, G->dt, 0, 0);
    ufa_put("\"st\":%.4f,\"ss\":%.4f,\"a\":[", p->shoot_timeout, p->screen_shake, 0, 0);
    for (u32 i = 0; i < UFA.mon_count; ++i) {
        Monster *m = UFA.mons[i].mon;
        bool live = ufa_mon_alive(m);
        bool los = live && ufa_los(eye, m->pos + (v3){0, m->size.y / 2, 0});
        alive += live;
        ufa_put(i ? ",[%.4f,%.4f,%.4f,%.4f," : "[%.4f,%.4f,%.4f,%.4f,", m->pos.x, m->pos.y, m->pos.z, m->health);
        ufa_put("%.0f,%.0f,%.0f,%.3f]", live, los, m->state, m->size.y);
    }
    ufa_put("],\"alive\":%.0f,\"total\":%.0f,\"dropped\":%.0f,\"ev\":[", alive, UFA.mon_count, UFA.ev_dropped, 0);
    for (u32 i = 0; i < UFA.ev_count; ++i) {
        Ufa_Event *e = UFA.ev + i;
        i32 room = UFA_OUT_SIZE - UFA.out_len;
        i32 n = snprintf(UFA.out + UFA.out_len, room, "%s[\"%s\",%.5f,%d,%u]", i ? "," : "", e->type, (f64)e->amount, e->target, e->tick);
        assert(n >= 0 && n < room, "ufa reply overflow");
        UFA.out_len += n;
    }
    ufa_put("]}", 0, 0, 0, 0);
    UFA.ev_count = 0;
    UFA.ev_dropped = 0;
    ufa_reply();
}

// A new seeded level: the game's own reload (key R in os_main) with seeded generators
static void ufa_reset(App *app, u64 seed) {
    Engine *eng = app->eng;
    ufa_frame_release(app);

    *G->rand = rand_new(seed * 2 + 1);
    eng->rng = rand_new(seed * 4 + 3);
    G->time = 0;

    // Free the old level first, then blank every cached chunk, so generation always sees the
    // zeroed memory of a fresh process. Without this the same seed gives one level on the
    // first reset and another on later ones: maze_get tests x against size_y where it means
    // y, so level_generate reads past the cell array into uninitialised padding of G->tmp
    // and spends a random draw on the result.
    mem_free(app->game->mem);
    app->game = 0;
    for (Chunk *c = G->chunk_cache; c; c = c->next) {
        std_memzero((u8 *)c + CHUNK_HEADER_SIZE, CHUNK_SIZE - CHUNK_HEADER_SIZE);
    }

    G->tmp = mem_new();
    app->game = game_new(&eng->rng);
    mem_free(G->tmp);
    G->tmp = 0;

    Game *game = app->game;
    for (u32 k = 0; k < KEY_COUNT; ++k) eng->gfx->input.key_state[k] = 0;

    UFA.mon_count = 0;
    for (Monster *m = game->monster_list; m; m = m->next) {
        assert(UFA.mon_count < UFA_MAX_MON, "ufa monster table full");
        UFA.mons[UFA.mon_count++] = (Ufa_Mon){.mon = m, .prev_health = m->health};
    }
    UFA.wall_count = 0;
    for (Wall *w = game->level->walls; w; w = w->next) UFA.wall_count++;
    UFA.walls = mem_array_uninit(game->mem, Ufa_Wall, UFA.wall_count);
    u32 ix = 0;
    for (Wall *w = game->level->walls; w; w = w->next) {
        UFA.walls[ix++] = (Ufa_Wall){m4_invert_tr(w->mtx), w->image};
    }
    UFA.prev_health = game->player->health;
    UFA.prev_shoot = 0;
    UFA.ev_count = 0;
    UFA.ev_dropped = 0;
    UFA.over_sent = false;
    UFA.win_sent = false;
    UFA.ticks = 0;
    UFA.steps = 0;

    // Speed only, the outcome is the same. wall_collide returns 0 unless the moved body is
    // within r of the quad, and a body moves far less than 0.5 per tick, so a wall whose
    // centre is further than half the quad diagonal + r + 0.5 cannot touch it. The profile
    // was 1.5 million wall_collide calls per step. UFA_NO_SKIP=1 keeps the full loop, which
    // is how the equivalence was measured (see ADAPTER.md).
    UFA_SKIP_R2 = 1e30f;
    if (game->level->walls && !getenv("UFA_NO_SKIP")) {
        m4 mtx = game->level->walls->mtx;
        f32 half = f_sqrt(v3_length_sq(mtx.x) + v3_length_sq(mtx.y)) / 2;
        f32 reach = half + 0.25f + 0.5f;
        UFA_SKIP_R2 = reach * reach;
    }

    // One idle tick: player_update computes the camera, monster_update the hit quads
    ufa_tick(app, 0, 0, 0, false, false);
    ufa_event("round_start", (f32)UFA.mon_count, -1);
}

static void ufa_listen(i32 port) {
    i32 srv = socket(2, 1, 0);
    assert(srv >= 0, "ufa socket failed");
    i32 one = 1;
    setsockopt(srv, 1, 2, &one, sizeof(one)); // SOL_SOCKET, SO_REUSEADDR
    struct {
        u16 family;
        u16 port_be;
        u32 addr_be;
        u8 pad[8];
    } addr = {2, (u16)(((port & 0xff) << 8) | ((port >> 8) & 0xff)), 0x0100007f, {0}};
    assert(bind(srv, &addr, sizeof(addr)) == 0, "ufa bind failed");
    assert(listen(srv, 1) == 0, "ufa listen failed");
    UFA.fd = accept(srv, 0, 0);
    assert(UFA.fd >= 0, "ufa accept failed");
    setsockopt(UFA.fd, 6, 1, &one, sizeof(one)); // IPPROTO_TCP, TCP_NODELAY
}

// Read one command line into buf, false when the peer is gone
static bool ufa_read_line(char *buf, u32 size) {
    for (;;) {
        for (u32 i = 0; i < UFA.in_len; ++i) {
            if (UFA.in[i] != '\n') continue;
            u32 len = i < size - 1 ? i : size - 1;
            for (u32 k = 0; k < len; ++k) buf[k] = UFA.in[k];
            buf[len] = 0;
            UFA.in_len -= i + 1;
            for (u32 k = 0; k < UFA.in_len; ++k) UFA.in[k] = UFA.in[k + i + 1];
            return true;
        }
        if (UFA.in_len == sizeof(UFA.in)) return false;
        i64 n = recv(UFA.fd, UFA.in + UFA.in_len, sizeof(UFA.in) - UFA.in_len, 0);
        if (n <= 0) return false;
        UFA.in_len += n;
    }
}

// Draw the frame kept from the last tick; the simulation does not advance
static bool ufa_draw(App *app) {
    if (!UFA.frame_pending) return false;
    engine_end(app->eng, (v3){0.02, 0.02, 0.02}, app->game->player->camera);
    app->eng->gfx->tmp = 0; // freed by gfx_end
    mem_free(G->tmp);
    G->tmp = 0;
    UFA.frame_pending = false;
    return true;
}

static void ufa_maybe_run(App *app) {
    char *port = getenv("UFA_HOOK_PORT");
    if (!port || !port[0]) return;

    // Called inside the first shipped frame, which has allocated only this
    mem_free(G->tmp);
    G->tmp = 0;
    ufa_listen(atoi(port));

    char line[256];
    while (ufa_read_line(line, sizeof(line))) {
        u64 seed = 0;
        i32 move = 0, fire = 0, jump = 0, render = 0;
        f32 yaw = 0, pitch = 0;
        if (sscanf(line, "reset %lu", &seed) == 1) {
            ufa_reset(app, seed);
            ufa_reply_state(app);
        } else if (sscanf(line, "step %d %f %f %d %d %d", &move, &yaw, &pitch, &fire, &jump, &render) == 6) {
            for (u32 i = 0; i < UFA_TICKS_PER_STEP; ++i) {
                ufa_tick(app, move, yaw / UFA_TICKS_PER_STEP, pitch / UFA_TICKS_PER_STEP, fire, jump);
            }
            UFA.steps++;
            if (render) ufa_draw(app);
            ufa_reply_state(app);
        } else if (line[0] == 'd') {
            bool drew = ufa_draw(app);
            ufa_put("{\"drawn\":%.0f}", drew, 0, 0, 0);
            ufa_reply();
        } else {
            ufa_put("{\"closed\":1}", 0, 0, 0, 0);
            ufa_reply();
            break;
        }
    }
    os_exit(0);
}
