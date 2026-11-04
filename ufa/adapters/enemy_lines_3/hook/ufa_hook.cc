// UFA T1 hook for Enemy Lines 3 (uid N0000). See ufa_hook.h.
//
// When UFA_HOOK_PORT is set, main() skips the menu loop and calls ufa_hook_main(),
// which listens on 127.0.0.1:UFA_HOOK_PORT, accepts ONE client, and runs the game in
// lockstep: the client sends one text command per line and gets one JSON line back.
//
//   reset <seed> <difficulty>                 srand(seed); new Game(NULL, difficulty)
//   step <move> <turn> <pitch> <fire> <jump> <render> [<look_dyaw> <look_dpitch>]
//                                             optional continuous look (contract 1.1) in
//                                             NATIVE degrees for the whole step, applied
//                                             as a rate: 1/8 on each of the 8 sub ticks
//                                             one control step = 133/134 ms of game
//                                             time in 8 fixed sub ticks (no wall clock)
//   draw                                      render the current view and swap buffers
//   close                                     exit
//
// The reply carries the game's own state in its NATIVE frame (x, z horizontal, y up,
// rot.y yaw in degrees, rot.x pitch with positive = looking down); the Python adapter
// converts it to the canonical frame. Events come from ufa_event() calls placed at the
// game's own code sites (game.cc), plus a derived death on life reaching zero.
#include "ufa_hook.h"

#include <cstdio>
#include <iostream>
#include <cstdlib>
#include <cstring>
#include <cmath>
#include <map>
#include <list>
#include <string>
#include <sstream>
#include <vector>
#include <iomanip>

#include <sys/types.h>
#include <sys/socket.h>
#include <sys/select.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <unistd.h>

#include "SDL_opengl.h"
#include "game.h"
#include "entity.h"
#include "container.h"
#include "map.h"
#include "random.h"
#include "shot.h"
#include "config.h"

namespace el3 {

static bool g_on = false;

struct UfaEv {
	std::string type;
	int amount;
	std::string detail;
	int target;
	unsigned int t;
};

static std::vector<UfaEv> g_events;
static std::map<Entity *, int> g_ids;
static int g_next_id = 1;
static unsigned int g_ms = 0;      // game ms since reset, summed from the game's own Game::ticks_
static unsigned int g_steps = 0;   // control steps since reset
static int g_fire_held = 0;        // pass 3: last step's fire bit, so a press is an edge
static Game *g_cur = NULL;         // the live game, for classifying a death

// Which of the three shipped routes into Game::end_game() fired. Defined below UfaAccess.
static std::string death_cause();

static int ent_id(Entity *e) {
	if (e == NULL) return -1;
	std::map<Entity *, int>::iterator it = g_ids.find(e);
	if (it != g_ids.end()) return it->second;
	int id = g_next_id++;
	g_ids[e] = id;
	return id;
}

bool ufa_hook_enabled() {
	const char *p = getenv("UFA_HOOK_PORT");
	return p != NULL && *p != 0;
}

void ufa_event(const char *type, int amount, const char *detail, Entity *target) {
	if (!g_on) return;
	UfaEv ev;
	ev.type = type;
	ev.amount = amount;
	ev.detail = detail;
	if (strcmp(type, "death") == 0) ev.detail = death_cause();
	ev.target = ent_id(target);
	ev.t = g_ms;
	if (target != NULL) {
		std::ostringstream d;
		d << detail << ":" << static_cast<int>(target->get_type());
		ev.detail = d.str();
	}
	g_events.push_back(ev);
	if (target != NULL && strcmp(type, "hit") == 0 &&
	    (target->get_type() == ET_MONSTER || target->get_type() == ET_MONSTER2)) {
		UfaEv dd = ev; dd.type = "damage_dealt"; g_events.push_back(dd);
		UfaEv k = ev; k.type = "kill"; g_events.push_back(k);
	}
}

// Friend of Game, Container and Energy (declared in the patched headers).
struct UfaAccess {
	static std::list<Entity *> &ents(Game *g) { return g->container_.entities; }
	static Map *map(Game *g) { return g->map_; }
	static unsigned int life(Game *g) { return g->life_energy_.current; }
	static unsigned int life_max(Game *g) { return g->life_energy_.max; }
	static unsigned int laser(Game *g) { return g->laser_energy_.current; }
	static unsigned int laser_max(Game *g) { return g->laser_energy_.max; }
	static unsigned int jet(Game *g) { return g->jump_energy_.current; }
	static unsigned int jet_max(Game *g) { return g->jump_energy_.max; }
	static int ltype(Game *g) { return static_cast<int>(g->type); }
	static unsigned int ticks(Game *g) { return g->ticks_; }
	static int sc(Game *g) { return static_cast<int>(g->supercharge.get()); }
};

// end_game() has three reachable callers. A_DAMAGE calls it with life already empty;
// the other two call it with life remaining: shooting a key (the agent's own act) and a
// robot destroying the defend tile. Neither is a kill of the agent by the agent's aim.
static std::string death_cause() {
	if (g_cur != NULL && UfaAccess::life(g_cur) == 0) return "robot_contact";
	if (!g_events.empty() && g_events.back().type == "hit") {
		std::ostringstream key;
		key << "laser:" << static_cast<int>(ET_KEY1);
		if (g_events.back().detail == key.str()) return "self_key_shot";
	}
	return "defend_tile_destroyed";
}

static void prune_ids(Game *g) {
	std::map<Entity *, int> keep;
	std::list<Entity *> &l = UfaAccess::ents(g);
	for (std::list<Entity *>::iterator it = l.begin(); it != l.end(); ++it) {
		std::map<Entity *, int>::iterator f = g_ids.find(*it);
		if (f != g_ids.end()) keep[*it] = f->second;
	}
	g_ids.swap(keep);
}

// Line of sight from the player's eye to a point, marched through the game's own
// tile map with the game's own per tile passability test (Map::isvalid(type, y)).
static bool los(Game *g, C3f a, C3f b) {
	Map *m = UfaAccess::map(g);
	float dx = b.x - a.x, dy = b.y - a.y, dz = b.z - a.z;
	float len = sqrtf(dx * dx + dy * dy + dz * dz);
	int n = static_cast<int>(len / 0.1f);
	for (int i = 1; i < n; i++) {
		float f = static_cast<float>(i) / static_cast<float>(n);
		float x = a.x + dx * f, y = a.y + dy * f, z = a.z + dz * f;
		C3 c(static_cast<int>(floorf(x)), 0, static_cast<int>(floorf(z)));
		if (!m->isvalid(m->get(c), y)) return false;
	}
	return true;
}

static void put_f(std::ostringstream &o, float v) {
	if (!(v == v)) { o << "null"; return; }
	o << std::fixed << std::setprecision(4) << v;
}

static std::string json_esc(const std::string &s) {
	std::string r;
	for (size_t i = 0; i < s.size(); i++) {
		char c = s[i];
		if (c == '"' || c == '\\') { r += '\\'; r += c; }
		else if (static_cast<unsigned char>(c) < 0x20) r += ' ';
		else r += c;
	}
	return r;
}

static std::string state_json(Game *g) {
	std::ostringstream o;
	Entity *p = g->get_player();
	o << "{\"t\":" << g_ms << ",\"steps\":" << g_steps
	  << ",\"level\":" << g->get_level() << ",\"ltype\":" << UfaAccess::ltype(g)
	  << ",\"state\":" << static_cast<int>(g->get_state())
	  << ",\"alive\":" << (g->isactive() ? "true" : "false")
	  << ",\"life\":" << UfaAccess::life(g) << ",\"life_max\":" << UfaAccess::life_max(g)
	  << ",\"laser\":" << UfaAccess::laser(g) << ",\"laser_max\":" << UfaAccess::laser_max(g)
	  << ",\"jet\":" << UfaAccess::jet(g) << ",\"jet_max\":" << UfaAccess::jet_max(g)
	  << ",\"score\":" << g->get_score() << ",\"sc\":" << UfaAccess::sc(g)
	  << ",\"gticks\":" << UfaAccess::ticks(g);
	o << ",\"p\":["; put_f(o, p->pos.x); o << ","; put_f(o, p->pos.y); o << ","; put_f(o, p->pos.z); o << "]";
	o << ",\"rot\":["; put_f(o, p->rot.x); o << ","; put_f(o, p->rot.y); o << ","; put_f(o, p->rot.z); o << "]";
	C3f eye = p->pos; eye.y += 0.5f;
	o << ",\"ents\":[";
	bool first = true;
	std::list<Entity *> &l = UfaAccess::ents(g);
	for (std::list<Entity *>::iterator it = l.begin(); it != l.end(); ++it) {
		Entity *e = *it;
		if (e == NULL || e == p || e->get_type() == ET_PLAYER) continue;
		if (!first) o << ",";
		first = false;
		C3f c = e->pos; c.y += 0.5f;
		o << "[" << ent_id(e) << "," << static_cast<int>(e->get_type()) << ",";
		put_f(o, e->pos.x); o << ","; put_f(o, e->pos.y); o << ","; put_f(o, e->pos.z);
		o << "," << (e->isactive() ? 1 : 0) << "," << (los(g, eye, c) ? 1 : 0) << ",";
		put_f(o, e->rot.y);
		o << "]";
	}
	o << "],\"ev\":[";
	for (size_t i = 0; i < g_events.size(); i++) {
		if (i) o << ",";
		o << "[\"" << json_esc(g_events[i].type) << "\"," << g_events[i].amount << ",\""
		  << json_esc(g_events[i].detail) << "\"," << g_events[i].target << "," << g_events[i].t << "]";
	}
	o << "]}";
	g_events.clear();
	return o.str();
}

static void pump() {
	SDL_Event ev;
	while (SDL_PollEvent(&ev)) { }
}

static void render(Game *g) {
	glLoadIdentity();
	glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
	g->draw();
	SDL_GL_SwapBuffers();
}

static unsigned int cum_ms(unsigned int k) {   // game ms after k control steps
	return static_cast<unsigned int>((static_cast<unsigned long long>(k) * 400ULL + 1ULL) / 3ULL);
}

static const float TURN_DEG[5] = {0.0f, 9.2f, -9.2f, 27.5f, -27.5f};

static Game *do_step(Game *g, int mv, int tn, int pt, int fire, int jump, int rend,
                     float look_dyaw, float look_dpitch) {
	unsigned int ms = cum_ms(g_steps + 1) - cum_ms(g_steps);
	g_steps++;
	g_cur = g;
	bool was_alive = g->isactive();
	size_t ev_before = g_events.size();
	// Pass 3: the shipped game fires once per SDL_MOUSEBUTTONDOWN (game.cc
	// handle_game_event). Fire only on the 0 to 1 edge; holding fire is one press.
	bool press = (fire != 0) && (g_fire_held == 0);
	g_fire_held = fire ? 1 : 0;
	if (press) {
		// The game's own picking reads the depth buffer of a fresh render at the
		// screen centre, using the frustum of the last draw: draw first.
		glLoadIdentity();
		glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
		g->draw();
		g->action(A_FIRE, Config::dx() / 2, Config::dy() / 2);
	}
	float dyaw = (tn >= 0 && tn <= 4) ? TURN_DEG[tn] / 8.0f : 0.0f;
	float dpitch = (pt == 1) ? -9.2f / 8.0f : ((pt == 2) ? 9.2f / 8.0f : 0.0f);
	if (look_dyaw != 0.0f || look_dpitch != 0.0f) {
		// Contract 1.1 look: a rate spread evenly over the 8 sub ticks, never one snap
		// (Stage 3 ruling R10). The look replaces turn and pitch for this step.
		dyaw = look_dyaw / 8.0f;
		dpitch = look_dpitch / 8.0f;
	}
	for (int s = 0; s < 8; s++) {
		unsigned int sub = ms / 8 + ((static_cast<unsigned int>(s) < ms % 8) ? 1 : 0);
		if (g->get_state() == GS_PLAYING && g->isactive()) {
			Entity *p = g->get_player();
			p->rot.y += dyaw;
			if (p->rot.y > 360.0f) p->rot.y -= 360.0f;
			if (p->rot.y < -360.0f) p->rot.y += 360.0f;
			p->rot.x += dpitch;
			if (p->rot.x > 70.0f) p->rot.x = 70.0f;
			if (p->rot.x < -70.0f) p->rot.x = -70.0f;
			switch (mv) {
				case 1: g->action(A_FORWARD); break;
				case 2: g->action(A_BACKWARD); break;
				case 3: g->action(A_LEFT); break;
				case 4: g->action(A_RIGHT); break;
				default: break;
			}
			if (jump) g->action(A_JUMP);
		}
		unsigned int clk0 = UfaAccess::ticks(g);
		g->tick(sub);
		g_ms += UfaAccess::ticks(g) - clk0;   // the engine's clock, not a multiplied counter
		prune_ids(g);
		if (g->get_state() == GS_FINISHED) {
			// Level goal reached: advance at once (the shipped game waits for a key).
			Game *ng = new Game(g);
			delete g;
			g = ng;
			g_cur = g;
			g_ids.clear();
			UfaEv ev; ev.amount = static_cast<int>(g->get_level()); ev.detail = "next_level";
			ev.target = -1; ev.t = g_ms;
			ev.type = "round_end"; g_events.push_back(ev);
			ev.type = "level_change"; g_events.push_back(ev);
			ev.type = "round_start"; g_events.push_back(ev);
		}
	}
	if (was_alive && !g->isactive()) {
		bool had = false, poison = false;
		for (size_t i = ev_before; i < g_events.size(); i++) {
			if (g_events[i].type == "death") had = true;
			if (g_events[i].detail == "poison_pickup") poison = true;
		}
		if (!had) {
			// Game::pick reduces life for poison without calling end_game().
			UfaEv ev; ev.type = "death"; ev.amount = 0; ev.detail = poison ? "poison_pickup" : "life_empty"; ev.target = -1; ev.t = g_ms;
			g_events.push_back(ev);
		}
	}
	pump();
	if (rend) render(g);
	return g;
}

static bool send_all(int fd, const std::string &s) {
	size_t off = 0;
	while (off < s.size()) {
		ssize_t n = send(fd, s.data() + off, s.size() - off, MSG_NOSIGNAL);
		if (n <= 0) return false;
		off += static_cast<size_t>(n);
	}
	return true;
}

int ufa_hook_main(SDL_Surface *screen) {
	// Hiscore::report posts every game over to score.phk.at unless -offline was given.
	if (!Config::offline()) {
		std::cerr << "[ufa] refusing to run without -offline" << std::endl;
		return EXIT_FAILURE;
	}
	int port = atoi(getenv("UFA_HOOK_PORT"));
	int srv = socket(AF_INET, SOCK_STREAM, 0);
	int one = 1;
	setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	sockaddr_in a;
	memset(&a, 0, sizeof(a));
	a.sin_family = AF_INET;
	a.sin_port = htons(static_cast<unsigned short>(port));
	const char *bind_ip = getenv("UFA_HOOK_BIND");
	a.sin_addr.s_addr = inet_addr(bind_ip && *bind_ip ? bind_ip : "127.0.0.1");
	if (bind(srv, reinterpret_cast<sockaddr *>(&a), sizeof(a)) != 0 || listen(srv, 1) != 0) {
		std::cerr << "[ufa] bind/listen failed on port " << port << std::endl;
		return EXIT_FAILURE;
	}
	std::cout << "[ufa] listening on " << port << std::endl << std::flush;
	fd_set rs; FD_ZERO(&rs); FD_SET(srv, &rs);
	timeval tv; tv.tv_sec = 120; tv.tv_usec = 0;
	if (select(srv + 1, &rs, NULL, NULL, &tv) <= 0) {
		std::cerr << "[ufa] no client in 120 s, exiting" << std::endl;
		return EXIT_FAILURE;
	}
	int fd = accept(srv, NULL, NULL);
	close(srv);
	if (fd < 0) return EXIT_FAILURE;
	setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
	g_on = true;

	Game *game = NULL;
	std::string buf;
	char rb[4096];
	while (true) {
		size_t nl;
		while ((nl = buf.find('\n')) == std::string::npos) {
			ssize_t n = recv(fd, rb, sizeof(rb), 0);
			if (n <= 0) { close(fd); return EXIT_SUCCESS; }
			buf.append(rb, static_cast<size_t>(n));
		}
		std::string line = buf.substr(0, nl);
		buf.erase(0, nl + 1);
		std::istringstream in(line);
		std::string cmd;
		in >> cmd;
		std::string reply;
		if (cmd == "reset") {
			unsigned int seed = 1; int diff = 1;
			in >> seed >> diff;
			if (diff != 1 && diff != 2 && diff != 4 && diff != 10) diff = 1;
			if (game) { delete game; game = NULL; }
			g_cur = NULL;
			Shot::clear();
			g_events.clear(); g_ids.clear(); g_next_id = 1; g_ms = 0; g_steps = 0; g_fire_held = 0;
			Random::sseed(seed);
			game = new Game(NULL, static_cast<E_Diffi>(diff));
			g_cur = game;
			UfaEv ev; ev.type = "round_start"; ev.amount = 1; ev.detail = "level_1"; ev.target = -1; ev.t = 0;
			g_events.push_back(ev);
			render(game);
			reply = state_json(game);
		} else if (cmd == "step") {
			int mv = 0, tn = 0, pt = 0, fi = 0, ju = 0, re = 1;
			float ly = 0.0f, lp = 0.0f;
			in >> mv >> tn >> pt >> fi >> ju >> re;
			if (!(in >> ly >> lp) || !(ly == ly) || !(lp == lp)) { ly = 0.0f; lp = 0.0f; }
			if (!game) reply = "{\"error\":\"step before reset\"}";
			else { game = do_step(game, mv, tn, pt, fi, ju, re, ly, lp); reply = state_json(game); }
		} else if (cmd == "draw") {
			if (game) render(game);
			reply = "{\"ok\":1}";
		} else if (cmd == "close") {
			send_all(fd, "{\"ok\":1}\n");
			close(fd);
			return EXIT_SUCCESS;
		} else {
			reply = "{\"error\":\"unknown command\"}";
		}
		if (!send_all(fd, reply + "\n")) { close(fd); return EXIT_SUCCESS; }
	}
	(void)screen;
}

} // namespace
