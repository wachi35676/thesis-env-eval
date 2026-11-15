extends Node
## THESIS-BRIDGE (Stage 3, OpenFire) -- lockstep control channel.
##
## WHAT THIS IS.  A harness, not a game mode.  It does exactly what
## `res://tests/smoke.gd` already does -- fill `Game.config` with values the
## upstream lobby also produces, host a local ENet server via `Net.host_game()`,
## and instance the upstream `res://scenes/world.tscn` -- and then adds a
## blocking TCP step channel so a Python policy advances the host-authoritative
## loop one control step at a time.  No rule, mode, weapon, map or bot behaviour
## is authored here.
##
## CADENCE.  physics = 60 Hz (project setting), action_repeat = 8 physics ticks
## => 7.5 Hz control, byte-identical to the Stage-1 Godot contract
## (notes/00-integration-contract.md).  Launch with `--fixed-fps 60` so the
## engine's frame delta is a constant 1/60 s and the wall-clock time spent
## blocked on the socket cannot leak into any delta.
##
## ACTION SPACE -- contract v3w, Discrete(58).  See stage3/ACTION-SPACE.md.
##   ids 0..49  the Stage-1 core, a = move*10 + turn*2 + shoot
##     move  0 idle | 1 forward | 2 back | 3 strafe-left | 4 strafe-right
##     turn  0 none | 1 left-slow | 2 right-slow | 3 left-fast | 4 right-fast
##     shoot 0 trigger released | 1 trigger held
##   ids 50..57  the v3w verbs (PROTOCOL Addenda E item 1 and H item 1):
##     50 pitch_up | 51 pitch_down | 52 crouch_toggle | 53 activate/use
##     54 jump | 55 aim_macro (snap to the nearest visible enemy's TORSO centre
##        and hold the trigger for the step) | 56 next_weapon | 57 ads_toggle
## Every verb drives an input the shipped game already exposes to a human.
## `ads` also remains an optional auxiliary wire bit, OR-ed with the id-57 latch.
##
## The blocking read lives in `_physics_process` with
## `process_physics_priority = -1000`, so intents are written before the player
## and the bots run in the same tick.

const PROTO_VERSION := 4
const N_ACTIONS := 58
## Pitch increment per PHYSICS TICK, so one control step (action_repeat = 8)
## moves the view by 8 * 0.02 = 0.16 rad = 9.2 deg -- the same construction the
## yaw verbs already use.
const PITCH_STEP := 0.02
## Torso hitbox centre, read off `scenes/{player,bot}.tscn` Hitboxes/Torso/Shape
## (y = +1.15).  The head hitbox sits at +1.60 and carries the 2.5x multiplier;
## aiming at the torso rather than the origin is PROTOCOL Addendum G item 3.
const TORSO_Y := 1.15
## Eye height: the `Head` node in scenes/player.tscn is at y = +1.60.
const EYE_Y := 1.6

var port: int = 50501
var action_repeat: int = 8
var max_steps: int = 0            # 0 = unlimited (episode length is the client's call)
var seed_val: int = 12345
var mode_name: String = "tdm"
var map_path: String = "res://maps/arena.tscn"
var bot_count: int = 6
var bot_skill: float = 1.0
var log_state: bool = false

var _server: TCPServer = null
var _peer: StreamPeerTCP = null
var _buf: String = ""
var _world: Node = null
var _me: Node = null
var _ticks_left: int = 0
var _step: int = 0
var _tick: int = 0
var _episode: int = 0
var _booted: bool = false
var _need_world: bool = false
var _ended: bool = false        # the host's own match_over has fired
var _nav_queries: int = 0
var _nav_fallbacks: int = 0
var _grid: Dictionary = {}
var _last_kills: int = 0
var _last_deaths: int = 0
var _last_hp: float = 100.0
var _events: Array = []
var _crouch_latch: bool = false   # v3w id 52 toggle state
var _ads_latch: bool = false      # v3w id 57 toggle state
var _macro_hit: int = 0           # combatant_id the last aim macro locked, else 0
## THESIS-UFA smooth look (FPS expansion, 2026-11-15; additive, DEFAULT OFF).  An
## optional `look` field on a step message, [yaw, pitch] in radians PER PHYSICS TICK,
## replaces a core id's discrete turn and pitch for that step.  It writes the same two
## per-tick rates the turn and pitch verbs write (`a_turn`, `a_pitch`), which the body
## adds on every tick to `_yaw` and `_pitch`, the two floats the shipped mouse look
## writes (scripts/player/player.gd _unhandled_input).  Verbs ignore it.  A message
## without the field runs the frozen path below unchanged.
const LOOK_CAP_TICK := 0.11635528346628864   # 400 deg/s at 60 Hz, joint yaw+pitch
var _look_on: bool = false
var _look_yaw: float = 0.0
var _look_pitch: float = 0.0
var _nav_cells: int = -1          # navigable 4 m cells on this map (measured once)

const MODES := {
	"dm": 0, "coop": 1, "tdm": 2, "dom": 3, "br": 4, "adventure": 5,
}

# ------------------------------------------------------------------ boot

func _ready() -> void:
	process_physics_priority = -1000
	# Stay alive while the tree is paused: the terminal freeze below pauses the
	# whole world so the host's own 3 s "return to menu" timer can never run and
	# tear the match down under a policy that is still reading it.
	process_mode = Node.PROCESS_MODE_ALWAYS
	_read_env()
	seed(seed_val)                       # global RNG: bots, weapon spread, drops
	if not _open_socket():
		return                           # fatal: never boot a world we cannot drive
	_boot_match()

func _env(name: String, dflt: String) -> String:
	var v := OS.get_environment(name).strip_edges()
	return v if v != "" else dflt

func _read_env() -> void:
	port = int(_env("OPENFIRE_PORT", "50501"))
	action_repeat = int(_env("OPENFIRE_ACTION_REPEAT", "8"))
	seed_val = int(_env("OPENFIRE_SEED", "12345"))
	mode_name = _env("OPENFIRE_MODE", "tdm").to_lower()
	map_path = _env("OPENFIRE_MAP", "res://maps/arena.tscn")
	bot_count = int(_env("OPENFIRE_BOTS", "6"))
	bot_skill = float(_env("OPENFIRE_SKILL", "1.0"))
	max_steps = int(_env("OPENFIRE_MAX_STEPS", "0"))
	log_state = _env("OPENFIRE_LOG", "0") == "1"

func _open_socket() -> bool:
	_server = TCPServer.new()
	var err := _server.listen(port, "127.0.0.1")
	if err != OK:
		push_error("OFBRIDGE: listen(%d) failed err=%d" % [port, err])
		get_tree().quit(2)
		return false
	print("OFBRIDGE: listening 127.0.0.1:", port, " proto=", PROTO_VERSION)
	# Block until the trainer connects (nothing has stepped yet, so no state drifts).
	while _peer == null:
		if _server.is_connection_available():
			_peer = _server.take_connection()
			_peer.set_no_delay(true)
		else:
			OS.delay_msec(2)
	print("OFBRIDGE: client connected")
	return true

func _boot_match() -> void:
	Game.config = {
		"mode": MODES.get(mode_name, 2),
		"map": map_path,
		"mission_id": "",
		"bot_count": bot_count,
		"bot_skill": bot_skill,
		"frag_limit": int(_env("OPENFIRE_FRAG_LIMIT", "0")),   # 0 = no early end
		"time_limit": 0,
		"mission_points": 10,
		"seed": seed_val,
		"map_size": 1,
		"theme": "",
	}
	# ENet port for the loopback host.  Derived from the bridge port but kept in a
	# low range: Windows reserves several 50000-51600 UDP blocks on this machine
	# (netsh int ipv4 show excludedportrange protocol=udp), and ENet fails there.
	var enet_base: int = 30000 + (port % 10000)
	var ok: bool = false
	for k in 24:
		ok = Net.host_game(enet_base + k)
		if ok:
			print("OFBRIDGE: enet host on ", enet_base + k)
			break
	if not ok:
		push_error("OFBRIDGE: Net.host_game failed")
		get_tree().quit(3)
		return
	_need_world = true          # root is still setting up children in _ready

func _spawn_world() -> void:
	_need_world = false
	_world = load("res://scenes/world.tscn").instantiate()
	get_tree().root.add_child(_world)
	_booted = false
	_ticks_left = 0
	_grid.clear()
	_events.clear()

func _teardown_world() -> void:
	if _world != null and is_instance_valid(_world):
		get_tree().root.remove_child(_world)
		_world.queue_free()
	_world = null
	_me = null
	Game.match_active = false
	Game.reset_scores()
	Game.coop_lives = 6

# ------------------------------------------------------------------ lockstep

func _physics_process(_delta: float) -> void:
	_tick += 1
	if _need_world:
		_spawn_world()
		return
	if _me == null or not is_instance_valid(_me):
		_me = _find_me()
		if _me == null:
			return                       # world still building; free-run the ticks
		_me.set("agent_driven", true)
		_last_hp = float(_me.get("sync_health"))
		_last_kills = 0
		_last_deaths = 0
		_booted = true
	if not _booted:
		return
	_track_coverage()
	if _nav_cells < 0 and _step >= 4:
		_nav_cells = _nav_grid_cells()      # navmesh has synchronised by now
	if not _ended and not Game.match_active:
		# The host ended the match on its own terms (frag limit, DOM_LIMIT).
		# Freeze the tree at that state instead of letting world.gd's
		# _show_result timer fire _leave_to_menu() under us.
		_ended = true
		get_tree().paused = true
	if _ticks_left > 0:
		_ticks_left -= 1
		return
	# --- end of a control step: publish state, block for the next action -------
	_send_state()
	var msg := _recv_blocking()
	if msg.is_empty():
		get_tree().quit(0)
		return
	match String(msg.get("cmd", "step")):
		"close":
			get_tree().quit(0)
			return
		"reset":
			_do_reset(int(msg.get("seed", seed_val)))
			return
		_:
			_look_on = false
			if msg.has("look"):
				var lk = msg["look"]
				if lk is Array and lk.size() >= 2:
					if typeof(lk[0]) in [TYPE_FLOAT, TYPE_INT] and typeof(lk[1]) in [TYPE_FLOAT, TYPE_INT]:
						_look_yaw = float(lk[0])
						_look_pitch = float(lk[1])
						_look_on = is_finite(_look_yaw) and is_finite(_look_pitch)
			_apply_action(int(msg.get("a", 0)), bool(msg.get("ads", false)))
	_step += 1
	_ticks_left = action_repeat - 1

func _do_reset(new_seed: int) -> void:
	seed_val = new_seed
	seed(seed_val)
	get_tree().paused = false
	_ended = false
	_teardown_world()
	_crouch_latch = false
	_ads_latch = false
	_macro_hit = 0
	_look_on = false
	_nav_cells = -1
	Game.config["seed"] = seed_val
	_episode += 1
	_step = 0
	_need_world = true

func _find_me() -> Node:
	for p in get_tree().get_nodes_in_group("player"):
		if p.is_multiplayer_authority():
			return p
	return null

# ------------------------------------------------------------------ actions

## Nearest enemy with a clear server ray from this body's eye to the target's
## TORSO centre.  Same LOS test `_state()` reports, so the macro can never aim at
## something the observation did not show.  Returns null when nothing is visible.
func _macro_target():
	var eye: Vector3 = _me.global_position + Vector3.UP * EYE_Y
	var best = null
	var best_d := 1e9
	for c in _combatants():
		if not is_instance_valid(c):
			continue
		if _flag(c, "dead") or _flag(c, "fully_dead") or _flag(c, "downed"):
			continue
		if int(c.get("team")) == int(_me.get("team")):
			continue
		var tc: Vector3 = c.global_position + Vector3.UP * TORSO_Y
		var d: float = _me.global_position.distance_to(c.global_position)
		if d > 120.0 or d >= best_d:
			continue
		if not _los_clear(eye, tc):
			continue
		best_d = d
		best = c
	return best

## v3w verb 55.  Writes the body's own look state (`_yaw`, `_pitch` -- the same
## two floats the mouse writes) so the view points at the torso centre.  Exact by
## construction and applied ONCE per control step, so the target's motion over
## the following 8 physics ticks is not tracked.  Addendum G item 3: the macro is
## superhuman and that is disclosed, not tuned.
func _aim_macro() -> int:
	var tgt = _macro_target()
	if tgt == null:
		return 0
	var eye: Vector3 = _me.global_position + Vector3.UP * EYE_Y
	var d: Vector3 = (tgt.global_position + Vector3.UP * TORSO_Y) - eye
	var flat := sqrt(d.x * d.x + d.z * d.z)
	# forward = basis * (0,0,-1) = (-sin yaw, 0, -cos yaw)  =>  yaw = atan2(-x, -z)
	var yaw := atan2(-d.x, -d.z)
	# head.rotation.x: +x pitches the camera UP, and the camera looks down -Z.
	var pitch := clampf(atan2(d.y, flat), -0.80, 0.80)
	_me.set("_yaw", yaw)
	_me.rotation.y = yaw
	_me.set("_pitch", pitch)
	_me.set("ofi_macro_tick", Engine.get_physics_frames())
	return int(tgt.get("combatant_id"))

func _apply_action(a: int, ads: bool) -> void:
	a = clampi(a, 0, N_ACTIONS - 1)
	var move := 0
	var turn := 0
	var shoot := 0
	var pitch_delta := 0.0
	_macro_hit = 0
	if a < 50:
		move = a / 10
		turn = (a % 10) / 2
		shoot = a % 2
	else:
		# v3w verbs are STANDALONE: the movement/turn/trigger triple is idle for
		# the step, exactly as the ET: Legacy v3w mapping does, so a verb costs a
		# step and the space stays a flat Discrete(N).
		match a:
			50: pitch_delta = PITCH_STEP
			51: pitch_delta = -PITCH_STEP
			52: _crouch_latch = not _crouch_latch
			53: _me.set("a_use", true)
			54: _me.set("a_jump", true)
			55:
				_macro_hit = _aim_macro()
				shoot = 1
			56: _me.set("a_next_weapon", true)
			57: _ads_latch = not _ads_latch
	var mv := Vector2.ZERO
	match move:
		1: mv = Vector2(0, -1)      # Input.get_vector(left,right,forward,back): forward = -y
		2: mv = Vector2(0, 1)
		3: mv = Vector2(-1, 0)
		4: mv = Vector2(1, 0)
	var yaw_delta := 0.0
	match turn:
		1: yaw_delta = 0.02       # +yaw = left (forward is -Z)
		2: yaw_delta = -0.02
		3: yaw_delta = 0.06
		4: yaw_delta = -0.06
	if _look_on and a < 50:
		var lk_mag := sqrt(_look_yaw * _look_yaw + _look_pitch * _look_pitch)
		var lk_k := 1.0
		if lk_mag > LOOK_CAP_TICK:
			lk_k = LOOK_CAP_TICK / lk_mag
		yaw_delta = _look_yaw * lk_k
		pitch_delta = _look_pitch * lk_k
	_me.set("a_move", mv)
	_me.set("a_turn", yaw_delta)
	_me.set("a_pitch", pitch_delta)
	_me.set("a_crouch", _crouch_latch)
	_me.set("a_shoot", shoot == 1)
	_me.set("a_ads", _ads_latch or ads)

# ------------------------------------------------------------------ state out

func _track_coverage() -> void:
	if _me == null or not is_instance_valid(_me):
		return
	var p: Vector3 = _me.global_position
	_grid[Vector2i(int(floor(p.x / 4.0)), int(floor(p.z / 4.0)))] = true

## `Object.get()` returns null for a property a body does not define (bots have
## no `fully_dead`), and GDScript 4 has no bool(null) constructor.
func _flag(n: Object, prop: String) -> bool:
	return n.get(prop) == true

func _los_clear(from: Vector3, to: Vector3) -> bool:
	var space: PhysicsDirectSpaceState3D = _me.get_world_3d().direct_space_state
	var q := PhysicsRayQueryParameters3D.create(from, to)
	q.collision_mask = 1                      # world geometry only
	q.exclude = [_me.get_rid()]
	return space.intersect_ray(q).is_empty()

## The next waypoint on the game's OWN navmesh toward `target`.  This is the same
## navigation map `scripts/ai/bot.gd` drives its NavigationAgent3D on -- the bridge
## only reads it, it does not add navigation.  Returns `target` when no path
## exists (or the navmesh has not synchronised yet).
func _nav_next(target: Vector3) -> Vector3:
	var map: RID = _me.get_world_3d().navigation_map
	if not map.is_valid():
		return target
	var path: PackedVector3Array = NavigationServer3D.map_get_path(
		map, _me.global_position, target, true)
	_nav_queries += 1
	if path.size() >= 2:
		return path[1]
	_nav_fallbacks += 1        # no path (or the navmesh has not synchronised)
	return target

## Size of the NAVIGABLE 4 m grid on the current map, measured once per episode
## from the game's own baked navigation map.  It is the denominator PROTOCOL
## Addendum F item 1 needs ("at least 60 % of the navigable grid measured on that
## map").  A cell counts as navigable when the navmesh's closest point to the
## cell centre is within half a cell horizontally, i.e. the cell contains navmesh.
func _nav_grid_cells() -> int:
	var map: RID = _me.get_world_3d().navigation_map
	if not map.is_valid():
		return 0
	var n := 0
	for ix in range(-16, 17):          # +-64 m, the largest stock map is 64 m
		for iz in range(-16, 17):
			var c := Vector3(ix * 4.0 + 2.0, 0.0, iz * 4.0 + 2.0)
			var q: Vector3 = NavigationServer3D.map_get_closest_point(map, c)
			if absf(q.x - c.x) <= 2.0 and absf(q.z - c.z) <= 2.0:
				n += 1
	return n

func _bearing_deg(target: Vector3) -> float:
	var fwd: Vector3 = -_me.global_transform.basis.z
	var d: Vector3 = target - _me.global_position
	d.y = 0.0
	if d.length() < 0.001:
		return 0.0
	var f2 := Vector2(fwd.x, fwd.z).normalized()
	var d2 := Vector2(d.x, d.z).normalized()
	return rad_to_deg(f2.angle_to(d2))         # + = target to the LEFT of forward

func _combatants() -> Array:
	var out: Array = []
	for n in get_tree().get_nodes_in_group("bot"):
		out.append(n)
	for n in get_tree().get_nodes_in_group("player"):
		if n != _me:
			out.append(n)
	return out

## GDScript has no list comprehension; loadout ids as a plain Array of String.
func _slot_ids(wm) -> Array:
	var out: Array = []
	if wm == null:
		return out
	for x in wm.loadout:
		out.append(String(x))
	return out

func _state() -> Dictionary:
	var wm = _me.get("weapons")
	var wid := ""
	var mag := 0
	var reserve := 0
	if wm != null:
		wid = String(wm.loadout[wm.current_index]) if wm.slot_filled(wm.current_index) else ""
		var am: Dictionary = wm.ammo.get(wid, {"mag": 0, "reserve": 0})
		mag = int(am.get("mag", 0))
		reserve = int(am.get("reserve", 0))
	var head_pos: Vector3 = _me.global_position + Vector3.UP * 1.5
	var vis: Array = []
	var nearest_enemy := -1.0
	for c in _combatants():
		if not is_instance_valid(c):
			continue
		if _flag(c, "dead") or _flag(c, "fully_dead") or _flag(c, "downed"):
			continue
		if int(c.get("team")) == int(_me.get("team")):
			continue
		var cp: Vector3 = c.global_position + Vector3.UP * 1.4
		var d: float = _me.global_position.distance_to(c.global_position)
		if nearest_enemy < 0.0 or d < nearest_enemy:
			nearest_enemy = d
		if d > 120.0 or not _los_clear(head_pos, cp):
			continue
		vis.append({
			"id": int(c.get("combatant_id")),
			"team": int(c.get("team")),
			"pos": [c.global_position.x, c.global_position.y, c.global_position.z],
			"dist": d,
			"bearing": _bearing_deg(c.global_position),
			"hp": float(c.get("sync_health")),
		})
	vis.sort_custom(func(x, y): return x["dist"] < y["dist"])

	var dom: Array = []
	for cp in get_tree().get_nodes_in_group("control_point"):
		var counts: Array = cp.team_counts()
		var nv: Vector3 = _nav_next(cp.global_position)
		dom.append({
			"id": String(cp.point_id),
			"pos": [cp.global_position.x, cp.global_position.y, cp.global_position.z],
			"nav": [nv.x, nv.y, nv.z],
			"bar": float(cp.bar),
			"owner": int(cp.owner_team),
			"blue": int(counts[0]),
			"red": int(counts[1]),
			"dist": _me.global_position.distance_to(cp.global_position),
			# `on_it` mirrors the point's OWN capture volume: control_point.gd
			# builds a BoxShape3D of (8,5,8) centred at y+2.5, and team_counts()
			# counts bodies overlapping that box.  A euclidean radius would
			# disagree with the host at the corners.
			"on_it": (absf(_me.global_position.x - cp.global_position.x) <= 4.0
				and absf(_me.global_position.z - cp.global_position.z) <= 4.0
				and _me.global_position.y - cp.global_position.y > -0.5
				and _me.global_position.y - cp.global_position.y < 5.0),
		})

	var pk: Array = []
	for p in get_tree().get_nodes_in_group("pickup"):
		if not is_instance_valid(p):
			continue
		pk.append({
			"kind": String(p.kind),
			"pos": [p.global_position.x, p.global_position.y, p.global_position.z],
			"dist": _me.global_position.distance_to(p.global_position),
			"available": bool(p.available),
			# authoritative respawn bookkeeping (unguarded instrument), so bug
			# 304's oracle can time `available` against the pickup's own
			# `respawn_time` export rather than a study-side constant.
			"n": int(p.ofi_collections),
			"rs": float(p.respawn_time),
		})
	pk.sort_custom(func(x, y): return x["dist"] < y["dist"])
	pk = pk.slice(0, 8)
	for e in pk:                       # navmesh waypoint for the ones we report
		var t := Vector3(e["pos"][0], e["pos"][1], e["pos"][2])
		var nv2: Vector3 = _nav_next(t)
		e["nav"] = [nv2.x, nv2.y, nv2.z]

	var my_id := int(_me.get("combatant_id"))
	var row: Dictionary = Game.scores.get(my_id, {"kills": 0, "deaths": 0})
	var kills := int(row.get("kills", 0))
	var deaths := int(row.get("deaths", 0))
	var ev: Array = []
	if kills > _last_kills:
		ev.append({"e": "kill", "n": kills - _last_kills})
	if deaths > _last_deaths:
		ev.append({"e": "death", "n": deaths - _last_deaths})
	var hp := float(_me.get("sync_health"))
	if hp < _last_hp - 0.01:
		ev.append({"e": "damage_taken", "d": _last_hp - hp})
	_last_kills = kills
	_last_deaths = deaths
	_last_hp = hp

	return {
		"proto": PROTO_VERSION,
		"n_actions": N_ACTIONS,
		"macro_target": _macro_hit,
		"step": _step,
		"tick": _tick,
		"episode": _episode,
		"mode": mode_name,
		"self": {
			"id": my_id,
			"team": int(_me.get("team")),
			"pos": [_me.global_position.x, _me.global_position.y, _me.global_position.z],
			"yaw": float(_me.rotation.y),
			"pitch": float(_me.get("_pitch")) if _me.get("_pitch") != null else 0.0,
			"vel": [_me.velocity.x, _me.velocity.y, _me.velocity.z],
			"hp": hp,
			"alive": not (_flag(_me, "dead") or _flag(_me, "downed")),
			"weapon": wid,
			"mag": mag,
			"reserve": reserve,
			"ads": _flag(_me, "a_ads"),
			"crouch": float(_me.get("sync_crouch")),
			"weapon_slot": (int(wm.current_index) if wm != null else -1),
			"slots": _slot_ids(wm),
			"grenades": int(_me.get("grenades")),
			"shots_fired": int(_me.get("shots_fired")),
			"shots_hit": int(_me.get("shots_hit")),
			"kills": kills,
			"deaths": deaths,
			"on_floor": _me.is_on_floor(),
		},
		"enemies": vis,
		"n_enemies_alive": _combatants().size(),
		"nearest_enemy_dist": nearest_enemy,
		"dom": dom,
		"dom_score": [int(Game.dom_score[0]), int(Game.dom_score[1])],
		"pickups": pk,
		"coverage_cells": _grid.size(),
		"nav_grid_cells": _nav_cells,
		"nav_queries": _nav_queries,
		"nav_fallbacks": _nav_fallbacks,
		"match_active": bool(Game.match_active),
		"events": ev,
		"bug_events": OFBugs.drain_events(),
		"instr": OFBugs.drain_instr(),
		"bugs_armed": OFBugs.armed_list(),
		"done": (max_steps > 0 and _step >= max_steps) or _ended,
	}

# ------------------------------------------------------------------ wire

func _send_state() -> void:
	var line := JSON.stringify(_state()) + "\n"
	_peer.poll()
	if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		get_tree().quit(0)
		return
	_peer.put_data(line.to_utf8_buffer())

func _recv_blocking() -> Dictionary:
	while true:
		var nl := _buf.find("\n")
		if nl >= 0:
			var line := _buf.substr(0, nl)
			_buf = _buf.substr(nl + 1)
			var parsed = JSON.parse_string(line)
			return parsed if parsed is Dictionary else {}
		_peer.poll()
		if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			return {}
		var n := _peer.get_available_bytes()
		if n > 0:
			var res: Array = _peer.get_data(n)
			if int(res[0]) == OK:
				_buf += (res[1] as PackedByteArray).get_string_from_utf8()
		else:
			OS.delay_usec(50)
	return {}
