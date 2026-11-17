// UFA T1 hook for Black Shades (study-authored, GPL-3.0-or-later like the game).
//
// Active ONLY when the environment variable UFA_BS_PORT is set. When it is not
// set every entry point below is a no-op and the game runs exactly as shipped.
//
// When active, the game listens on 127.0.0.1:$UFA_BS_PORT and speaks newline
// delimited JSON with the Python adapter:
//   {"cmd":"reset","seed":N,"mission":M} -> new seeded episode (M default 0), state
//   {"cmd":"step","a":[m,t,p,f,j,c,r,u,n],"ticks":8}
//                                       -> apply one canonical action, run
//                                          `ticks` fixed 1/60 s game ticks, state
//   {"cmd":"state"}                     -> current state, no ticks
//   {"cmd":"close"}                     -> the window closes, the game exits
//
// Each tick runs the game's own Game::Tick() and Game::DrawGLScene() (the draw
// pass advances animations, so it is part of the simulation), with the frame
// multiplier fixed at 1/60 s instead of the measured wall frame time.

#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "Game.h"
#include "Constants.h"
#include "misc.h"

extern float multiplier;
extern bool visions;
extern int slomo;
extern int thirdperson;
extern Camera camera;
extern struct Key keymap;
extern Sprites sprites;
extern float sinefluct, sinefluctprog, snowdelay, camerashake;

extern "C" void ufaReseed(unsigned long long seed);   // exported by main.zig

namespace {

int g_state = -1;            // -1 unknown, 0 inactive, 1 active
int g_conn = -1;
std::string g_buf;

// held movement keys, consulted by keyPress() through ufaKeyOverride
bool k_fwd, k_back, k_left, k_right, k_crouch, k_accel;

long long g_tick;            // ticks since reset
int g_shots;                 // player shots this step (ufaNoteShot)
struct Hit { int shooter, victim; };
std::vector<Hit> g_hits;     // bullet impacts this step (ufaNoteHit)
std::string g_events;        // JSON fragments, comma separated
bool g_done;
std::string g_done_reason;
int g_prev_fire;
float g_prev_health[max_people];
int g_prev_type[max_people];
int g_last_attacker[max_people]; // last person to land a hit on this slot, -1 none
// the person array as initGame first left it: animation, path and skeleton state
// outlives initGame, so every reset starts from this copy
static char g_people0[sizeof(Person) * max_people];
bool g_have_people0;
// contract 1.4: the switch UFA_BS_C14, read once; every addition below runs only when it is set
int g_c14 = -1;              // -1 unknown, 0 off, 1 on
int g_prev_zoom;             // zoom action of the previous step (switch only)
bool g_zoom_down;            // a right press was delivered and not yet released (switch only)

bool active()
{
	if (g_state < 0)
		g_state = std::getenv("UFA_BS_PORT") ? 1 : 0;
	return g_state == 1;
}

bool c14()
{
	if (g_c14 < 0) {
		const char* v = std::getenv("UFA_BS_C14");
		g_c14 = (v && std::strcmp(v, "1") == 0) ? 1 : 0;
	}
	return g_c14 == 1;
}

void die(const char* msg)
{
	std::fprintf(stderr, "ufa_hook: %s\n", msg);
	std::exit(3);
}

void open_listener()
{
	int port = std::atoi(std::getenv("UFA_BS_PORT"));
	int srv = socket(AF_INET, SOCK_STREAM, 0);
	if (srv < 0)
		die("socket");
	int one = 1;
	setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
	sockaddr_in a {};
	a.sin_family = AF_INET;
	a.sin_port = htons(port);
	const char* bind_host = std::getenv("UFA_BS_BIND");
	a.sin_addr.s_addr = inet_addr(bind_host ? bind_host : "127.0.0.1");
	if (bind(srv, (sockaddr*) &a, sizeof a) < 0)
		die("bind");
	if (listen(srv, 1) < 0)
		die("listen");
	std::fprintf(stderr, "ufa_hook: listening on %d\n", port);
	g_conn = accept(srv, nullptr, nullptr);
	close(srv);
	if (g_conn < 0)
		die("accept");
	setsockopt(g_conn, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
}

bool read_line(std::string& line)
{
	for (;;) {
		auto nl = g_buf.find('\n');
		if (nl != std::string::npos) {
			line = g_buf.substr(0, nl);
			g_buf.erase(0, nl + 1);
			return true;
		}
		char tmp[4096];
		auto n = recv(g_conn, tmp, sizeof tmp, 0);
		if (n <= 0)
			return false;
		g_buf.append(tmp, n);
	}
}

void send_line(const std::string& s)
{
	std::string out = s + "\n";
	size_t off = 0;
	while (off < out.size()) {
		auto n = send(g_conn, out.data() + off, out.size() - off, MSG_NOSIGNAL);
		if (n <= 0)
			die("send");
		off += n;
	}
}

// minimal field readers for the fixed request shapes above
std::string str_field(const std::string& s, const char* key)
{
	std::string k = std::string("\"") + key + "\":\"";
	auto p = s.find(k);
	if (p == std::string::npos)
		return "";
	p += k.size();
	auto e = s.find('"', p);
	return s.substr(p, e - p);
}

bool num_field(const std::string& s, const char* key, double* out)
{
	std::string k = std::string("\"") + key + "\":";
	auto p = s.find(k);
	if (p == std::string::npos)
		return false;
	*out = std::strtod(s.c_str() + p + k.size(), nullptr);
	return true;
}

int int_array(const std::string& s, const char* key, int* out, int max)
{
	std::string k = std::string("\"") + key + "\":[";
	auto p = s.find(k);
	if (p == std::string::npos)
		return 0;
	const char* c = s.c_str() + p + k.size();
	int n = 0;
	while (n < max && *c && *c != ']') {
		char* end;
		long v = std::strtol(c, &end, 10);
		if (end == c)
			break;
		out[n++] = (int) v;
		c = end;
		while (*c == ',' || *c == ' ')
			++c;
	}
	return n;
}

void add_event(const char* type, int source, int target, double amount,
	const char* detail)
{
	char b[256];
	std::snprintf(b, sizeof b,
		"{\"type\":\"%s\",\"tick\":%lld,\"source\":%d,\"target\":%d,"
		"\"amount\":%.4f,\"detail\":\"%s\"}",
		type, g_tick, source, target, amount, detail);
	if (!g_events.empty())
		g_events += ",";
	g_events += b;
}

// eye-to-target occlusion with the same building models and transform the
// game uses to stop bullets (GameTick.cpp, "Terrain damage")
bool line_clear(Game* g, XYZ start, XYZ end)
{
	float minx = std::min(start.x, end.x), maxx = std::max(start.x, end.x);
	float minz = std::min(start.z, end.z), maxz = std::max(start.z, end.z);
	int bx0 = std::max(0, (int) ((minx + block_spacing / 2) / block_spacing) - 1);
	int bx1 = std::min(num_blocks - 1, (int) ((maxx + block_spacing / 2) / block_spacing) + 1);
	int bz0 = std::max(0, (int) ((minz + block_spacing / 2) / block_spacing) - 1);
	int bz1 = std::min(num_blocks - 1, (int) ((maxz + block_spacing / 2) / block_spacing) + 1);
	XYZ hit;
	for (int i = bx0; i <= bx1; ++i)
		for (int j = bz0; j <= bz1; ++j) {
			XYZ move {(float) i * block_spacing, 0.0f, (float) j * block_spacing};
			if (segCrossModelTrans(start, end, g->blocks + g->citytype[i][j],
					move, g->cityrotation[i][j] * 90.0f, &hit) > -1)
				return false;
		}
	return true;
}

const char* type_name(int t)
{
	switch (t) {
	case playertype: return "player";
	case civiliantype: return "civilian";
	case eviltype: return "assassin";
	case viptype: return "vip";
	case zombietype: return "zombie";
	}
	return "unknown";
}

std::string state_json(Game* g)
{
	auto& p = g->person[0];
	XYZ facing {0, 0, -1};
	facing = rotate(facing, -camera.rotation2, 0, 0);
	facing = rotate(facing, 0, -camera.rotation, 0);
	XYZ eye = camera.position;
	std::string s;
	char b[1024];
	std::snprintf(b, sizeof b,
		"{\"tick\":%lld,\"menu\":%d,\"mission\":%d,\"score\":%d,"
		"\"timeremaining\":%.4f,\"numpeople\":%d,\"thirdperson\":%d,"
		"\"self\":{\"pos\":[%.4f,%.4f,%.4f],\"eye\":[%.4f,%.4f,%.4f],"
		"\"facing\":[%.6f,%.6f,%.6f],\"rot\":%.4f,\"rot2\":%.4f,"
		"\"vel\":[%.4f,%.4f,%.4f],\"health\":%.4f,\"maxhealth\":%.4f,"
		"\"gun\":%d,\"ammo\":%d,\"reloads\":%d,\"free\":%d,"
		"\"anim\":%d,\"aiming\":%d,\"aimamount\":%.3f,\"zoom\":%d,"
		"\"reloading\":%.3f,\"firing\":%d},\"actors\":[",
		g_tick, (int) g->menu, g->mission, g->score, g->timeremaining,
		g->numpeople, thirdperson,
		p.playercoords.x, p.playercoords.y, p.playercoords.z,
		eye.x, eye.y, eye.z, facing.x, facing.y, facing.z,
		camera.rotation, camera.rotation2,
		p.velocity.x, p.velocity.y, p.velocity.z, p.health, p.maxhealth,
		p.whichgun, p.ammo, p.reloads[p.whichgun], (int) p.skeleton.free,
		p.currentanimation, (int) p.aiming, p.aimamount, (int) g->zoom,
		p.reloading, (int) p.firing);
	s += b;
	for (int i = 1; i < g->numpeople; ++i) {
		auto& q = g->person[i];
		float d2 = sqrlen(q.playercoords - p.playercoords);
		int los = -1; // -1: beyond the game's view distance, not tested
		if (d2 <= g->viewdistance * g->viewdistance) {
			XYZ tgt = q.playercoords;
			tgt.y += 5.0f;
			los = line_clear(g, eye, tgt) ? 1 : 0;
		}
		std::snprintf(b, sizeof b,
			"%s{\"id\":%d,\"type\":\"%s\",\"pos\":[%.4f,%.4f,%.4f],"
			"\"health\":%.4f,\"free\":%d,\"existing\":%d,\"gun\":%d,"
			"\"killtarget\":%d,\"aiming\":%d,\"los\":%d,\"torso\":%.4f}",
			i > 1 ? "," : "", i, type_name(q.type),
			q.playercoords.x, q.playercoords.y, q.playercoords.z,
			q.health, (int) q.skeleton.free, (int) q.existing,
			q.whichgun, q.killtarget, (int) q.aiming, los,
			q.skeleton.free ? q.skeleton.joints[abdomen].position.y - q.playercoords.y
			                : q.skeleton.joints[abdomen].position.y);
		s += b;
	}
	s += "],\"events\":[" + g_events + "],";
	if (c14()) {
		// contract 1.4: the player's own Person::onground, a plain field read, in its own
		// buffer so the self buffer above does not grow
		char c[64];
		std::snprintf(c, sizeof c, "\"c14\":{\"v\":1,\"onground\":%d},", (int) p.onground);
		s += c;
	}
	std::snprintf(b, sizeof b, "\"done\":%s,\"reason\":\"%s\",\"viewdistance\":%.1f}",
		g_done ? "true" : "false", g_done_reason.c_str(), g->viewdistance);
	s += b;
	return s;
}

bool friendly(int type)
{
	return type == civiliantype || type == viptype;
}

void snapshot_health(Game* g)
{
	for (int i = 0; i < max_people; ++i) {
		g_prev_health[i] = g->person[i].health;
		g_prev_type[i] = g->person[i].type;
	}
}

void do_reset(Game* g, unsigned long long seed, int mission)
{
	if (!g_have_people0) {
		std::memcpy(g_people0, (void*) g->person, sizeof g_people0);
		g_have_people0 = true;
	}
	std::memcpy((void*) g->person, g_people0, sizeof g_people0);
	ufaReseed(seed);
	sinefluct = sinefluctprog = snowdelay = camerashake = 0;
	visions = false;
	slomo = 0;
	thirdperson = 0;
	g->paused = false;
	g->zoom = false;
	g->mission = std::max(0, std::min(mission, g->nummissions - 1));
	g->gameinprogress = false;
	g->score = 0;
	camera.rotation = camera.rotation2 = 0;
	camera.oldrotation = camera.oldrotation2 = 0;
	camera.visrotation = camera.visrotation2 = 0;
	auto& p = g->person[0];
	p.aiming = 0;
	p.aimamount = 0;
	p.firing = false;
	p.grenphase = false;
	p.reloading = 0;
	p.recoil = 0;
	p.playerrotation = p.playerlowrotation = 180;
	p.currentanimation = p.targetanimation = idleanim;
	p.currentframe = p.targetframe = 0;
	p.target = 0;
	p.ammo = 0;
	p.health = 100;
	p.maxhealth = 100;
	p.velocity = {};
	p.skeleton.free = 0;
	k_fwd = k_back = k_left = k_right = k_crouch = k_accel = false;
	initGame(g);
	g->gameinprogress = true;
	setMenu(g, false);
	// The game drops the bodyguard in from y = 30, and the camera, so the eye,
	// follows the body only in Tick(). Settle until the body has landed. The
	// level timer and the NPCs run during this, exactly as in the shipped drop.
	for (int t = 0; t < 300; ++t) {
		multiplier = 1.0f / 60.0f;
		g->Tick();
		multiplier = 1.0f / 60.0f;
		g->DrawGLScene();
		if (t > 0 && p.onground)
			break;
	}
	g_tick = 0;
	g_events.clear();
	g_hits.clear();
	g_shots = 0;
	g_done = false;
	g_done_reason.clear();
	g_prev_fire = 0;
	if (c14()) {
		g_prev_zoom = 0;
		g_zoom_down = false;
	}
	for (auto& a : g_last_attacker)
		a = -1;
	add_event("round_start", -1, -1, 0, "mission start");
	snapshot_health(g);
}

void apply_view_delta(Game* g, float drot, float drot2)
{
	auto& player = g->person[0];
	camera.rotation += drot;
	camera.oldrotation = camera.rotation;
	player.playerrotation = 180 - camera.rotation;
	camera.rotation2 = std::min(std::max(camera.rotation2 + drot2, -89.0f), 89.0f);
	camera.oldrotation2 = camera.rotation2;
	if (g->zoom || visions || player.aimamount <= 0
	    || player.whichgun == nogun || player.whichgun == grenade
	    || player.whichgun == knife) {
		camera.visrotation = camera.rotation;
		camera.visrotation2 = camera.rotation2;
	} else {
		camera.visrotation = std::min(camera.rotation + 7,
			std::max(camera.rotation - 7, camera.visrotation));
		camera.visrotation2 = std::min(camera.rotation2 + 15,
			std::max(camera.rotation2 - 15, camera.visrotation2));
	}
}

void derive_events(Game* g)
{
	char detail[96];
	for (int s = 0; s < g_shots; ++s)
		add_event("weapon_fired", 0, -1, 1, "player shot (game fire routine)");
	for (auto& h : g_hits) {
		auto& v = g->person[h.victim];
		if (h.shooter == 0) {
			// a body already dead is still a landed bullet, but not a live hit
			std::snprintf(detail, sizeof detail, "%s%s%s",
				friendly(v.type) ? "friendly_fire," : "",
				g_prev_health[h.victim] <= 0 ? "corpse," : "",
				type_name(v.type));
			add_event("hit", 0, h.victim, 0, detail);
		} else if (h.victim == 0) {
			// GameTick.cpp sets person[0].health = 100 on a bullet hit, so no
			// health difference will ever show this
			add_event("damage_taken", h.shooter, 0, 0, "bullet_absorbed");
		}
		if (h.victim != 0)
			g_last_attacker[h.victim] = h.shooter;
	}
	for (int i = 0; i < g->numpeople; ++i) {
		auto& q = g->person[i];
		if (q.type != g_prev_type[i]) {
			g_last_attacker[i] = -1;
			continue; // slot recycled for a new npc
		}
		float before = g_prev_health[i], after = q.health;
		if (before <= 0 && after > 0)
			g_last_attacker[i] = -1; // same type respawned in this slot
		if (after >= before || before <= 0)
			continue;
		int src = -1;
		for (auto& h : g_hits)
			if (h.victim == i)
				src = h.shooter;
		bool direct = src >= 0;
		float amount = before - std::max(after, 0.0f);
		if (i == 0) {
			// nothing but a bullet names a person. Bots never target person 0, so
			// the rest is the player's own grenade or a fall
			const char* why = direct ? "" : "hazard_or_own_grenade";
			add_event("damage_taken", src, 0, amount, why);
			if (after <= 0)
				add_event("death", src, 0, 0, why);
			continue;
		}
		if (!direct)
			src = g_last_attacker[i]; // health below 100 bleeds away, GameTick.cpp bleed()
		std::snprintf(detail, sizeof detail, "%s%s%s",
			friendly(q.type) ? "friendly_fire," : "",
			direct ? "" : "bleed,", type_name(q.type));
		if (src == 0)
			add_event("damage_dealt", 0, i, amount, detail);
		if (after <= 0) {
			if (src == 0)
				add_event("kill", 0, i, 0, detail);
			if (i == 1)
				add_event("objective", src, 1, 0, "vip killed (mission failed)");
		}
	}
}

} // namespace

extern "C" int ufaKeyOverride(int key)
{
	if (!active())
		return -1;
	if (key == keymap.forwards) return k_fwd;
	if (key == keymap.backwards) return k_back;
	if (key == keymap.left) return k_left;
	if (key == keymap.right) return k_right;
	if (key == keymap.crouch) return k_crouch;
	if (key == keymap.accelerate) return k_accel;
	return 0;
}

extern "C" bool ufaActive()
{
	return active();
}

extern "C" void ufaNoteShot(int shooter)
{
	if (active() && shooter == 0)
		++g_shots;
}

extern "C" void ufaNoteHit(int shooter, int victim)
{
	if (active())
		g_hits.push_back({shooter, victim});
}

// Called instead of the shipped frame loop when the hook is active.
// Returns false when the game should exit.
extern "C" bool ufaEventLoop(Game* g)
{
	if (g_conn < 0)
		open_listener();
	std::string line;
	if (!read_line(line))
		return false;
	auto cmd = str_field(line, "cmd");
	if (cmd == "close") {
		send_line("{\"ok\":true}");
		_exit(0); // no score file, no teardown of the audio device
	}
	if (cmd == "reset") {
		double seed = 0, mission = 0;
		num_field(line, "seed", &seed);
		num_field(line, "mission", &mission);
		do_reset(g, (unsigned long long) seed, (int) mission);
		send_line(state_json(g));
		return true;
	}
	if (cmd == "state") {
		send_line(state_json(g));
		return true;
	}
	if (cmd != "step") {
		send_line("{\"error\":\"unknown cmd\"}");
		return true;
	}

	int a[9] = {0, 0, 0, 0, 0, 0, 0, 0, 0};
	int_array(line, "a", a, 9);
	double ticks_d = 8, turn_slow = 9.2, turn_fast = 27.5, pitch_step = 9.2;
	num_field(line, "ticks", &ticks_d);
	num_field(line, "turn_slow", &turn_slow);
	num_field(line, "turn_fast", &turn_fast);
	num_field(line, "pitch_step", &pitch_step);
	int ticks = std::max(1, (int) ticks_d);

	g_events.clear();
	g_hits.clear();
	g_shots = 0;
	snapshot_health(g);
	auto& p = g->person[0];

	if (g_done) { // episode already over: report, do not advance
		send_line(state_json(g));
		return true;
	}

	// move (held): 1 fwd, 2 back, 3 strafe left, 4 strafe right
	k_fwd = a[0] == 1;
	k_back = a[0] == 2;
	k_left = a[0] == 3;
	k_right = a[0] == 4;
	k_crouch = a[5] != 0;
	// the game walks unless accelerate is held and never raises a gun while
	// jogging, so a moving body jogs unless it fires or crouches
	k_accel = a[0] != 0 && a[3] == 0 && a[5] == 0;
	// turn: camera.rotation grows with a rightward mouse movement
	double dyaw = 0; // + = right
	switch (a[1]) {
	case 1: dyaw = -turn_slow; break;
	case 2: dyaw = turn_slow; break;
	case 3: dyaw = -turn_fast; break;
	case 4: dyaw = turn_fast; break;
	}
	double dpitch = 0; // camera.rotation2 grows looking down
	if (a[2] == 1) dpitch = -pitch_step;
	if (a[2] == 2) dpitch = pitch_step;
	// contract 1.1 look: a canonical (dyaw left +, dpitch up +) delta for the
	// whole step, spread evenly over its ticks below like every other turn
	double look_yaw = 0, look_pitch = 0;
	bool has_look = num_field(line, "look_yaw", &look_yaw);
	has_look = num_field(line, "look_pitch", &look_pitch) || has_look;
	if (has_look) {
		dyaw = -look_yaw;     // camera.rotation grows to the right
		dpitch = -look_pitch; // camera.rotation2 grows looking down
	}

	// reload (press): same rule as the reload key in handleKey
	if (a[6])
		handleKey(g, keymap.reload, GLFW_PRESS, 0);
	// jump (press): the game has no jump; its nearest press is the dive,
	// which handleKey allows only out of a jog
	if (a[4])
		handleKey(g, keymap.dive, GLFW_PRESS, 0);
	// use (press): crouched, take a gun from a body (handleKey); otherwise the
	// disarm of the right button. The bullet-time half of the psychic aim key
	// costs score and is left unreachable.
	if (a[7]) {
		if (p.currentanimation == crouchanim)
			for (int i = 1; i < g->numpeople; ++i) {
				if (g->person[i].skeleton.free
				    && sqrlen(p.playercoords - g->person[i].averageloc) <= 200
				    && (!p.aiming || p.whichgun == nogun || p.whichgun == knife
				        || p.whichgun == grenade)) {
					handleKey(g, keymap.psychic_aim, GLFW_PRESS, 0);
					add_event("pickup", 0, i, 0, "gun taken from a body");
					break;
				}
			}
		else {
			int before = p.whichgun;
			click(g, GLFW_MOUSE_BUTTON_RIGHT, GLFW_PRESS, 0);
			click(g, GLFW_MOUSE_BUTTON_RIGHT, GLFW_RELEASE, 0);
			if (p.whichgun != before)
				add_event("pickup", 0, p.killtarget, 0, "disarmed");
		}
	}
	// fire (held): raise the weapon if needed, then hold the left button
	bool fire = a[3] != 0;
	if (fire && !p.aiming && p.whichgun != nogun && p.whichgun != knife
	    && p.whichgun != grenade && p.reloading <= 0)
		p.aiming = 1;
	if (fire != (bool) g_prev_fire)
		click(g, GLFW_MOUSE_BUTTON_LEFT, fire ? GLFW_PRESS : GLFW_RELEASE, 0);
	g_prev_fire = fire;
	if (c14()) {
		// contract 1.4 zoom (held): the sniper scope's own right button through the game's
		// click(), pressed on the 0 to 1 edge only while the game itself would zoom
		// (GameTick.cpp 260-264: aiming, sniper rifle, not jogging), so it never reaches
		// the disarm branch (GameTick.cpp 216-257); released on 1 to 0 only after a
		// delivered press. While held the body does not jog, as for fire.
		double zoom_d = 0;
		num_field(line, "zoom", &zoom_d);
		int zoom = zoom_d != 0;
		if (zoom && !g_prev_zoom && p.aiming && p.whichgun == sniperrifle
		    && p.targetanimation != joganim) {
			click(g, GLFW_MOUSE_BUTTON_RIGHT, GLFW_PRESS, 0);
			g_zoom_down = true;
		} else if (!zoom && g_prev_zoom && g_zoom_down) {
			click(g, GLFW_MOUSE_BUTTON_RIGHT, GLFW_RELEASE, 0);
			g_zoom_down = false;
		}
		if (zoom)
			k_accel = false;
		g_prev_zoom = zoom;
	}

	for (int t = 0; t < ticks; ++t) {
		// the timer is about to run out: stop before Tick() loads the next level
		if (g->timeremaining <= 1.0f / 60.0f) {
			g_done = true;
			g_done_reason = "level_complete";
			break;
		}
		apply_view_delta(g, (float) (dyaw / ticks), (float) (dpitch / ticks));
		// Pass 3: no re-press while held. The left button is pressed only on the
		// action's 0 to 1 edge and released on 1 to 0 (above), as shipped input does.
		// A press made before the gun is up (aimamount < 1) is cleared by Tick()
		// (GameTick.cpp 1559-1563) exactly as in the shipped game, and a semi gun
		// fires once per press (GameTick.cpp 1593-1594).
		multiplier = 1.0f / 60.0f;
		g->Tick();
		multiplier = 1.0f / 60.0f;
		g->DrawGLScene();
		++g_tick;
		if (g->person[0].health <= 0 && !g_done) {
			g_done = true;
			g_done_reason = "death";
		}
		if (g->person[1].health <= 0 && !g_done) {
			g_done = true;
			g_done_reason = "vip_killed";
		}
		if (g->killedinnocent && !g_done) {
			g_done = true;
			g_done_reason = "civilian_killed";
		}
		if (g_done)
			break;
	}
	derive_events(g);
	if (g_done && g_done_reason == "level_complete") {
		add_event("objective", 0, 1, 0, "vip protected until time ran out");
		add_event("level_change", -1, -1, 0, "level timer ran out");
		add_event("round_end", -1, -1, 0, "level complete");
	} else if (g_done) {
		add_event("round_end", -1, -1, 0, g_done_reason.c_str());
	}
	send_line(state_json(g));
	return true;
}
