extends SceneTree
# UFA T1 hook for unfa FPS (Godot 3.0). Not part of the game.
#
# Run as the main loop:  godot --path <work copy> --no-window --fixed-fps 60 -s ufa_hook.gd
# It loads the game's own main scene, listens on 127.0.0.1:$UFA_PORT and speaks
# newline-delimited JSON. One "step" advances exactly STEP_TICKS physics ticks
# (8 x 1/60 s = 133.3 ms of game time) under --fixed-fps lockstep.
# Inputs go through the game's own input path: Input.action_press for the
# InputMap actions and Input.parse_input_event for mouse look and the fire button,
# so Player.gd's own walk(), mouselook() and _input() do the work.
# No game file is modified.

const STEP_TICKS = 8
const MOUSE_SENS = 0.2          # Player.gd mouse_sensitivity (deg per relative unit)
const SETTLE_TICKS = 20
const BOUNDS_MARGIN = 20.0      # metres beyond the map's AABB before a bolt counts as escaped

var server = null
var peer = null
var buf = ""
var phase = "connect"           # connect | settle | step | wait
var ticks_left = 0
var tick = 0                    # physics ticks since the last reset
var game_t = 0.0                # sum of the engine's own per-frame delta since the last reset
var frames_total = 0
var accept_deadline = 0
var cur = {}                    # current action
var hits = []                   # projectile impacts seen during this step
var seen_proj = {}              # instance id -> true once its impact is recorded
var main_scene = ""
var pending_reply_kind = ""
var render_on = true
var idle_timeout_ms = 120000
var map_bounds = null           # AABB of the map, grown by BOUNDS_MARGIN
var culled_total = 0

func _initialize():
	main_scene = ProjectSettings.get_setting("application/run/main_scene")
	var port = int(OS.get_environment("UFA_PORT"))
	if OS.get_environment("UFA_IDLE_TIMEOUT_MS") != "":
		idle_timeout_ms = int(OS.get_environment("UFA_IDLE_TIMEOUT_MS"))
	server = TCP_Server.new()
	var err = server.listen(port, "127.0.0.1")
	print("UFA hook listen ", port, " err=", err)
	accept_deadline = OS.get_ticks_msec() + 60000
	seed(1)
	AudioServer.set_bus_mute(0, true)     # the agent's run makes no sound on the host
	change_scene(main_scene)

# ------------------------------------------------------------------ io
func _send(obj):
	var s = to_json(obj) + "\n"
	peer.put_data(s.to_utf8())

func _read_line_blocking():
	var t_end = OS.get_ticks_msec() + idle_timeout_ms
	while true:
		var nl = buf.find("\n")
		if nl >= 0:
			var line = buf.substr(0, nl)
			buf = buf.substr(nl + 1, buf.length() - nl - 1)
			return line
		if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			return null
		var n = peer.get_available_bytes()
		if n > 0:
			var r = peer.get_data(n)
			if r[0] == OK:
				buf += r[1].get_string_from_utf8()
		else:
			if OS.get_ticks_msec() > t_end:
				return null
			OS.delay_usec(200)
	return null

# ------------------------------------------------------------------ helpers
func _v(v):
	return [v.x, v.y, v.z]

func _player():
	if current_scene == null:
		return null
	return current_scene.get_node("Characters/Player")

func _enemies():
	var out = []
	if current_scene == null or not current_scene.has_node("Characters/Enemies"):
		return out
	for e in current_scene.get_node("Characters/Enemies").get_children():
		out.append(e)
	return out

func _pickups(node, out):
	if node.get("state_active") != null and node.get("contents") != null:
		out.append(node)
	for c in node.get_children():
		_pickups(c, out)
	return out

func _clear_root_extras():
	# projectiles and impact effects are added to the root, outside the scene
	for c in root.get_children():
		if c != current_scene:
			c.queue_free()

func _grow_bounds(node):
	if node is VisualInstance and node.has_method("get_transformed_aabb"):
		var a = node.get_transformed_aabb()
		if a.size.length() > 0.0:
			if map_bounds == null:
				map_bounds = a
			else:
				map_bounds = map_bounds.merge(a)
	for c in node.get_children():
		_grow_bounds(c)

func _cull_leaks():
	# Leaks in the game itself grow without bound and slow every later frame
	# (24 steps/s falling to 2 within 300 steps). No fix touches gameplay; all are
	# disclosed in ADAPTER.md and no game file is changed.
	# 1. BlasterProjectileHit.tscn's animation calls the method "queue_free()" with the
	#    brackets in its name, which does not exist, so every impact effect (a light,
	#    particles and a sound) stays forever. Free it when its 1 s animation ends,
	#    which is what the track meant to do.
	# 2. A bolt that hits nothing flies on forever. Beyond the map bounds it can never
	#    collide, so free it there.
	# 3. Enemy.trackPlayer() appends to a hidden debug Label every frame and only clears
	#    it when the enemy's debug flag is set, so the text and its layout cost grow for
	#    ever. Clear it here. Nothing reads that label.
	for e in _enemies():
		if e.has_node("Debug/Label"):
			e.get_node("Debug/Label").text = ""
	# 4. Player.debug() calls get_euler() every frame; rotation rounding soon fails the
	#    engine's strict is_rotation() test and each frame then logs an error. Taking
	#    the rounding back out changes the look direction by far less than 1e-5 deg.
	var p = _player()
	if p != null:
		var head = p.get_node("Head")
		head.transform = head.transform.orthonormalized()
		var cam = p.get_node("Head/Camera")
		cam.transform = cam.transform.orthonormalized()
	for c in root.get_children():
		if c == current_scene or c.is_queued_for_deletion():
			continue
		if c.has_node("HitParticles") and c.has_node("AnimationPlayer"):
			if not c.get_node("AnimationPlayer").is_playing():
				c.queue_free()
				culled_total += 1
		elif map_bounds != null and c.get("user") != null and c.has_node("Collision"):
			if not map_bounds.has_point(c.global_transform.origin):
				c.queue_free()
				culled_total += 1

func _collect_hits():
	# A bolt frees itself inside the physics tick that hits, before this idle callback
	# can see it. Its RayCast updates after the bolt's own _physics_process, so at idle
	# a bolt whose ray reports a collision will impact on the very next tick. Record it
	# here, once per bolt, with the shooter and the victim.
	for c in root.get_children():
		if c == current_scene:
			continue
		if c.get("user") == null or not c.has_node("Collision"):
			continue
		var id = c.get_instance_id()
		if seen_proj.has(id):
			continue
		var col = c.get_node("Collision")
		if not col.is_colliding():
			continue
		seen_proj[id] = true
		var victim = col.get_collider()
		var vname = null
		var hurtable = false
		if victim != null:
			vname = victim.name
			hurtable = victim.has_method("hurt")
		var uname = null
		var u = c.get("user")
		if u != null:
			uname = u.name
		hits.append({"user": uname, "victim": vname, "hurtable": hurtable,
				"tick": tick + 1, "point": _v(col.get_collision_point())})

func _state():
	var p = _player()
	var st = {"tick": tick, "game_t": game_t, "frames": frames_total, "root_children": root.get_child_count(), "culled": culled_total}
	if p == null:
		st["error"] = "no player"
		return st
	var head = p.get_node("Head")
	var cam = p.get_node("Head/Camera")
	var fwd = -head.global_transform.basis.z
	var inv = p.inventory
	var ammo = -1
	if inv.has("ammo_blaster"):
		ammo = int(inv["ammo_blaster"])
	st["player"] = {
		"pos": _v(p.global_transform.origin),
		"eye": _v(cam.global_transform.origin),
		"fwd": _v(fwd),
		"cam_angle": p.camera_angle,
		"vel": _v(p.actual_velocity),
		"health": p.health, "health_max": p.health_max,
		"alive": p.state_alive, "ammo": ammo,
		"fov": cam.fov, "on_floor": p.is_on_floor(),
		"blaster_ready": p.get_node("Head/Camera/WeaponHandle/Blaster").ready,
	}
	var space = p.get_world().direct_space_state
	var ens = []
	for e in _enemies():
		var eh = e.get_node("Head").global_transform.origin
		var r = space.intersect_ray(cam.global_transform.origin, eh, [p])
		var los = r.empty() or r["collider"] == e  # nothing between eye and head, or the enemy itself
		ens.append({"name": e.name, "pos": _v(e.global_transform.origin), "head": _v(eh),
				"health": e.health, "alive": e.state_alive, "los": los,
				"fwd": _v(e.get_node("Head").global_transform.basis.z)})
	st["enemies"] = ens
	var pk = []
	for k in _pickups(current_scene, []):
		pk.append({"name": k.name, "active": k.state_active, "pos": _v(k.global_transform.origin)})
	st["pickups"] = pk
	st["hits"] = hits
	return st

# ------------------------------------------------------------------ input
func _set_action(name, on):
	if on:
		Input.action_press(name)
	else:
		Input.action_release(name)

func _mouse_motion(dx, dy):
	if dx == 0 and dy == 0:
		return
	var ev = InputEventMouseMotion.new()
	ev.relative = Vector2(dx, dy)
	Input.parse_input_event(ev)

func _mouse_button(pressed):
	var ev = InputEventMouseButton.new()
	ev.button_index = BUTTON_LEFT
	ev.pressed = pressed
	_set_action("weapon_fire_primary", pressed)
	Input.parse_input_event(ev)

func _apply_hold():
	var mv = int(_g(cur, "move", 0))
	_set_action("move_forward", mv == 1)
	_set_action("move_backward", mv == 2)
	_set_action("move_left", mv == 3)
	_set_action("move_right", mv == 4)

func _per_tick_look():
	# spread the step's rotation evenly over its ticks (a rate, not a snap)
	var yaw = float(_g(cur, "yaw_deg", 0.0))      # + = left
	var pit = float(_g(cur, "pitch_deg", 0.0))    # + = up
	var dx = -yaw / MOUSE_SENS / STEP_TICKS
	var dy = -pit / MOUSE_SENS / STEP_TICKS
	_mouse_motion(dx, dy)

var fire_held = false

func _release_all():
	for a in ["move_forward", "move_backward", "move_left", "move_right", "move_jump",
			"move_crouch", "move_sprint", "weapon_fire_primary"]:
		Input.action_release(a)

# ------------------------------------------------------------------ commands
func _handle(line):
	var msg = parse_json(line)
	if typeof(msg) != TYPE_DICTIONARY:
		_send({"error": "bad json"})
		return false
	var cmd = _g(msg, "cmd", "")
	if cmd == "reset":
		_release_all()
		fire_held = false
		seed(int(_g(msg, "seed", 1)))
		_clear_root_extras()
		seen_proj = {}
		hits = []
		change_scene(main_scene)
		tick = 0
		ticks_left = SETTLE_TICKS
		phase = "settle"
		return true
	elif cmd == "step":
		cur = _g(msg, "action", {})
		hits = []
		_apply_hold()
		if int(_g(cur, "jump", 0)) == 1:
			Input.action_press("move_jump")
		var fire_now = int(_g(cur, "fire", 0)) == 1
		if fire_now and not fire_held:
			_mouse_button(true)      # press edge: the blaster fires once per press event
		elif (not fire_now) and fire_held:
			_mouse_button(false)     # release edge
		fire_held = fire_now
		_per_tick_look()
		ticks_left = STEP_TICKS
		phase = "step"
		return true
	elif cmd == "state":
		_send(_state())
		return false
	elif cmd == "screenshot":
		_draw_now()
		var img = root.get_texture().get_data()
		img.flip_y()
		var err = img.save_png(_g(msg, "path", "user://shot.png"))
		_send({"ok": err == OK, "err": err})
		return false
	elif cmd == "close":
		_release_all()
		quit()
		return true
	_send({"error": "unknown cmd " + str(cmd)})
	return false

func _draw_now():
	# with --disable-render-loop nothing is drawn unless asked; draw twice so the
	# returned texture holds the current frame
	if VisualServer.has_method("force_draw"):
		VisualServer.force_draw()
		VisualServer.force_draw()
	elif VisualServer.has_method("draw"):
		VisualServer.draw()
		VisualServer.draw()

func _wait_command():
	while true:
		var line = _read_line_blocking()
		if line == null:
			print("UFA hook: peer gone or idle timeout, quitting")
			quit()
			return
		if _handle(line):
			return

# ------------------------------------------------------------------ main loop
func _idle(delta):
	frames_total += 1
	if phase == "connect":
		if server.is_connection_available():
			peer = server.take_connection()
			if peer.has_method("set_no_delay"):
				peer.set_no_delay(true)
			phase = "wait"
			_send({"hello": "ufa_fps2_unfa", "godot": Engine.get_version_info()["string"]})
			_wait_command()
		elif OS.get_ticks_msec() > accept_deadline:
			print("UFA hook: nobody connected, quitting")
			quit()
		return false
	if phase == "settle":
		ticks_left -= 1
		if ticks_left <= 0:
			tick = 0
			game_t = 0.0
			hits = []
			seen_proj = {}
			if map_bounds == null and current_scene.has_node("Map"):
				_grow_bounds(current_scene.get_node("Map"))
				if map_bounds != null:
					map_bounds = map_bounds.grow(BOUNDS_MARGIN)
				print("UFA hook map bounds ", map_bounds)
			phase = "wait"
			var st = _state()
			st["reset"] = true
			_send(st)
			_wait_command()
		return false
	if phase == "step":
		tick += 1
		game_t += delta
		_collect_hits()
		_cull_leaks()
		ticks_left -= 1
		if ticks_left == STEP_TICKS - 1:
			Input.action_release("move_jump")
		if ticks_left <= 0:
			phase = "wait"
			_send(_state())
			_wait_command()
		else:
			_per_tick_look()
		return false
	return false

func _g(d, k, dflt):
	if typeof(d) == TYPE_DICTIONARY and d.has(k):
		return d[k]
	return dflt
