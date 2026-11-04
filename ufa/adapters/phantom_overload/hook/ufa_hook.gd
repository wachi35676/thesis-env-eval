extends SceneTree
# UFA T1 hook for Phantom Overload (Godot 4.7). Not part of the game.
#
# Run as the main loop from the WORKING COPY (see apply.py):
#   godot --headless --path <work>/game --fixed-fps 60 -s res://ufa_hook.gd
# It loads the game's own Main scene, starts a world the way the Quickplay button does
# (Main.start_game, STANDARD mode), listens on 127.0.0.1:$UFA_PORT and speaks
# newline-delimited JSON. One "step" advances exactly STEP_TICKS physics ticks
# (8 x 1/60 s = 133.3 ms of game time). Game time advances only while a step is in
# flight: the hook blocks inside its own _process while it waits.
#
# Input goes through the game's own functions: Input.action_press for walk_*, the
# Player's own yaw()/pitch() for look (the body of its mouse handler), and the Player's
# own fire path (Gun.fire(), then the counters Player._input updates).
# Two game settings are changed, both existing game options:
#   Globals.headless = false   (the game disables the whole World when the display is
#                               the headless one; the world is the game)
#   Globals.disable_multithreaded_worldgen = true   (deterministic world generation)

const STEP_TICKS = 8
const SETTLE_MIN_TICKS = 6
const SETTLE_MAX_TICKS = 600

var server = null
var peer = null
var buf = ""
var phase = "connect"           # connect | reload | load | settle | step | wait
var ticks_left = 0
var settle_ticks = 0
var tick = 0
var frames_total = 0
var accept_deadline = 0
var idle_timeout_ms = 180000
var main_scene = ""
var cur = {}
var world_index = 3
var cfg_seed = 1
var fire_pending = false
var prev_fire = 0               # fire level of the previous step: a press edge is 0 -> 1 only
var old_scene = null

# per-step trackers
var shots_step = []             # {"tick","fired","target","kill"}

func _initialize():
	main_scene = ProjectSettings.get_setting("application/run/main_scene")
	var port = int(OS.get_environment("UFA_PORT"))
	if OS.get_environment("UFA_IDLE_TIMEOUT_MS") != "":
		idle_timeout_ms = int(OS.get_environment("UFA_IDLE_TIMEOUT_MS"))
	if OS.get_environment("UFA_WORLD") != "":
		world_index = int(OS.get_environment("UFA_WORLD"))
	server = TCPServer.new()
	var err = server.listen(port, "127.0.0.1")
	print("UFA hook listen ", port, " err=", err)
	accept_deadline = Time.get_ticks_msec() + 60000
	seed(1)
	physics_frame.connect(_on_physics_frame)
	change_scene_to_file(main_scene)

# ------------------------------------------------------------------ io
func _send(obj):
	peer.put_data((JSON.stringify(obj) + "\n").to_utf8_buffer())

func _read_line_blocking():
	var t_end = Time.get_ticks_msec() + idle_timeout_ms
	while true:
		var nl = buf.find("\n")
		if nl >= 0:
			var line = buf.substr(0, nl)
			buf = buf.substr(nl + 1)
			return line
		peer.poll()
		if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			return null
		var n = peer.get_available_bytes()
		if n > 0:
			var r = peer.get_data(n)
			if r[0] == OK:
				buf += r[1].get_string_from_utf8()
		else:
			if Time.get_ticks_msec() > t_end:
				return null
			OS.delay_usec(100)
	return null

func _wait_command():
	while true:
		var line = _read_line_blocking()
		if line == null:
			print("UFA hook: peer gone or idle timeout, quitting")
			_release_all()
			quit()
			return
		if _handle(line):
			return

# ------------------------------------------------------------------ helpers
func _v(v):
	return [v.x, v.y, v.z]

func _g(d, k, dflt):
	if typeof(d) == TYPE_DICTIONARY and d.has(k):
		return d[k]
	return dflt

func _glob():
	return root.get_node_or_null("Globals")

func _main():
	if current_scene == null or current_scene.name != "Main":
		return null
	return current_scene

func _world():
	var m = _main()
	if m == null:
		return null
	var w = m.current_world
	if w == null or not is_instance_valid(w) or not w.is_node_ready():
		return null
	return w

func _player():
	var w = _world()
	if w == null:
		return null
	return w.player

func _phantoms():
	var w = _world()
	if w == null:
		return []
	return w.phantoms.get_children()

func _is_pickup(n):
	var s = n.get_script()
	return s != null and str(s.resource_path).ends_with("Pickups/Pickup.gd")

# ------------------------------------------------------------------ state
func _state():
	var st = {"tick": tick, "frames": frames_total, "physics_frames": Engine.get_physics_frames()}
	var p = _player()
	var w = _world()
	if p == null:
		st["error"] = "no player"
		return st
	var cam = p.camera
	var gun = p.gun
	var eye = cam.global_transform.origin
	var fwd = -cam.global_transform.basis.z
	st["player"] = {
		"pos": _v(p.global_transform.origin),
		"eye": _v(eye),
		"fwd": _v(fwd),
		"pitch": rad_to_deg(cam.rotation.x),
		"vel": _v(p.velocity),
		"dead": p.dead,
		"on_floor": p.is_on_floor(),
		"fov": cam.fov,
		"ammo": (gun.ammo if gun != null else null),
		"shots": (gun.shots if gun != null else 0),
		"kills": (gun.kills if gun != null else 0),
		"pickups": p.pickup_count,
		"time": p.time_count,
		"gun_ready": (gun != null and gun.timer.is_stopped()),
	}
	var space = p.get_world_3d().direct_space_state
	var ph = []
	var nearest = ""
	var nd = 1e18
	for e in _phantoms():
		var apos = e.global_transform.origin + Vector3(0, 1.0, 0)
		var q = PhysicsRayQueryParameters3D.create(eye, apos)
		q.exclude = [p.get_rid()]
		var hit = space.intersect_ray(q)
		var los = (not hit.has("collider")) or hit["collider"] == e
		var d = p.global_transform.origin.distance_to(e.global_transform.origin)
		if d < nd:
			nd = d
			nearest = str(e.id)
		ph.append({"id": str(e.id), "pos": _v(e.global_transform.origin), "los": los,
				"dist": d})
	st["phantoms"] = ph
	st["nearest"] = nearest
	st["nearest_dist"] = (nd if nd < 1e17 else null)
	var pk = []
	for c in w.get_children():
		if c is Area3D and _is_pickup(c):
			pk.append({"id": str(c.id), "pos": _v(c.global_transform.origin), "ammo": c.ammo})
	st["pickups_world"] = pk
	st["shot_log"] = shots_step
	st["world"] = w.scene_file_path
	st["world_seed"] = _glob().get("world_seed")
	return st

# ------------------------------------------------------------------ input
func _set_action(name, on):
	if on:
		Input.action_press(name)
	else:
		Input.action_release(name)

func _release_all():
	for a in ["walk_forward", "walk_back", "walk_left", "walk_right", "fire"]:
		Input.action_release(a)

func _apply_hold():
	var mv = int(_g(cur, "move", 0))
	_set_action("walk_forward", mv == 1)
	_set_action("walk_back", mv == 2)
	_set_action("walk_left", mv == 3)
	_set_action("walk_right", mv == 4)

func _per_tick_look():
	var yawd = float(_g(cur, "yaw_deg", 0.0))      # + = left
	var pitd = float(_g(cur, "pitch_deg", 0.0))    # + = up
	if yawd == 0.0 and pitd == 0.0:
		return
	var p = _player()
	if p == null or p.dead:
		return
	if yawd != 0.0:
		p.yaw(deg_to_rad(yawd) / STEP_TICKS)
	if pitd != 0.0:
		p.pitch(deg_to_rad(pitd) / STEP_TICKS)

func _do_fire():
	# Mirrors the body of Player._input for the "fire" action (the real handler also
	# needs a captured mouse, which a headless display does not have). Gun.fire() is
	# the game's own function and keeps its own cooldown and ammo rules.
	var p = _player()
	if p == null or p.dead or p.gun == null:
		return
	var gun = p.gun
	var s0 = gun.shots
	var k0 = gun.kills
	var col = gun.raycast.get_collider()
	var tgt = ""
	if col != null and col.has_method("get_rekt") and "id" in col:
		tgt = str(col.id)
	gun.fire()
	p.kill_counter.text = str(gun.kills)
	if int(_glob().get("mode")) == 0:      # Globals.Mode.STANDARD
		p.ammo_counter.set_ammo(gun.ammo)
	shots_step.append({"tick": tick, "fired": gun.shots > s0, "target": tgt,
			"kill": gun.kills > k0})

# ------------------------------------------------------------------ commands
func _begin_load():
	var gl = _glob()
	gl.set("disable_multithreaded_worldgen", true)
	gl.set("headless", false)
	gl.set("world_seed", cfg_seed)
	_main().start_game(world_index, 0, cfg_seed)       # 0 = Globals.Mode.STANDARD
	phase = "load"
	settle_ticks = 0

func _handle(line):
	var msg = JSON.parse_string(line)
	if typeof(msg) != TYPE_DICTIONARY:
		_send({"error": "bad json"})
		return false
	var cmd = _g(msg, "cmd", "")
	if cmd == "reset":
		_release_all()
		cfg_seed = int(_g(msg, "seed", 1))
		world_index = int(_g(msg, "world", world_index))
		seed(cfg_seed)
		shots_step = []
		fire_pending = false
		prev_fire = 0
		paused = false
		old_scene = current_scene
		change_scene_to_file(main_scene)
		tick = 0
		phase = "reload"
		settle_ticks = 0
		return true
	elif cmd == "step":
		cur = _g(msg, "action", {})
		shots_step = []
		_apply_hold()
		# The shipped handler fires on the press event only (event.is_action_pressed, no echo),
		# so a held trigger fires once. Press on the 0 -> 1 edge, hold while 1, release on 1 -> 0.
		var f_now = int(_g(cur, "fire", 0))
		if f_now == 1 and prev_fire == 0:
			fire_pending = true
		prev_fire = f_now
		ticks_left = STEP_TICKS
		phase = "step"
		return true
	elif cmd == "state":
		_send(_state())
		return false
	elif cmd == "screenshot":
		var img = root.get_texture().get_image()
		var err = ERR_UNAVAILABLE
		if img != null and not img.is_empty():
			err = img.save_png(str(_g(msg, "path", "user://shot.png")))
		_send({"ok": err == OK, "err": err})
		return false
	elif cmd == "close":
		_release_all()
		quit()
		return true
	_send({"error": "unknown cmd " + str(cmd)})
	return false

# ------------------------------------------------------------------ main loop
func _on_physics_frame():
	if phase == "settle":
		settle_ticks += 1
	elif phase == "step":
		tick += 1
		ticks_left -= 1
		var first_tick = ticks_left == STEP_TICKS - 1
		if first_tick and fire_pending:
			fire_pending = false
			_do_fire()
		_per_tick_look()

func _process(_delta):
	frames_total += 1
	# Held every frame: the game's settings menu (Godopt) may write these back.
	var gl = _glob()
	if gl != null:
		gl.set("disable_multithreaded_worldgen", true)
		gl.set("headless", false)
	if phase == "connect":
		if server.is_connection_available():
			peer = server.take_connection()
			peer.set_no_delay(true)
			phase = "wait"
			_send({"hello": "ufa_phantom_overload", "godot": Engine.get_version_info()["string"]})
			_wait_command()
		elif Time.get_ticks_msec() > accept_deadline:
			print("UFA hook: nobody connected, quitting")
			quit()
		return false
	if phase == "reload":
		if _main() != null and current_scene != old_scene and _main().is_node_ready():
			_begin_load()
		return false
	if phase == "load":
		if _player() != null:
			paused = false                 # Main.unpause() pauses when the root has no focus
			phase = "settle"
			settle_ticks = 0
		return false
	if phase == "settle":
		paused = false
		var p = _player()
		if p != null and ((settle_ticks >= SETTLE_MIN_TICKS and p.is_on_floor()) or settle_ticks >= SETTLE_MAX_TICKS):
			tick = 0
			shots_step = []
			phase = "wait"
			var st = _state()
			st["reset"] = true
			st["settle_ticks"] = settle_ticks
			_send(st)
			_wait_command()
		return false
	if phase == "step":
		if ticks_left <= 0:
			phase = "wait"
			_send(_state())
			_wait_command()
		return false
	return false
