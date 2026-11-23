extends SceneTree
# UFA T1 hook for Godot Small FPS (Godot 4.6). Not part of the game.
#
# Run as the main loop from the WORKING COPY (see apply.py):
#   godot --headless --path <work>/game --fixed-fps 60 -s res://ufa_hook.gd
# It loads the game's own main scene unchanged, listens on 127.0.0.1:$UFA_PORT and
# speaks newline-delimited JSON. One "step" advances exactly STEP_TICKS physics
# ticks (8 x 1/60 s = 133.3 ms of game time). Game time advances only while a
# step is in flight: the hook blocks inside its own _process while it waits.
#
# Inputs go through the game's own input path:
#   * Input.action_press / action_release for move_*, jump, crouch, fire
#     (fire is pressed in _process, where Player._process reads just_pressed;
#      jump is pressed on the physics_frame signal, where Controller reads it);
#   * mouse look as InputEventMouseMotion pushed into the root viewport, so
#     Controller._input does the rotation with the game's own sensitivity.
# No game file is modified; this file is added to the working copy only.

const STEP_TICKS = 8
const SETTLE_TICKS = 12
const SENS_DEG_PER_UNIT = 0.26      # Player.mouse_sensitivity 2.6 / 10 in Controller._input
const BALL_SCENE = "res://Scenes/Sprites/Ball.tscn"

var server = null
var peer = null
var buf = ""
var phase = "connect"           # connect | settle | step | wait
var ticks_left = 0
var settle_left = 0
var tick = 0
var frames_total = 0
var accept_deadline = 0
var idle_timeout_ms = 180000
var main_scene = ""
var cur = {}
var fire_release_pending = false   # unused since pass 3
var fire_held = false
var jump_pending = false
var jump_held = false
var debug_on = false
var pace_us = 0                 # optional real-time pacing per physics tick
var last_tick_us = 0
var detstart_frames = 0         # H365 amendment 2026-11-23: deterministic start, 0 = off

# trackers (reset every episode)
var balls = {}                  # instance id -> true
var fired = 0                   # balls spawned during the current step
var ball_hits = []              # {"victim", "tick", "ball"} during the current step
var hit_seen = {}               # "ball:robot" -> true
var ball_seq = 0                # balls spawned this episode

func _initialize():
	main_scene = ProjectSettings.get_setting("application/run/main_scene")
	var port = int(OS.get_environment("UFA_PORT"))
	if OS.get_environment("UFA_IDLE_TIMEOUT_MS") != "":
		idle_timeout_ms = int(OS.get_environment("UFA_IDLE_TIMEOUT_MS"))
	if OS.get_environment("UFA_PACE_US") != "":
		pace_us = int(OS.get_environment("UFA_PACE_US"))
	# H365 amendment 2026-11-23: deterministic start, switched by UFA_DETSTART_FRAMES, off when unset.
	if OS.get_environment("UFA_DETSTART_FRAMES") != "":
		detstart_frames = int(OS.get_environment("UFA_DETSTART_FRAMES"))
	debug_on = OS.get_environment("UFA_DEBUG") == "1"
	server = TCPServer.new()
	var err = server.listen(port, "127.0.0.1")
	print("UFA hook listen ", port, " err=", err)
	accept_deadline = Time.get_ticks_msec() + 60000
	seed(1)
	physics_frame.connect(_on_physics_frame)
	# The main scene is NOT loaded here. It is loaded by the first reset command, so no
	# physics tick runs on a live world before the first episode (a wall-time dependent
	# number of ticks, 21 to 174 measured, made combat runs diverge between launches).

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

func _player():
	if current_scene == null or not current_scene.has_node("Player"):
		return null
	return current_scene.get_node("Player")

func _group_children(path):
	var out = []
	if current_scene != null and current_scene.has_node(path):
		for c in current_scene.get_node(path).get_children():
			out.append(c)
	return out

func _free_balls():
	for c in root.get_children():
		if c != current_scene and c.scene_file_path == BALL_SCENE:
			c.queue_free()

func _on_ball_body(body, bid):
	if body != null and body is RigidBody3D and body.get_script() != null \
			and str(body.get_script().resource_path).ends_with("Robot.gd"):
		var key = str(bid) + ":" + str(body.name)
		if hit_seen.has(key):
			return                  # count one hit per ball per robot
		hit_seen[key] = true
		ball_hits.append({"victim": str(body.name), "tick": tick, "ball": bid})

func _scan_balls():
	for c in root.get_children():
		if c == current_scene or c.scene_file_path != BALL_SCENE:
			continue
		var id = c.get_instance_id()
		if balls.has(id):
			continue
		# Ball.tscn reports max_contacts_reported = 1. A ball touching floor and robot in one
		# tick then reports whichever contact Jolt's worker threads delivered first, so a hit
		# event appeared or not between identical runs. Raise it on the instance (game file
		# unchanged). Only the ball's own sound script listens to the signal besides this hook.
		c.max_contacts_reported = 8
		ball_seq += 1
		balls[id] = true
		fired += 1
		# a per-episode sequence number, not the engine instance id (which varies per launch)
		c.body_entered.connect(_on_ball_body.bind(ball_seq))

func _state():
	var p = _player()
	var st = {"tick": tick, "frames": frames_total, "physics_frames": Engine.get_physics_frames(),
		"pps": Engine.physics_ticks_per_second, "time_scale": Engine.time_scale}
	if p == null:
		st["error"] = "no player"
		return st
	var head = p.get_node("Head")
	var cam = p.get_node("Head/Camera3D")
	var fwd = -head.global_transform.basis.z
	st["player"] = {
		"pos": _v(p.global_transform.origin),
		"eye": _v(cam.global_transform.origin),
		"fwd": _v(fwd),
		"pitch": head.rotation_degrees.x,
		"vel": _v(p.velocity),
		"health": p.health, "health_max": p.max_health,
		"dead": p.dead, "paused": p.paused,
		"fov": cam.fov, "on_floor": p.is_on_floor(),
		"crouch_held": Input.is_action_pressed("crouch"),
		"last_attack_pos": _v(p._last_attack_pos),
	}
	var space = p.get_world_3d().direct_space_state
	var eye = cam.global_transform.origin
	var rb = []
	for r in _group_children("TheMap/Props/Robots"):
		var target = r.get_node("RayCast3D").global_transform.origin
		var q = PhysicsRayQueryParameters3D.create(eye, target)
		q.exclude = [p.get_rid()]
		var hit = space.intersect_ray(q)
		var los = hit.has("collider") and hit["collider"] == r
		rb.append({"name": str(r.name), "pos": _v(r.global_transform.origin),
				"defeated": r.get("_defeated"), "interested": r.get("_interested"),
				"los": los, "dist": eye.distance_to(target)})
	st["robots"] = rb
	var hp = []
	for h in _group_children("TheMap/Props/HealthPacks"):
		hp.append({"name": str(h.name), "pos": _v(h.global_transform.origin)})
	st["healthpacks"] = hp
	st["fired"] = fired
	st["ball_hits"] = ball_hits
	st["balls_live"] = balls.size()
	var bp = []
	for c in root.get_children():
		if c != current_scene and c.scene_file_path == BALL_SCENE:
			bp.append(_v(c.global_transform.origin))
	st["balls_pos"] = bp
	return st

# ------------------------------------------------------------------ input
func _set_action(name, on):
	if on:
		Input.action_press(name)
	else:
		Input.action_release(name)

func _release_all():
	for a in ["move_forward", "move_backward", "move_left", "move_right", "jump",
			"crouch", "sprint", "fire"]:
		Input.action_release(a)

func _apply_hold():
	var mv = int(_g(cur, "move", 0))
	_set_action("move_forward", mv == 1)
	_set_action("move_backward", mv == 2)
	_set_action("move_left", mv == 3)
	_set_action("move_right", mv == 4)
	_set_action("crouch", int(_g(cur, "crouch", 0)) == 1)

func _per_tick_look():
	var yaw = float(_g(cur, "yaw_deg", 0.0))      # + = left
	var pit = float(_g(cur, "pitch_deg", 0.0))    # + = up
	if yaw == 0.0 and pit == 0.0:
		return
	var ev = InputEventMouseMotion.new()
	ev.relative = Vector2(-yaw / SENS_DEG_PER_UNIT / STEP_TICKS, -pit / SENS_DEG_PER_UNIT / STEP_TICKS)
	root.push_input(ev, true)

# ------------------------------------------------------------------ commands
func _handle(line):
	var msg = JSON.parse_string(line)
	if typeof(msg) != TYPE_DICTIONARY:
		_send({"error": "bad json"})
		return false
	var cmd = _g(msg, "cmd", "")
	if cmd == "reset":
		_release_all()
		seed(int(_g(msg, "seed", 1)))
		_free_balls()
		balls = {}
		hit_seen = {}
		ball_seq = 0
		fired = 0
		ball_hits = []
		fire_release_pending = false
		fire_held = false
		jump_pending = false
		jump_held = false
		if AudioServer.get_bus_count() > 0 and AudioServer.get_bus_effect_count(0) > 1:
			AudioServer.set_bus_effect_enabled(0, 1, false)   # undo the death muffle
		change_scene_to_file(main_scene)
		tick = 0
		settle_left = SETTLE_TICKS
		phase = "settle"
		return true
	elif cmd == "step":
		cur = _g(msg, "action", {})
		fired = 0
		ball_hits = []
		_apply_hold()
		if int(_g(cur, "jump", 0)) == 1:
			jump_pending = true
		# Edge triggered like shipped input: press on 0 to 1, hold while 1,
		# release on 1 to 0. The gun fires on is_action_just_pressed.
		var want_fire = int(_g(cur, "fire", 0)) == 1
		if want_fire and not fire_held:
			Input.action_press("fire")     # read by Player._process later this frame
			fire_held = true
		elif not want_fire and fire_held:
			Input.action_release("fire")
			fire_held = false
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
	elif cmd == "debug" and debug_on:
		# Event path verification only (UFA_DEBUG=1, never set by the adapter's normal
		# run): place the body or set its health so rare events can be exercised.
		var pl = _player()
		if msg.has("pos"):
			var v = msg["pos"]
			pl.global_position = Vector3(v[0], v[1], v[2])
		if msg.has("head_y"):
			pl.get_node("Head").rotation_degrees.y = float(msg["head_y"])
		if msg.has("head_x"):
			pl.get_node("Head").rotation_degrees.x = float(msg["head_x"])
		if msg.has("health"):
			pl.health = int(msg["health"])
		_send(_state())
		return false
	elif cmd == "close":
		_release_all()
		quit()
		return true
	_send({"error": "unknown cmd " + str(cmd)})
	return false

# ------------------------------------------------------------------ main loop
# Connected to SceneTree.physics_frame, which fires before any node's
# _physics_process in the same tick, so Controller sees just_pressed("jump").
func _on_physics_frame():
	if pace_us > 0:
		var now = Time.get_ticks_usec()
		var wait = pace_us - (now - last_tick_us)
		if wait > 0 and last_tick_us > 0:
			OS.delay_usec(wait)
		last_tick_us = Time.get_ticks_usec()
	if phase == "settle":
		settle_left -= 1
	elif phase == "step":
		tick += 1
		ticks_left -= 1
		# Jump is held for the whole step and released on the next step's first
		# tick. A one tick tap is lost: the body touches the floor on only one
		# tick in eight at rest (see ADAPTER.md), and Controller drops a queued
		# jump the moment it reads just_released.
		var first_tick = ticks_left == STEP_TICKS - 1
		var just_released = false
		if jump_held and first_tick:
			Input.action_release("jump")
			jump_held = false
			just_released = true
		if jump_pending and not just_released:
			Input.action_press("jump")
			jump_pending = false
			jump_held = true
		_per_tick_look()
		_scan_balls()

func _process(_delta):
	frames_total += 1
	if phase == "connect":
		if detstart_frames > 0:
			# H365 amendment 2026-11-23: let exactly detstart_frames empty physics ticks run (no scene is
			# loaded yet), then wait for the connection WITHOUT ticking, so Engine.get_physics_frames()
			# is the same at every launch. Off (0) leaves the connect phase exactly as before.
			if Engine.get_physics_frames() < detstart_frames:
				return false
			while not server.is_connection_available():
				if Time.get_ticks_msec() > accept_deadline:
					print("UFA hook: nobody connected, quitting")
					quit()
					return false
				OS.delay_usec(1000)
		if server.is_connection_available():
			peer = server.take_connection()
			peer.set_no_delay(true)
			phase = "wait"
			_send({"hello": "ufa_godot_small_fps", "godot": Engine.get_version_info()["string"]})
			_wait_command()
		elif Time.get_ticks_msec() > accept_deadline:
			print("UFA hook: nobody connected, quitting")
			quit()
		return false
	if phase == "settle":
		if settle_left <= 0 and _player() != null:
			tick = 0
			balls = {}
			ball_seq = 0
			_free_balls()
			fired = 0
			ball_hits = []
			phase = "wait"
			var st = _state()
			st["reset"] = true
			_send(st)
			_wait_command()
		return false
	if phase == "step":
		if ticks_left <= 0:
			_scan_balls()
			phase = "wait"
			_send(_state())
			_wait_command()
		return false
	return false
