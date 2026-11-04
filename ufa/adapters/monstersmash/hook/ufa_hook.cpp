// T1 hook for MonsterSmash. It links with the game's own unmodified logic. The platform shim's
// PeekMessage is the lockstep point: the game's MainLoop runs as shipped and calls it once per
// loop. Time, keys, mouse and messages reach the game through the Win32 entry points a player's
// input uses. Protocol: newline JSON over TCP on 127.0.0.1. Reset forks from the pristine menu
// state, so every episode starts from byte-identical memory.
#include "../include/Main.h"
#include "../include/Camera.h"
#include "../include/Quake3Bsp.h"
#include "../include/Frustum.h"
#include "../include/MD2Model.h"
#include "../include/Entity.h"
#include "../include/Weapon.h"
#include "../include/Sound.h"
#include "../include/Menu.h"
#include "../include/AI.h"
#include <dirent.h>
#include <errno.h>
#include <new>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

extern "C" void *ufa_gl_proc(const char *);
extern "C" void *ufa_gl_context(int, int);
extern "C" void ufa_gl_viewport(int, int);
extern "C" int ufa_gl_dump(const char *, int, int);

extern CVector3 g_vVelocity;
extern CRay Ray, Ray2;
extern AI *enemy;
extern bool sndweapplayed;

// ------------------------------------------------------------------ allocation
// Default (pass 3): new is plain malloc, as the C++ runtime's own operator new, so the shipped
// out-of-bounds enemy[18] read and write (INJECTION.md, D1) land on whatever the heap holds
// after the 18-element array, as in any build of this source. The pass 1 to 2 behaviour, new
// zero-filled with slack so enemy[18] is a defined all-zero object, is an opt-in diagnostic:
// UFA_ZERO_HEAP=1 (adapter config zero_heap). It changes what the game's own code reads.
static int zero_heap() {
  static int z = -1;
  if (z < 0) { const char *e = getenv("UFA_ZERO_HEAP"); z = (e && *e && *e != '0') ? 1 : 0; }
  return z;
}
static void *ufa_alloc(size_t n, size_t slack) {
  void *p = zero_heap() ? calloc(1, n + slack) : malloc(n ? n : 1);
  if (!p) throw std::bad_alloc();
  return p;
}
void *operator new(size_t n) throw(std::bad_alloc) { return ufa_alloc(n, 16); }
void *operator new[](size_t n) throw(std::bad_alloc) { return ufa_alloc(n, 512); }
void operator delete(void *p) throw() { free(p); }
void operator delete[](void *p) throw() { free(p); }

// ------------------------------------------------------------------ virtual clock
static const int FPS = 60;              // game frames per second
static const int FRAMES_PER_STEP = 8;   // 8 / 60 s = 133.33 ms
static long g_frames = 0;
static DWORD now_ms() { return (DWORD)(1000 + (g_frames * 1000) / FPS); }
DWORD timeGetTime(void) { return now_ms(); }
DWORD GetTickCount(void) { return now_ms(); }

// ------------------------------------------------------------------ input
static bool k_w, k_s, k_a, k_d;
static POINT g_cursor = {400, 300};
static int g_dx[FRAMES_PER_STEP], g_dy[FRAMES_PER_STEP];
short GetKeyState(int vk) {
  bool on = (vk == 'W' && k_w) || (vk == 'S' && k_s) || (vk == 'A' && k_a) || (vk == 'D' && k_d);
  return on ? (short)0x80 : 0;
}
BOOL GetCursorPos(POINT *p) { *p = g_cursor; return 1; }
BOOL SetCursorPos(int x, int y) { g_cursor.x = x; g_cursor.y = y; return 1; }
BOOL GetClientRect(HWND, RECT *r) { r->left = 0; r->top = 0; r->right = SCREEN_WIDTH; r->bottom = SCREEN_HEIGHT; return 1; }
HGLRC wglCreateContext(HDC) { return (HGLRC)ufa_gl_context(SCREEN_WIDTH, SCREEN_HEIGHT); }
BOOL wglMakeCurrent(HDC, HGLRC) { return 1; }
void *wglGetProcAddress(const char *n) { return ufa_gl_proc(n); }

// Case-insensitive open with backslashes accepted, as the game ran on Windows.
extern "C" FILE *__real_fopen(const char *, const char *);
extern "C" FILE *__wrap_fopen(const char *path, const char *mode) {
  char p[512]; strncpy(p, path, sizeof(p) - 1); p[sizeof(p) - 1] = 0;
  for (char *c = p; *c; c++) if (*c == '\\') *c = '/';
  FILE *f = __real_fopen(p, mode);
  if (f || mode[0] != 'r') return f;
  char out[512] = ""; char *save = 0;
  bool rel = p[0] != '/';
  strcpy(out, rel ? "." : "");
  for (char *tok = strtok_r(p, "/", &save); tok; tok = strtok_r(0, "/", &save)) {
    if (!strcmp(tok, ".")) continue;
    DIR *d = opendir(out[0] ? out : "/"); if (!d) return 0;
    struct dirent *e; char hit[256] = "";
    while ((e = readdir(d))) if (!strcasecmp(e->d_name, tok)) { strcpy(hit, e->d_name); break; }
    closedir(d);
    if (!hit[0]) return 0;
    strcat(out, "/"); strcat(out, hit);
  }
  return __real_fopen(out, mode);
}

// ------------------------------------------------------------------ channel
static int g_sock = -1;
static FILE *g_replay = 0, *g_trace = 0;
static const char *g_shot = 0;
static long g_replay_steps = 0;

static bool read_line(char *buf, int n) {
  int i = 0;
  while (i < n - 1) {
    char c; ssize_t r = recv(g_sock, &c, 1, 0);
    if (r <= 0) return false;
    if (c == '\n') break;
    buf[i++] = c;
  }
  buf[i] = 0; return true;
}
static void send_all(const char *b, size_t n) {
  while (n) { ssize_t r = send(g_sock, b, n, 0); if (r <= 0) _exit(0); b += r; n -= r; }
}

// ------------------------------------------------------------------ events
static char g_ev[65536]; static int g_evn; static long g_tick;
static void add_ev(const char *type, const char *src, const char *tgt, double amt, const char *detail) {
  if (g_evn > (int)sizeof(g_ev) - 512) return;
  g_evn += snprintf(g_ev + g_evn, sizeof(g_ev) - g_evn, "%s[\"%s\",\"%s\",\"%s\",%.3f,\"%s\"]",
                    g_evn ? "," : "", type, src, tgt, amt, detail);
}
struct Snap { int ammo, hp, frags; int eh[18]; bool el[18]; bool pick[6]; bool dead, vict; };
static Snap g_s;
static CEntity *pick_ent(int i) {
  CEntity *a[6] = {&health1, &health2, &health3, &ammo1, &ammo2, &ammo3}; return a[i];
}
static void snap(Snap &s) {
  s.ammo = player_ammo; s.hp = player_health; s.frags = player_frags;
  for (int i = 0; i < 18; i++) { s.eh[i] = enemy[i].health; s.el[i] = enemy[i].live; }
  for (int i = 0; i < 6; i++) s.pick[i] = pick_ent(i)->pickedup;
  s.dead = deadactive; s.vict = victoryactive;
}
static CVector3 eye() { return g_Camera.m_vPosition; }
static bool los_to(int i) {
  CVector3 a = eye(), b(enemy[i].posX, enemy[i].posY + 30.0f, enemy[i].posZ);
  return g_Level.Trace1(&a, &b, 0) >= 1.0f;       // the game's own crosshair trace
}
static void diff_events() {
  Snap n; snap(n); char t[32];
  if (n.ammo < g_s.ammo) add_ev("weapon_fired", "self", "", g_s.ammo - n.ammo, "rifle");
  int killed = 0;
  for (int i = 0; i < 18; i++) {
    snprintf(t, sizeof t, "monster_%d", i);
    if (n.eh[i] < g_s.eh[i]) {
      const char *d = los_to(i) ? "clear" : "through_wall";
      add_ev("hit", "self", t, g_s.eh[i] - n.eh[i], d);
      add_ev("damage_dealt", "self", t, g_s.eh[i] - n.eh[i], d);
    }
    if (g_s.el[i] && !n.el[i]) { add_ev("kill", "self", t, 1, enemy[i].counter >= 2 ? "final_death" : "first_death_respawns_after_30s"); killed++; }
    if (!g_s.el[i] && n.el[i]) add_ev("respawn", "game", t, 0, "monster_second_life");
  }
  if (n.frags - g_s.frags > killed) add_ev("kill", "self", "phantom_18", n.frags - g_s.frags - killed, "out_of_bounds_enemy_slot_defect_D1");
  if (n.hp < g_s.hp) {
    const char *src = "monster"; char sb[32];
    for (int k = 0; k < 18; k++) if (enemy[k].BB.intersect(Ray2)) { snprintf(sb, sizeof sb, "monster_%d", k); src = sb; break; }
    add_ev("damage_taken", src, "self", g_s.hp - n.hp, "contact");
  }
  static const char *pn[6] = {"health1", "health2", "health3", "ammo1", "ammo2", "ammo3"};
  for (int i = 0; i < 6; i++) if (!g_s.pick[i] && n.pick[i]) add_ev("pickup", "self", pn[i], i < 3 ? 10 : 5, i < 3 ? "health" : "ammo");
  if (!g_s.dead && n.dead) { add_ev("death", "game", "self", 1, "health_below_1"); add_ev("round_end", "game", "", 0, "death"); }
  if (!g_s.vict && n.vict) { add_ev("objective", "self", "", 36, "all_monsters_killed_twice"); add_ev("round_end", "game", "", 0, "victory"); }
  g_s = n;
}

// ------------------------------------------------------------------ state reply
// The game's own clock: CalculateFrameRate() keeps the last timeGetTime() it read, in seconds,
// in a function-local static (Camera.cpp). It is not linkable, so apply.sh measures its offset
// from g_FrameInterval in Camera.o, where both live in one .bss, and passes it in.
#ifndef UFA_FRAMETIME_OFF
#error "build through apply.sh"
#endif
extern double g_FrameInterval;
static double game_clock() { return *(double *)((char *)&g_FrameInterval + UFA_FRAMETIME_OFF); }
static char g_out[1 << 17];
static void reply() {
  CVector3 p = g_Camera.m_vPosition, v = g_Camera.m_vView, d = v - p;
  double len = sqrt(d.x * d.x + d.y * d.y + d.z * d.z);
  int n = snprintf(g_out, sizeof g_out,
    "{\"tick\":%ld,\"ms\":%u,\"frames\":%ld,\"cam\":[%.5f,%.5f,%.5f],\"dir\":[%.6f,%.6f,%.6f],\"vy\":%.5f,"
    "\"hp\":%d,\"ammo\":%d,\"frags\":%d,\"active\":%d,\"dead\":%d,\"victory\":%d,\"ground\":%d,"
    "\"fi\":%.6f,\"gclock\":%.6f,\"shot_reach\":%.3f,\"weapon_busy\":%d,\"actors\":[",
    g_tick, now_ms(), g_frames, p.x, p.y, p.z, d.x, d.y, d.z, g_vVelocity.y, player_health, player_ammo,
    player_frags, (int)gameactive, (int)deadactive, (int)victoryactive, (int)g_Level.IsOnGround(),
    g_FrameInterval, game_clock(), len * len, (int)sndweapplayed);
  for (int i = 0; i < 18; i++)
    n += snprintf(g_out + n, sizeof g_out - n, "%s[%.3f,%.3f,%.3f,%d,%d,%d,%d]", i ? "," : "",
                  enemy[i].posX, enemy[i].posY, enemy[i].posZ, enemy[i].health, (int)enemy[i].live,
                  enemy[i].live ? (int)los_to(i) : 0, enemy[i].counter);
  // each monster's hit box height range relative to its pos, the game's own BB (target_height)
  n += snprintf(g_out + n, sizeof g_out - n, "],\"bby\":[");
  for (int i = 0; i < 18; i++)
    n += snprintf(g_out + n, sizeof g_out - n, "%s[%.3f,%.3f]", i ? "," : "",
                  enemy[i].BB.getMin().y - enemy[i].posY, enemy[i].BB.getMax().y - enemy[i].posY);
  n += snprintf(g_out + n, sizeof g_out - n, "],\"pick\":[");
  for (int i = 0; i < 6; i++) n += snprintf(g_out + n, sizeof g_out - n, "%s%d", i ? "," : "", (int)pick_ent(i)->pickedup);
  n += snprintf(g_out + n, sizeof g_out - n, "],\"events\":[%s]}\n", g_ev);
  g_evn = 0; g_ev[0] = 0;
  if (g_trace) fwrite(g_out, 1, n, g_trace);
  if (g_sock >= 0) send_all(g_out, n);
}

// ------------------------------------------------------------------ one control step
static double g_carry_x, g_carry_y;
static bool g_click, g_space;
static bool g_prev_fire;
static double g_pitch_clamp = 0;   // 0 is off, the shipped default
// look (contract 1.1): a continuous (dyaw, dpitch) in degrees, positive left and up. It goes
// through the same mouse path as turn and pitch, as pixels spread evenly over the step's 8
// frames, so the view turns at a rate and never snaps (ruling R10).
static void plan_step(int move, int turn, int pitch, int fire, int jump,
                      bool look = false, double ly = 0, double lp = 0) {
  k_w = move == 1; k_s = move == 2; k_a = move == 3; k_d = move == 4;
  static const double TD[5] = {0, 9.2, -9.2, 27.5, -27.5};   // positive is left
  double px = TD[turn] * M_PI / 180.0 * 500.0;               // game: 500 pixels per radian
  double py = pitch == 1 ? 9.2 * M_PI / 180.0 * 500.0 : pitch == 2 ? -9.2 * M_PI / 180.0 * 500.0 : 0;
  // Default (pass 3): no pitch stop, as shipped. SetViewByMouse keeps currentRotX but never
  // clamps (INJECTION.md, D6), so a player's mouse can carry the view over the pole. A stop at
  // +-g_pitch_clamp degrees is an opt-in diagnostic: UFA_PITCH_CLAMP=<deg> (config pitch_clamp).
  CVector3 d = g_Camera.m_vView - g_Camera.m_vPosition;
  double cur = atan2(d.y, sqrt(d.x * d.x + d.z * d.z)) * 180.0 / M_PI;
  if (g_pitch_clamp > 0) {
    if (pitch == 1 && cur + 9.2 > g_pitch_clamp) py = 0;
    if (pitch == 2 && cur - 9.2 < -g_pitch_clamp) py = 0;
  }
  if (look) {
    double tgt = cur + lp;
    if (g_pitch_clamp > 0) {
      if (tgt > g_pitch_clamp) tgt = g_pitch_clamp;
      if (tgt < -g_pitch_clamp) tgt = -g_pitch_clamp;
    }
    px = ly * M_PI / 180.0 * 500.0;
    py = (tgt - cur) * M_PI / 180.0 * 500.0;
  }
  double tx = px + g_carry_x, ty = py + g_carry_y;
  int ix = (int)floor(tx + 0.5), iy = (int)floor(ty + 0.5);
  g_carry_x = (turn || look) ? tx - ix : 0; g_carry_y = (pitch || look) ? ty - iy : 0;
  for (int i = 0; i < FRAMES_PER_STEP; i++) {
    g_dx[i] = ix * (i + 1) / FRAMES_PER_STEP - ix * i / FRAMES_PER_STEP;
    g_dy[i] = iy * (i + 1) / FRAMES_PER_STEP - iy * i / FRAMES_PER_STEP;
  }
  // The game fires on WM_LBUTTONDOWN, which Windows sends once per press. A fire held over
  // several steps is one press, so only a step where fire goes from 0 to 1 clicks.
  g_click = fire != 0 && !g_prev_fire; g_prev_fire = fire != 0; g_space = jump != 0;
}

enum { ST_PARENT, ST_MENU, ST_LOAD, ST_SETTLE, ST_RUN };
static int g_state = ST_PARENT, g_left = 0, g_fi = 0;
static void fork_server();
static bool next_command();

static void set_msg(MSG *m, UINT id, WPARAM w) { memset(m, 0, sizeof *m); m->message = id; m->wParam = w; }

BOOL PeekMessage(MSG *m, HWND, UINT, UINT, UINT) {
  static bool frame_ran = false;
  if (frame_ran) { g_frames++; frame_ran = false; if (g_state == ST_RUN || g_state == ST_SETTLE) diff_events(); }
  switch (g_state) {
    case ST_PARENT:
      fork_server();                // returns in a fresh child only
      g_state = ST_MENU;
      /* fall through */
    case ST_MENU:
      g_cursor.x = 545; g_cursor.y = 265;     // the game's Play button at 800x600
      g_state = ST_LOAD; set_msg(m, WM_LBUTTONDOWN, 0); return 1;
    case ST_LOAD:
      g_state = ST_SETTLE; g_left = FRAMES_PER_STEP;
      set_msg(m, WM_LBUTTONDOWN, 0); return 1;    // this click loads the level and starts play
    case ST_SETTLE:
      g_cursor.x = SCREEN_WIDTH >> 1; g_cursor.y = SCREEN_HEIGHT >> 1;
      if (g_left == FRAMES_PER_STEP) { /* enemy[] exists from here on */ }
      if (g_left-- > 0) { if (g_left == FRAMES_PER_STEP - 1) snap(g_s); frame_ran = true; return 0; }
      g_tick = 0; g_evn = 0; g_ev[0] = 0;
      add_ev("round_start", "game", "", 0, "SmashArena");
      snap(g_s); reply();
      g_state = ST_RUN; g_left = 0;
      /* fall through */
    case ST_RUN:
      if (g_left == 0) {
        if (g_tick > 0 || g_fi) reply();
        if (!next_command()) _exit(0);      // sets the plan, or leaves through reset and close
        g_tick++; g_left = FRAMES_PER_STEP; g_fi = 0;
      }
      if (g_click) { g_click = false; set_msg(m, WM_LBUTTONDOWN, 0); return 1; }
      if (g_space) { g_space = false; set_msg(m, WM_KEYDOWN, VK_SPACE); return 1; }
      g_cursor.x = (SCREEN_WIDTH >> 1) - g_dx[g_fi];
      g_cursor.y = (SCREEN_HEIGHT >> 1) - g_dy[g_fi];
      g_fi++; g_left--;
      frame_ran = true;
      return 0;
  }
  return 0;
}
LRESULT DispatchMessage(const MSG *m) { return WinProc(g_hWnd, m->message, m->wParam, m->lParam); }

// ------------------------------------------------------------------ commands and fork server
static bool next_command() {
  char line[256]; int a[5] = {0, 0, 0, 0, 0};
  if (g_replay) {
    if (!fgets(line, sizeof line, g_replay)) {
      if (g_shot) ufa_gl_dump(g_shot, SCREEN_WIDTH, SCREEN_HEIGHT);
      if (g_trace) fclose(g_trace);
      _exit(0);
    }
    double ly = 0, lp = 0;
    int nf = sscanf(line, "%d %d %d %d %d %lf %lf", &a[0], &a[1], &a[2], &a[3], &a[4], &ly, &lp);
    if (g_tick + 2 >= g_replay_steps) ufa_gl_viewport(SCREEN_WIDTH, SCREEN_HEIGHT);
    plan_step(a[0], a[1], a[2], a[3], a[4], nf == 7, ly, lp);
    return true;
  }
  if (!read_line(line, sizeof line)) return false;
  if (strstr(line, "\"reset\"")) _exit(42);
  if (strstr(line, "\"close\"")) _exit(0);
  const char *p = strstr(line, "\"a\":");
  if (!p) { send_all("{\"error\":\"bad command\"}\n", 23); return false; }
  p = strchr(p, '[');
  sscanf(p, "[%d, %d, %d, %d, %d]", &a[0], &a[1], &a[2], &a[3], &a[4]);
  double ly = 0, lp = 0;
  const char *q = strstr(line, "\"l\":");
  bool look = q && sscanf(strchr(q, '['), "[%lf, %lf]", &ly, &lp) == 2;
  plan_step(a[0], a[1], a[2], a[3], a[4], look, ly, lp);
  return true;
}

static void fork_server() {
  if (getenv("UFA_PITCH_CLAMP")) g_pitch_clamp = atof(getenv("UFA_PITCH_CLAMP"));
  const char *rf = getenv("UFA_REPLAY");
  if (rf) {               // render binary: replay an action file, one process, no socket
    g_replay = fopen(rf, "r");
    if (!g_replay) { fprintf(stderr, "no replay file\n"); _exit(4); }
    char c; g_replay_steps = 0;
    while (fread(&c, 1, 1, g_replay) == 1) if (c == '\n') g_replay_steps++;
    rewind(g_replay);
    g_shot = getenv("UFA_SHOT");
    if (getenv("UFA_TRACE")) g_trace = fopen(getenv("UFA_TRACE"), "w");
    ufa_gl_viewport(1, 1);
    return;
  }
  if (getenv("UFA_TRACE")) g_trace = fopen(getenv("UFA_TRACE"), "w");
  int port = atoi(getenv("UFA_PORT") ? getenv("UFA_PORT") : "40740");
  int ls = socket(AF_INET, SOCK_STREAM, 0), one = 1;
  setsockopt(ls, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
  struct sockaddr_in a; memset(&a, 0, sizeof a);
  a.sin_family = AF_INET; a.sin_port = htons(port); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  if (bind(ls, (struct sockaddr *)&a, sizeof a) || listen(ls, 1)) { perror("bind"); _exit(5); }
  fprintf(stderr, "ufa hook listening on %d\n", port);
  g_sock = accept(ls, 0, 0);
  setsockopt(g_sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
  char line[256];
  for (;;) {                     // wait for the first reset
    if (!read_line(line, sizeof line)) _exit(0);
    if (strstr(line, "\"reset\"")) break;
    if (strstr(line, "\"close\"")) _exit(0);
    send_all("{\"error\":\"reset first\"}\n", 24);
  }
  for (;;) {
    fflush(0);
    pid_t c = fork();
    if (c == 0) return;
    int st = 0; waitpid(c, &st, 0);
    if (WIFEXITED(st) && WEXITSTATUS(st) == 42) continue;
    _exit(0);
  }
}

int main() { WinMain(0, 0, (PSTR)"", 0); return 0; }
