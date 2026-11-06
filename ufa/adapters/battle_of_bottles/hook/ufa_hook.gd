extends Node
# UFA T1 hook for Battle of Bottles (Godot 3.4.4). Registered as an autoload in the
# WORKING COPY only (see apply.py). Completely inert unless the environment variable
# UFA_PORT is set: _ready returns before touching anything.
#
# Protocol: newline-delimited JSON over TCP; the hook listens on UFA_PORT.
#   {"cmd":"reset","seed":S}           -> loads the zombie map as host, returns raw obs
#   {"cmd":"step","action":{...}}      -> applies the action, runs 8 physics ticks, raw obs
#   {"cmd":"shot","path":"/linux/p.png"} -> renders 3 frames and saves the viewport
#   {"cmd":"close"}                    -> quits
# Lockstep: the game runs with --fixed-fps 60; the hook blocks inside its own
# _physics_process (process_priority -1000, so before Player) while it waits for a
# command, so game time advances only on command: 8 ticks = 133.3 ms per step.

const TICKS_PER_STEP = 8
const MAP_SCENE = "res://scenes/maps/Map3.tscn"
const IDLE_TIMEOUT_MS = 180000

var active = false
var server = null
var peer = null
var buf = ""
var state = "wait"
var ticks_done = 0
var tick = 0
var seed_val = 0
var load_frames = 0
var settle_ticks = 0
var settle_stable = 0
var settle_y = 0.0
var old_scene_id = 0
var jump_release = false
var shot_path = ""
var shot_frames = 0
var render_default = false
var enet_port = 0

var events = []
var prev_health = -1.0
var prev_ammo = -1
var prev_weapon = ""
var prev_dead = false
var zombie_hp = {}
var kills = 0
var deaths = 0
var shots = 0
var prev_wave = 0
var gt = 0.0          # legacy, unused: game time is read from the engine physics frame counter
var prev_fall = 0
var prev_y = 0.0
var look_dyaw = 0.0   # per-tick yaw (deg) of the current step's look, applied each stepped tick
var look_dpitch = 0.0
var fire_held = false   # last applied fire level (press only on 0->1, release on 1->0)
var gt_base_frame = 0 # physics frame counter at episode start; game_time = (frames - base) / tick rate
var last_cleared_wave = -1 # contract 1.3 pass: the game's current_wave at the last wave_cleared event


func _ready():
	var p = OS.get_environment("UFA_PORT")
	if p == "":
		return
	active = true
	pause_mode = Node.PAUSE_MODE_PROCESS
	process_priority = -1000
	enet_port = int(OS.get_environment("UFA_ENET_PORT"))
	render_default = OS.get_environment("UFA_RENDER") == "1"
	VisualServer.render_loop_enabled = render_default
	if OS.get_environment("UFA_NOSHARD") == "1":
		get_tree().connect("node_added", self, "_on_node_added")
	server = TCP_Server.new()
	var err = server.listen(int(p), "127.0.0.1")
	print("UFA hook listening on ", p, " err=", err)


func _on_node_added(n):
	# OPT-IN DIAGNOSTIC (config shards_collide=False; shipped default keeps collisions): shards of a killed zombie bottle are cosmetic rigid bodies
	if n is RigidBody and n.get_parent() != null and n.get_parent().get_script() != null 			and str(n.get_parent().get_script().resource_path).ends_with("broken.gd"):
		n.collision_layer = 0
		n.collision_mask = 0


func _player():
	var s = get_tree().current_scene
	if s == null or s.get_instance_id() == old_scene_id:
		return null
	if s.name != "Map" or not s.has_node("Player"):
		return null
	return s.get_node("Player")


func _ev(type, source, target, amount, detail):
	events.append({"type": type, "tick": tick + ticks_done, "source": source, "target": target,
		"amount": amount, "detail": detail})


func _physics_process(_delta):
	if not active:
		return
	if peer == null:
		if server.is_connection_available():
			peer = server.take_connection()
			peer.set_no_delay(true)
			state = "wait"
		else:
			return
	if state == "loading":
		load_frames += 1
		var p = _player()
		if p == null or load_frames < 3:
			return
		# Player._ready() calls randomize(); re-seed AFTER it, then re-pick the spawn
		# point with the seeded RNG so the episode start is a function of the seed.
		seed(seed_val)
		p.spawn()
		settle_ticks = 0
		settle_stable = 0
		settle_y = p.global_transform.origin.y
		state = "settling"
		return
	elif state == "settling":
		# Spawn points float up to about 4 m above the floor. Let the body land before
		# tick 0, so an episode starts from rest on the ground (no action is applied).
		var p = _player()
		var y = p.global_transform.origin.y
		settle_ticks += 1
		settle_stable = settle_stable + 1 if abs(y - settle_y) < 0.0005 else 0
		settle_y = y
		if settle_stable < 4 and settle_ticks < 150:
			return
		_rebase(p)
		_ev("round_start", null, "self", null, {"map": "zombie_map", "seed": seed_val})
		_send(_obs())
		state = "wait"
	elif state == "shot":
		shot_frames += 1
		if shot_frames < 4:
			return
		var img = get_viewport().get_texture().get_data()
		img.flip_y()
		var e = img.save_png(shot_path)
		VisualServer.render_loop_enabled = render_default
		_send({"shot": e == OK, "err": e, "w": img.get_width(), "h": img.get_height()})
		state = "wait"
	elif state == "stepping":
		_sample()
		_apply_look_tick()
		ticks_done += 1
		if jump_release:
			Input.action_release("movement_jump")
			jump_release = false
		if ticks_done < TICKS_PER_STEP:
			return
		tick += TICKS_PER_STEP
		ticks_done = 0
		_send(_obs())
		state = "wait"
	_wait_and_dispatch()


func _wait_and_dispatch():
	var t0 = OS.get_ticks_msec()
	while true:
		var line = _read_line()
		if line != null:
			var r = JSON.parse(line)
			if r.error != OK or typeof(r.result) != TYPE_DICTIONARY:
				_send({"error": "bad json"})
				continue
			var msg = r.result
			var c = str(msg.get("cmd", ""))
			if c == "step":
				if _player() == null:
					_send({"error": "no episode: send reset first"})
					continue
				_apply(msg.get("action", {}))
				state = "stepping"
				ticks_done = 0
				return
			elif c == "reset":
				_start_reset(int(msg.get("seed", 0)))
				return
			elif c == "shot":
				shot_path = str(msg.get("path", ""))
				VisualServer.render_loop_enabled = true
				shot_frames = 0
				state = "shot"
				return
			elif c == "ping":
				_send({"pong": true})
				continue
			elif c == "close":
				_quit()
				return
			else:
				_send({"error": "unknown cmd " + c})
				continue
		if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			_quit()
			return
		if OS.get_ticks_msec() - t0 > IDLE_TIMEOUT_MS:
			_quit()
			return
		OS.delay_usec(50)


func _quit():
	active = false
	_release_all()
	get_tree().quit()


func _read_line():
	var n = peer.get_available_bytes()
	if n > 0:
		var d = peer.get_data(n)
		if d[0] == OK:
			buf += d[1].get_string_from_utf8()
	var i = buf.find("\n")
	if i < 0:
		return null
	var line = buf.substr(0, i)
	buf = buf.substr(i + 1)
	return line


func _send(obj):
	peer.put_data((to_json(obj) + "\n").to_utf8())


func _start_reset(s):
	seed_val = s
	_release_all()
	# Host path as shipped (Multiplayer.host_game) minus the hardcoded port 25575 and
	# the LAN broadcast: an ENet server on a port from the adapter's own block.
	if get_tree().network_peer == null and enet_port > 0:
		var peer_enet = NetworkedMultiplayerENet.new()
		peer_enet.set_bind_ip("127.0.0.1")   # offline: no listener on other interfaces
		var err = peer_enet.create_server(enet_port, 4)
		if err == OK:
			get_tree().network_peer = peer_enet
	Multiplayer.my_info = {"name": Global.settings["username"], "customizations": Global.user_customization, "mods": []}
	Multiplayer.connected = true
	Multiplayer.is_server = true
	Multiplayer.is_zombie_master = true
	Multiplayer.is_bottle_master = true
	Multiplayer.current_map = "zombie_map"
	Multiplayer.dead = false
	Multiplayer.kills = 0
	Multiplayer.deaths = 0
	Multiplayer.spectator_camera = null
	Global.map = "zombie_map"
	Global.max_players = 4
	var cur = get_tree().current_scene
	old_scene_id = cur.get_instance_id() if cur != null else 0
	seed(s)
	get_tree().change_scene(MAP_SCENE)
	state = "loading"
	load_frames = 0


func _release_all():
	fire_held = false
	for a in ["movement_forward", "movement_backward", "movement_left", "movement_right",
			"shoot", "movement_jump", "zoom"]:
		Input.action_release(a)


func _set_action(a, on):
	if on:
		Input.action_press(a)
	else:
		Input.action_release(a)


func _apply(a):
	var p = _player()
	var mv = int(a.get("move", 0))
	_set_action("movement_forward", mv == 1)
	_set_action("movement_backward", mv == 2)
	_set_action("movement_left", mv == 3)
	_set_action("movement_right", mv == 4)
	look_dyaw = 0.0
	look_dpitch = 0.0
	var turn = int(a.get("turn", 0))
	var yd = 0.0
	if turn == 1:
		yd = 9.2
	elif turn == 2:
		yd = -9.2
	elif turn == 3:
		yd = 27.5
	elif turn == 4:
		yd = -27.5
	if yd != 0.0:
		# discrete turn verb: spread evenly over the step's ticks (R10), not one-tick snap
		look_dyaw = yd / TICKS_PER_STEP
	var lk = a.get("look", null)
	if typeof(lk) == TYPE_ARRAY and lk.size() == 2:
		# continuous look as a RATE: positive dyaw = left, positive dpitch = up, spread
		# evenly over the step's ticks (applied in _apply_look_tick, never in one tick)
		look_dyaw += float(lk[0]) / TICKS_PER_STEP
		look_dpitch += float(lk[1]) / TICKS_PER_STEP
	var pitch = int(a.get("pitch", 0))
	if pitch != 0:
		# discrete pitch verb: +up as in look, spread over the step's ticks; the per tick
		# clamp in _apply_look_tick matches Player._input's +-80.
		look_dpitch += (9.2 if pitch == 1 else -9.2) / TICKS_PER_STEP
	# fire as shipped input: press on 0->1, hold while 1, release on 1->0. Semi automatic
	# guns (shotgun, sniper) need a release between shots, signalled via
	# extra.fire_needs_release; the machinegun fires again from its cooldown timer while held.
	var want_fire = int(a.get("fire", 0)) == 1
	if want_fire and not fire_held:
		Input.action_press("shoot")
	elif fire_held and not want_fire:
		Input.action_release("shoot")
	fire_held = want_fire
	if int(a.get("jump", 0)) == 1:
		Input.action_press("movement_jump")
		jump_release = true
	if int(a.get("reload", 0)) == 1 and not p.is_spectating and not p.reloading:
		p.reload()
	if int(a.get("next_weapon", 0)) == 1 and not p.weapon_index_changed:
		p.current_weapon_index = (p.current_weapon_index + 1) % p.guns.size()
		p.weapon_index_changed = true


func _apply_look_tick():
	var p = _player()
	if p == null or (look_dyaw == 0.0 and look_dpitch == 0.0):
		return
	if look_dyaw != 0.0:
		p.rotate_y(deg2rad(look_dyaw))
	if look_dpitch != 0.0:
		# camera is mounted rotated 180 deg, so a NEGATIVE rotate_x tilts the view up
		p.rotation_helper.rotate_x(deg2rad(-look_dpitch))
		var cr = p.rotation_helper.rotation_degrees
		cr.x = clamp(cr.x, -80, 80)
		p.rotation_helper.rotation_degrees = cr


func _zombies():
	var s = get_tree().current_scene
	if s == null or not s.has_node("Navigation/Zombies"):
		return []
	return s.get_node("Navigation/Zombies").get_children()


func _rebase(p):
	gt_base_frame = Engine.get_physics_frames()
	gt = 0.0
	prev_fall = p.fall_damage
	prev_y = p.global_transform.origin.y
	tick = 0
	ticks_done = 0
	events = []
	kills = 0
	deaths = 0
	shots = 0
	prev_health = p.health
	prev_ammo = p.ammo
	prev_weapon = p.current_weapon
	prev_dead = Multiplayer.dead
	prev_wave = get_tree().current_scene.current_wave
	zombie_hp = {}
	last_cleared_wave = -1
	for z in _zombies():
		zombie_hp[z.id] = z.health


# Called once per physics tick while stepping (at the START of the next tick, so it
# sees the complete result of the previous one). All events are derived from
# authoritative counters: player health, ammo, the dead flag and each zombie's health.
func _sample():
	var p = _player()
	if p == null:
		return
	if p.current_weapon == prev_weapon and p.ammo < prev_ammo:
		for _i in range(prev_ammo - p.ammo):
			shots += 1
			_ev("weapon_fired", "self", null, null, {"weapon": p.current_weapon})
	prev_ammo = p.ammo
	prev_weapon = p.current_weapon
	var h = float(p.health)
	if prev_health >= 0.0 and h < prev_health - 0.001 and not prev_dead:
		# cause: a fall hazard (Player.fall_damage is applied by process_movement and then
		# zeroed) is marked; everything else on this map is a zombie melee hit.
		var cause = "hazard:fall" if prev_fall != 0 and p.fall_damage == 0 else "zombie"
		_ev("damage_taken", null, "self", prev_health - h, {"cause": cause})
	if Multiplayer.dead and not prev_dead:
		deaths += 1
		var dcause = "hazard:void" if prev_y < -9.0 else ("hazard:fall" if prev_fall != 0 and p.fall_damage == 0 else "zombie")
		_ev("death", null, "self", null, {"cause": dcause, "pos": [p.global_transform.origin.x, p.global_transform.origin.y, p.global_transform.origin.z]})
	if prev_dead and not Multiplayer.dead:
		_ev("respawn", "self", null, null, null)
	prev_dead = Multiplayer.dead
	prev_health = h
	prev_fall = p.fall_damage
	prev_y = p.global_transform.origin.y
	var wave = get_tree().current_scene.current_wave
	if wave != prev_wave:
		_ev("objective", null, null, null, {"wave_started": prev_wave})
		prev_wave = wave
	var seen = {}
	var kills_before = kills
	for z in _zombies():
		if z.is_queued_for_deletion():
			continue
		seen[z.id] = true
		if zombie_hp.has(z.id):
			var d = float(zombie_hp[z.id]) - float(z.health)
			if d > 0.0:
				_ev("hit", "self", "z" + str(z.id), d, null)
				_ev("damage_dealt", "self", "z" + str(z.id), d, null)
				if z.health <= 0:
					kills += 1
					_ev("kill", "self", "z" + str(z.id), null, null)
		zombie_hp[z.id] = z.health
	for zid in zombie_hp.keys():
		if not seen.has(zid):
			var last = float(zombie_hp[zid])
			if last > 0.0:
				# vanished between samples while alive: it was killed within this tick
				_ev("hit", "self", "z" + str(zid), last, {"inferred": true})
				_ev("damage_dealt", "self", "z" + str(zid), last, {"inferred": true})
				kills += 1
				_ev("kill", "self", "z" + str(zid), null, null)
			zombie_hp.erase(zid)
	# Contract 1.3 pass (observation only): the agent's kill that leaves the running wave with no
	# live zombie and an empty spawn queue completes that wave. Only the agent damages zombies on
	# this map (Gun.shoot is the only caller of bullet_hit), so the completion is the agent's.
	if kills > kills_before:
		var live = 0
		for z in _zombies():
			if not z.is_queued_for_deletion() and z.health > 0:
				live += 1
		var sc = get_tree().current_scene
		if live == 0 and sc.zombie_queue.size() == 0 and sc.current_wave >= 2 and sc.current_wave != last_cleared_wave:
			last_cleared_wave = sc.current_wave
			_ev("objective", "self", null, null, {"kind": "wave_cleared", "wave": sc.current_wave - 1})


func _v(v):
	return [v.x, v.y, v.z]


func _obs():
	var p = _player()
	var s = get_tree().current_scene
	var cam = p.camera
	var eye = cam.global_transform.origin
	var fwd = -cam.global_transform.basis.z
	var space = p.get_world().direct_space_state
	var zs = []
	for z in _zombies():
		if z.is_queued_for_deletion():
			continue
		var zp = z.global_transform.origin
		var los = false
		var hit = space.intersect_ray(eye, zp, [p])
		if hit.empty() or hit.collider == z:
			los = true
		zs.append({"id": z.id, "pos": _v(zp), "hp": z.health, "los": los,
			"target_self": z.target == p})
	var ev = events
	events = []
	return {
		"tick": tick, "pos": _v(p.global_transform.origin), "eye": _v(eye), "fwd": _v(fwd),
		"vel": _v(p.vel), "hp": float(p.health), "hp_max": float(p.MAX_HEALTH),
		"weapon": p.current_weapon, "ammo": int(p.ammo), "mag_max": int(p.default_ammo),
		"dead": Multiplayer.dead, "spectating": p.is_spectating, "reloading": p.reloading,
		"zooming": p.zooming, "fov": cam.fov, "on_floor": p.is_on_floor(),
		"zombies": zs, "wave": s.current_wave if "current_wave" in s else null,
		"queued": s.zombie_queue.size() if "zombie_queue" in s else null,
		"events": ev, "kills": kills, "deaths": deaths, "shots": shots,
		"phys_frame": Engine.get_physics_frames(),
		"gt": float(Engine.get_physics_frames() - gt_base_frame) / float(Engine.iterations_per_second),
		"fire_needs_release": not p.guns[p.current_weapon][4],
		"eye_h": eye.y - p.global_transform.origin.y, "tscale": Engine.time_scale
	}
