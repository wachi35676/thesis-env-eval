/* UFA T1 hook for Dungeon of Quake 0.1-alpha (official win64 release).
 *
 * The working copy of dungeon_of_quake.exe has its WINMM.dll import renamed to UFAHK.dll, so the
 * Windows loader maps this DLL into the game (under Wine in WSL). The two winmm functions are
 * forwarded. In DllMain the exe's import table is patched:
 *   QueryPerformanceCounter/Frequency  virtual clock, raylib's frame time becomes a constant
 *   SwapBuffers                        the lockstep gate, once per game frame
 *   GetProcAddress                     wraps the GL draw calls so frames can skip drawing
 *   WriteFile                          drops the per-frame stdout prints
 * Game state is read and written at fixed addresses, taken by disassembling the release exe
 * against its source tag 0.1-alpha (39bc3cb). The exe's sha256 is checked by apply.sh.
 *
 * Protocol: newline JSON on 127.0.0.1:%UFA_PORT%, one client. Nothing here changes game rules.
 */
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

#define IMG 0x140000000ULL
static uint8_t *base;
#define AT(T, va) (*(T *)(base + ((va) - IMG)))
#define PTR(T, va) ((T *)(base + ((va) - IMG)))

/* player_data */
#define V_ROTIMP   0x1401fac10ULL
#define V_HEALTH   0x1401fac1cULL
#define V_EUL      0x1401fac20ULL
#define V_POS      0x1401fac2cULL
#define V_GROUND   0x1401fac38ULL
#define V_VEL      0x1401fac3cULL
#define V_LOOKDIR  0x1401fac48ULL
#define V_PLAYER_END 0x1401faca0ULL
/* gun_data: equipped (i64), lastEquipped (i64), timer, ammo[3] */
#define V_GUN      0x1401ff3f0ULL
#define V_AMMO     0x1401ff404ULL
/* enemy_data */
#define V_ENEMY    0x1401ff410ULL
#define V_DEAD     0x1401ff410ULL
#define V_NGRUNT   0x1401ff414ULL
#define V_GRUNTS   0x1401ff418ULL
#define V_NKNIGHT  0x140200718ULL
#define V_KNIGHTS  0x14020071cULL
#define E_STRIDE   0x4c
#define V_ENEMY_END 0x140201a10ULL
/* map_data */
#define V_STARTPOS 0x140211a60ULL
#define V_FINISHPOS 0x140211a6cULL
#define V_MAPDONE  0x140211a78ULL
#define V_ELEV_MAP 0x140211a80ULL
#define V_NGUNPICK 0x140211ab8ULL
#define V_NHEALTHPICK 0x140211dc0ULL
#define V_MAP_END  0x140211e48ULL
/* others */
#define V_DELTA    0x1401e8000ULL
#define V_FRAMES   0x1401fab70ULL
#define V_TIMEPASSED 0x1401fab78ULL
#define V_PAUSED   0x1401fabd8ULL
#define V_FOVY     0x1401fab34ULL
#define V_RAND     0x140211f50ULL
/* phy_boxcastTilemap(out, &pos, &wishpos, &boxsize, ctx) */
#define V_BOXCAST  0x1400398d0ULL

#define PI 3.14159265358979f
#define PITCH_LIM (PI * 0.5f * 0.95f)
#define FALL_Y (-30.0f * 7.0f * 1.8f)
#define GRUNT_ATTACK 1.7f
#define KNIGHT_ATTACK 1.0f
#define EYE_OFF 0.9f
#define MAXE 64

/* virtual clock: 8 frames of 1/60 s per control step. The tick is rounded up so raylib's
   "frame < target" test is false and it never waits. */
#define QPF 10000000LL
#define FRAME_TICKS 166667LL
#define FRAMES_PER_STEP 8
#define READY_FRAME 12

typedef struct { float x, y, z; } V3;
typedef struct { float tn; V3 n; uint8_t hit; uint8_t pad[3]; } CastOut;
typedef void (*boxcast_fn)(CastOut *, const V3 *, const V3 *, const V3 *, void *);

static BOOL (WINAPI *real_Swap)(HDC);
static FARPROC (WINAPI *real_GPA)(HMODULE, LPCSTR);
static BOOL (WINAPI *real_WriteFile)(HANDLE, LPCVOID, DWORD, LPDWORD, LPOVERLAPPED);
static PROC (WINAPI *real_wglGPA)(LPCSTR);

static int64_t vclock = 1000000000LL;
static int draw_on = 1;
static HWND hwnd;
static long swaps;
static HANDLE h_out;

/* While draw_on is 0 these GL calls return at once. Each gets a small generated thunk, so the
   arguments reach the real function untouched when drawing is on. Everything GL only needs for
   drawing is here; nothing that returns a value is. */
static const char *SKIP[] = {
    "glDrawArrays", "glDrawElements", "glDrawArraysInstanced", "glDrawElementsInstanced", "glClear",
    "glClearColor", "glBindTexture", "glActiveTexture", "glUseProgram", "glBindVertexArray",
    "glBindBuffer", "glBufferSubData", "glEnableVertexAttribArray", "glDisableVertexAttribArray",
    "glVertexAttribPointer", "glVertexAttrib1f", "glVertexAttrib2f", "glVertexAttrib3f", "glVertexAttrib4f",
    "glUniform1i", "glUniform1f", "glUniform2f", "glUniform3f", "glUniform4f", "glUniform1iv", "glUniform1fv",
    "glUniform2fv", "glUniform3fv", "glUniform4fv", "glUniformMatrix4fv", "glBindFramebuffer", "glViewport",
    "glEnable", "glDisable", "glBlendFunc", "glDepthMask", "glLineWidth", 0};
static uint8_t *code;
static size_t code_used;
static PROC thunk(PROC real) {
    if (!code) code = VirtualAlloc(0, 65536, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE);
    uint8_t *c = code + code_used, *p = c;
    *p++ = 0x49; *p++ = 0xBB; *(void **)p = &draw_on; p += 8;                 /* movabs r11, &draw_on */
    *p++ = 0x41; *p++ = 0x83; *p++ = 0x3B; *p++ = 0x00;                       /* cmp dword [r11], 0   */
    *p++ = 0x74; *p++ = 13;                                                   /* je  ret              */
    *p++ = 0x49; *p++ = 0xBB; *(void **)p = (void *)real; p += 8;             /* movabs r11, real     */
    *p++ = 0x41; *p++ = 0xFF; *p++ = 0xE3;                                    /* jmp r11              */
    *p++ = 0xC3;                                                              /* ret                  */
    code_used += 40;
    return (PROC)c;
}
static struct { char name[48]; PROC real, th; } seen[64];
static PROC wrap_gl(LPCSTR n, PROC p) {
    if (!p) return p;
    for (int i = 0; SKIP[i]; i++) {
        if (strcmp(n, SKIP[i])) continue;
        for (int j = 0; j < 64; j++) {
            if (!seen[j].th) { strcpy(seen[j].name, n); seen[j].real = p; seen[j].th = thunk(p); return seen[j].th; }
            if (!strcmp(seen[j].name, n)) return seen[j].th;
        }
    }
    return p;
}
static PROC WINAPI my_wglGPA(LPCSTR n) { return wrap_gl(n, real_wglGPA(n)); }
static FARPROC WINAPI my_GPA(HMODULE h, LPCSTR n) {
    FARPROC p = real_GPA(h, n);
    if (!HIWORD(n)) return p;
    if (!strcmp(n, "wglGetProcAddress")) { *(FARPROC *)&real_wglGPA = p; return p ? (FARPROC)my_wglGPA : p; }
    if (!strncmp(n, "gl", 2)) return (FARPROC)wrap_gl(n, (PROC)p);
    return p;
}
static BOOL WINAPI my_QPC(LARGE_INTEGER *o) { o->QuadPart = vclock; return TRUE; }
static BOOL WINAPI my_QPF(LARGE_INTEGER *o) { o->QuadPart = QPF; return TRUE; }
/* The game seeds its RNG from time.now() before the map load places the health pickups, so a
   fixed wall clock makes the load identical across launches. */
static void WINAPI my_GSTAFT(LPFILETIME o) { o->dwLowDateTime = 0; o->dwHighDateTime = 0x01D80000; }
static BOOL WINAPI my_WriteFile(HANDLE h, LPCVOID b, DWORD n, LPDWORD w, LPOVERLAPPED o) {
    if (h == h_out) { if (w) *w = n; return TRUE; }
    return real_WriteFile(h, b, n, w, o);
}

/* ---------------------------------------------------------------- snapshot */
typedef struct { uint64_t va; size_t len; uint8_t *a, *b; } Range;
static Range ranges[] = {
    {V_ROTIMP, V_PLAYER_END - V_ROTIMP, 0, 0},
    {V_GUN, V_ENEMY - V_GUN, 0, 0},
    {V_ENEMY, V_ENEMY_END - V_ENEMY, 0, 0},
    {V_STARTPOS, V_MAP_END - V_STARTPOS, 0, 0},
    {V_DELTA, 4, 0, 0}, {V_TIMEPASSED, 4, 0, 0}, {V_PAUSED, 1, 0, 0}, {V_RAND, 16, 0, 0},
};
#define NR (sizeof(ranges) / sizeof(ranges[0]))
/* map_data.elevatorHeights is an Odin map whose entries live on the heap: 24 bytes each
   (hash, next, key, value). Nothing inserts after the load, so the block never moves. */
static uint8_t *elev, *elev_a, *elev_b;
static size_t elev_len;
static void snap_alloc(void) {
    for (size_t i = 0; i < NR; i++) { ranges[i].a = malloc(ranges[i].len); ranges[i].b = malloc(ranges[i].len); }
    elev = *(uint8_t **)(base + (V_ELEV_MAP + 16 - IMG));
    elev_len = (size_t)(*(int64_t *)(base + (V_ELEV_MAP + 24 - IMG))) * 24;
    elev_a = malloc(elev_len + 1); elev_b = malloc(elev_len + 1);
}
static void snap(int b) {
    for (size_t i = 0; i < NR; i++) memcpy(b ? ranges[i].b : ranges[i].a, PTR(uint8_t, ranges[i].va), ranges[i].len);
    if (elev_len) memcpy(b ? elev_b : elev_a, elev, elev_len);
}
static void restore(int b) {
    for (size_t i = 0; i < NR; i++) memcpy(PTR(uint8_t, ranges[i].va), b ? ranges[i].b : ranges[i].a, ranges[i].len);
    if (elev_len) memcpy(elev, b ? elev_b : elev_a, elev_len);
}

/* ---------------------------------------------------------------- events */
static char ev[1 << 16];
static size_t evn;
static int tick;
static float prev_hp, prev_ey[2][MAXE], prev_at[2][MAXE];
static float prev_y;
static int prev_ammo[3], prev_ngp, prev_nhp, was_dead, was_fin;
static const char *last_src = "unknown";
static char last_id[48] = "unknown";

static void add_ev(const char *t, const char *src, const char *tgt, double amt, const char *detail) {
    if (evn + 256 > sizeof(ev)) return;
    evn += sprintf(ev + evn, "%s{\"t\":\"%s\",\"tick\":%d,\"s\":\"%s\",\"g\":\"%s\",\"a\":%.4f,\"d\":\"%s\"}",
                   evn ? "," : "", t, tick, src, tgt, amt, detail);
}
static uint8_t *ent(int k, int i) { return PTR(uint8_t, k ? V_KNIGHTS : V_GRUNTS) + i * E_STRIDE; }
static float *e_hp(int k, int i) { return (float *)(ent(k, i) + (k ? 0x0c : 0x1c)); }
static float *e_at(int k, int i) { return (float *)(ent(k, i) + (k ? 0x1c : 0x0c)); }
static V3 *e_pos(int k, int i) { return (V3 *)(ent(k, i) + 0x10); }
static V3 *e_vel(int k, int i) { return (V3 *)(ent(k, i) + (k ? 0x20 : 0x30)); }
static uint8_t e_mov(int k, int i) { return *(ent(k, i) + (k ? 0x3c : 0x2c)); }
static int e_n(int k) { int n = AT(int, k ? V_NKNIGHT : V_NGRUNT); return n < 0 ? 0 : n > MAXE ? MAXE : n; }

static void take_prev(void) {
    prev_hp = AT(float, V_HEALTH);
    prev_y = PTR(V3, V_POS)->y;
    for (int k = 0; k < 2; k++) for (int i = 0; i < e_n(k); i++) { prev_ey[k][i] = *e_hp(k, i); prev_at[k][i] = *e_at(k, i); }
    memcpy(prev_ammo, PTR(int, V_AMMO), 12);
    prev_ngp = AT(int, V_NGUNPICK);
    prev_nhp = AT(int, V_NHEALTHPICK);
    was_dead = prev_hp <= 0;
    was_fin = AT(uint8_t, V_MAPDONE);
}
static const char *GUN[4] = {"shotgun", "machinegun", "laserrifle", "?"};

static void diff_frame(void) {
    float hp = AT(float, V_HEALTH);
    int fired = 0;
    int *am = PTR(int, V_AMMO);
    const char *gun = GUN[AT(int64_t, V_GUN) & 3];
    for (int g = 0; g < 3; g++) {
        if (am[g] < prev_ammo[g] && !(hp > 0 && prev_hp <= 0)) { fired = 1; add_ev("weapon_fired", "player", "", 1, GUN[g]); }
    }
    for (int k = 0; k < 2; k++) for (int i = 0; i < e_n(k); i++) {
        float h = *e_hp(k, i), p = prev_ey[k][i];
        char id[16];
        if (h < p) {
            sprintf(id, "%s%d", k ? "knight" : "grunt", i);
            if (fired && h != -1.0f) {
                add_ev("hit", "player", id, p - h, gun);
                add_ev("damage_dealt", "player", id, p - h, gun);
                if (p > 0 && h <= 0) add_ev("kill", "player", id, 1, gun);
            } else if (p > 0 && h <= 0) {
                add_ev("kill", "world", id, 1, "hazard_no_agent_credit");
            }
        }
    }
    if (hp < prev_hp) {
        float dh = prev_hp - hp;
        const char *det = "unknown";
        static char sid[16];
        int by_enemy = 0;
        for (int k = 0; k < 2 && !by_enemy; k++) for (int i = 0; i < e_n(k); i++) {
            float at = *e_at(k, i), want = k ? KNIGHT_ATTACK : GRUNT_ATTACK;
            if (at == want && prev_at[k][i] != want && *e_hp(k, i) > 0) {
                sprintf(sid, "%s%d", k ? "knight" : "grunt", i);
                by_enemy = 1; det = "enemy_attack"; break;
            }
        }
        if (!by_enemy) {
            if (prev_y < FALL_Y) det = "hazard_fall";
            else if (fabsf(dh - 5.0f) < 0.01f) det = "hazard_thorns";
        }
        if (prev_hp > 0) {
            add_ev("damage_taken", by_enemy ? sid : "world", "player", dh, det);
            last_src = by_enemy ? "enemy" : "world";
            snprintf(last_id, sizeof last_id, "%s:%s", by_enemy ? sid : "world", det);
        }
    }
    if (hp <= 0 && !was_dead) add_ev("death", last_src, "player", 1, last_id);
    if (hp > 0 && was_dead) add_ev("respawn", "world", "player", 1, "world_reset");
    if (AT(int, V_NGUNPICK) < prev_ngp) add_ev("pickup", "player", "", 1, "ammo");
    if (AT(int, V_NHEALTHPICK) < prev_nhp) add_ev("pickup", "player", "", 1, "health");
    if (AT(uint8_t, V_MAPDONE) && !was_fin) {
        add_ev("objective", "player", "", 1, "level_finish_portal");
        add_ev("round_end", "world", "", 1, "level_finished");
    }
    take_prev();
}

/* ---------------------------------------------------------------- input */
typedef struct { unsigned vk, scan; int down; } Key;
enum { K_W, K_S, K_A, K_D, K_SPACE, K_1, K_2, K_3, K_N };
static Key keys[K_N] = {{'W', 0x11, 0}, {'S', 0x1f, 0}, {'A', 0x1e, 0}, {'D', 0x20, 0},
                        {VK_SPACE, 0x39, 0}, {'1', 2, 0}, {'2', 3, 0}, {'3', 4, 0}};
static int lmb;
static void set_key(int k, int down) {
    if (keys[k].down == down) return;
    keys[k].down = down;
    PostMessageW(hwnd, down ? WM_KEYDOWN : WM_KEYUP, keys[k].vk,
                 1 | (keys[k].scan << 16) | (down ? 0 : 0xC0000000u));
}
static void set_lmb(int down) {
    if (lmb == down) return;
    lmb = down;
    PostMessageW(hwnd, down ? WM_LBUTTONDOWN : WM_LBUTTONUP, down ? MK_LBUTTON : 0, MAKELPARAM(320, 180));
}
static void all_up(void) { for (int i = 0; i < K_N; i++) set_key(i, 0); set_lmb(0); }

static float yaw_rate, pitch_rate; /* radians per frame */
static int frames_left, weapon_key = -1, pending_shot;
static void apply_frame(void) {
    float *e = PTR(float, V_EUL);
    e[1] += yaw_rate;
    e[0] -= pitch_rate;
    if (e[0] > PITCH_LIM) e[0] = PITCH_LIM;
    if (e[0] < -PITCH_LIM) e[0] = -PITCH_LIM;
}

/* ---------------------------------------------------------------- socket */
static SOCKET cli = INVALID_SOCKET;
static char rbuf[4096];
static int rlen;
static void die(void) { ExitProcess(0); }
static void wire_up(void) {
    WSADATA w;
    WSAStartup(MAKEWORD(2, 2), &w);
    const char *ps = getenv("UFA_PORT");
    int port = ps ? atoi(ps) : 40380;
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    int one = 1;
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, (char *)&one, sizeof one);
    struct sockaddr_in a; memset(&a, 0, sizeof a);
    a.sin_family = AF_INET; a.sin_port = htons((u_short)port); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(s, (struct sockaddr *)&a, sizeof a) || listen(s, 1)) die();
    cli = accept(s, 0, 0);
    if (cli == INVALID_SOCKET) die();
    setsockopt(cli, IPPROTO_TCP, TCP_NODELAY, (char *)&one, sizeof one);
    closesocket(s);
}
static void send_all(const char *p, size_t n) {
    while (n) { int r = send(cli, p, (int)n, 0); if (r <= 0) die(); p += r; n -= r; }
}
static int read_line(char *out, int cap) {
    for (;;) {
        char *nl = memchr(rbuf, '\n', rlen);
        if (nl) {
            int n = (int)(nl - rbuf);
            if (n >= cap) n = cap - 1;
            memcpy(out, rbuf, n); out[n] = 0;
            int used = (int)(nl - rbuf) + 1;
            memmove(rbuf, rbuf + used, rlen - used); rlen -= used;
            return n;
        }
        if (rlen >= (int)sizeof rbuf) rlen = 0;
        int r = recv(cli, rbuf + rlen, (int)sizeof rbuf - rlen, 0);
        if (r <= 0) die();
        rlen += r;
    }
}
static const char *find_key(const char *l, const char *k) {
    char pat[32]; snprintf(pat, sizeof pat, "\"%s\":", k);
    const char *p = strstr(l, pat);
    return p ? p + strlen(pat) : NULL;
}
static int geti(const char *l, const char *k, int d) { const char *p = find_key(l, k); return p ? atoi(p) : d; }
static double getd(const char *l, const char *k, double d) { const char *p = find_key(l, k); return p ? atof(p) : d; }
static long long getll(const char *l, const char *k, long long d) { const char *p = find_key(l, k); return p ? _atoi64(p) : d; }

/* the game's own tilemap raycast from the eye to a point */
static int los_to(V3 tgt) {
    V3 p = *PTR(V3, V_POS); p.y += EYE_OFF;
    V3 box = {0, 0, 0};
    CastOut o; memset(&o, 0, sizeof o);
    float dx = tgt.x - p.x, dy = tgt.y - p.y, dz = tgt.z - p.z;
    float d = sqrtf(dx * dx + dy * dy + dz * dz);
    ((boxcast_fn)(base + (V_BOXCAST - IMG)))(&o, &p, &tgt, &box, 0);
    return !o.hit || o.tn >= d - 0.01f;
}

static char sb[1 << 17];
static void send_state(void) {
    size_t n = 0;
    V3 *p = PTR(V3, V_POS), *v = PTR(V3, V_VEL), *l = PTR(V3, V_LOOKDIR);
    float *eu = PTR(float, V_EUL);
    int *am = PTR(int, V_AMMO);
    n += sprintf(sb + n, "{\"tick\":%d,\"frames\":%lld,\"p\":[%.5f,%.5f,%.5f],\"v\":[%.5f,%.5f,%.5f],"
                 "\"l\":[%.6f,%.6f,%.6f],\"e\":[%.6f,%.6f,%.6f],\"hp\":%.4f,\"gun\":%d,\"am\":[%d,%d,%d],"
                 "\"gt\":%d,\"paused\":%d,\"fin\":%d,\"dead\":%d,\"fov\":%.3f,\"tp\":%.7f,\"es\":[",
                 tick, (long long)AT(int64_t, V_FRAMES), p->x, p->y, p->z, v->x, v->y, v->z, l->x, l->y, l->z,
                 eu[0], eu[1], eu[2], AT(float, V_HEALTH), (int)AT(int64_t, V_GUN), am[0], am[1], am[2],
                 AT(uint8_t, V_GROUND) & 1, AT(uint8_t, V_PAUSED) & 1, AT(uint8_t, V_MAPDONE) & 1,
                 AT(int, V_DEAD), AT(float, V_FOVY), (double)AT(float, V_TIMEPASSED));
    int first = 1;
    for (int k = 0; k < 2; k++) for (int i = 0; i < e_n(k); i++) {
        V3 c = *e_pos(k, i), w = *e_vel(k, i);
        float h = *e_hp(k, i);
        int los = h > 0 ? los_to(c) : 0;
        n += sprintf(sb + n, "%s[%d,%d,%.5f,%.5f,%.5f,%.4f,%d,%.5f,%.5f,%.5f,%d]", first ? "" : ",", k, i,
                     c.x, c.y, c.z, h, los, w.x, w.y, w.z, e_mov(k, i) & 1);
        first = 0;
    }
    V3 *fp = PTR(V3, V_FINISHPOS), *sp = PTR(V3, V_STARTPOS);
    n += sprintf(sb + n, "],\"ngp\":%d,\"nhp\":%d,\"finish\":[%.3f,%.3f,%.3f],\"start\":[%.3f,%.3f,%.3f],\"ev\":[",
                 AT(int, V_NGUNPICK), AT(int, V_NHEALTHPICK), fp->x, fp->y, fp->z, sp->x, sp->y, sp->z);
    memcpy(sb + n, ev, evn); n += evn;
    n += sprintf(sb + n, "]}\n");
    evn = 0;
    send_all(sb, n);
}

static void do_reset(const char *l) {
    long long seed = getll(l, "seed", 1);
    restore(0);
    /* the same PCG seeding as the game's rand.init */
    uint64_t *rd = PTR(uint64_t, V_RAND), s = (uint64_t)seed * 0x9E3779B97F4A7C15ULL + 0x5e6684f4b3960000ULL;
    rd[1] = s * 2 + 1;
    rd[0] = ((s * 3 + 1) * 0x5851f42d4c957f2dULL) + s * 2 + 1;
    all_up();
    yaw_rate = pitch_rate = 0; frames_left = 0; tick = 0; evn = 0; weapon_key = -1;
    strcpy(last_id, "unknown"); last_src = "unknown";
    take_prev();
}

static void command_loop(void) {
    char line[1024];
    for (;;) {
        read_line(line, sizeof line);
        if (strstr(line, "\"cmd\":\"step\"")) {
            int mv = geti(line, "move", 0);
            set_key(K_W, mv == 1); set_key(K_S, mv == 2); set_key(K_A, mv == 3); set_key(K_D, mv == 4);
            set_key(K_SPACE, geti(line, "jump", 0) != 0);
            set_lmb(geti(line, "fire", 0) != 0);
            yaw_rate = (float)(getd(line, "yaw", 0) * PI / 180.0 / FRAMES_PER_STEP);
            pitch_rate = (float)(getd(line, "pitch", 0) * PI / 180.0 / FRAMES_PER_STEP);
            if (geti(line, "next_weapon", 0)) {
                int cur = (int)AT(int64_t, V_GUN);
                weapon_key = K_1 + (cur + 1) % 3;
                set_key(weapon_key, 1);
            }
            frames_left = FRAMES_PER_STEP;
            tick++;
            apply_frame();
            return;
        } else if (strstr(line, "\"cmd\":\"reset\"")) {
            do_reset(line);
            send_state();
        } else if (strstr(line, "\"cmd\":\"shot\"")) {
            /* draw exactly one frame, then put the simulation back */
            snap(1);
            draw_on = 1;
            pending_shot = 1;
            return;
        } else if (strstr(line, "\"cmd\":\"state\"")) {
            send_state();
        } else if (strstr(line, "\"cmd\":\"close\"")) {
            die();
        } else {
            const char *m = "{\"error\":\"unknown command\"}\n";
            send_all(m, strlen(m));
        }
    }
}

static BOOL WINAPI my_Swap(HDC dc) {
    static int ready;
    if (!hwnd) hwnd = WindowFromDC(dc);
    swaps++;
    vclock += FRAME_TICKS;
    if (draw_on) real_Swap(dc);
    if (swaps < READY_FRAME) return TRUE;
    if (!ready) {
        ready = 1;
        snap_alloc();
        snap(0);
        take_prev();
        wire_up();
        draw_on = getenv("UFA_DRAW") != NULL;
        command_loop();
        return TRUE;
    }
    if (pending_shot) {
        pending_shot = 0;
        restore(1);
        draw_on = getenv("UFA_DRAW") != NULL;
        const char *m = "{\"ok\":1}\n";
        send_all(m, strlen(m));
        command_loop();
        return TRUE;
    }
    diff_frame();
    if (weapon_key >= 0) { set_key(weapon_key, 0); weapon_key = -1; }
    if (--frames_left > 0) { apply_frame(); return TRUE; }
    yaw_rate = pitch_rate = 0;
    send_state();
    command_loop();
    return TRUE;
}

/* ---------------------------------------------------------------- IAT */
static void patch(const char *dll, const char *fn, void *to, void **orig) {
    IMAGE_DOS_HEADER *d = (IMAGE_DOS_HEADER *)base;
    IMAGE_NT_HEADERS *nt = (IMAGE_NT_HEADERS *)(base + d->e_lfanew);
    IMAGE_IMPORT_DESCRIPTOR *id = (IMAGE_IMPORT_DESCRIPTOR *)(base + nt->OptionalHeader.DataDirectory[1].VirtualAddress);
    for (; id->Name; id++) {
        if (_stricmp((char *)base + id->Name, dll)) continue;
        IMAGE_THUNK_DATA *o = (IMAGE_THUNK_DATA *)(base + id->OriginalFirstThunk);
        IMAGE_THUNK_DATA *f = (IMAGE_THUNK_DATA *)(base + id->FirstThunk);
        for (; o->u1.AddressOfData; o++, f++) {
            if (IMAGE_SNAP_BY_ORDINAL(o->u1.Ordinal)) continue;
            IMAGE_IMPORT_BY_NAME *n = (IMAGE_IMPORT_BY_NAME *)(base + o->u1.AddressOfData);
            if (strcmp((char *)n->Name, fn)) continue;
            DWORD old;
            VirtualProtect(&f->u1.Function, 8, PAGE_READWRITE, &old);
            if (orig) *orig = (void *)f->u1.Function;
            f->u1.Function = (ULONG_PTR)to;
            VirtualProtect(&f->u1.Function, 8, old, &old);
            return;
        }
    }
}
BOOL WINAPI DllMain(HINSTANCE h, DWORD r, LPVOID x) {
    (void)h; (void)x;
    if (r == DLL_PROCESS_ATTACH) {
        base = (uint8_t *)GetModuleHandleW(NULL);
        h_out = GetStdHandle(STD_OUTPUT_HANDLE);
        patch("KERNEL32.dll", "QueryPerformanceCounter", my_QPC, NULL);
        patch("KERNEL32.dll", "QueryPerformanceFrequency", my_QPF, NULL);
        patch("KERNEL32.dll", "GetSystemTimeAsFileTime", my_GSTAFT, NULL);
        patch("KERNEL32.dll", "GetProcAddress", my_GPA, (void **)&real_GPA);
        patch("KERNEL32.dll", "WriteFile", my_WriteFile, (void **)&real_WriteFile);
        patch("GDI32.dll", "SwapBuffers", my_Swap, (void **)&real_Swap);
    }
    return TRUE;
}
