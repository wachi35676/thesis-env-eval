extends "res://ufa_hook.gd"
# UFA observation extension for the bug rollout of 2026-11-08 (Godot Small FPS, R48774).
# Not part of the game. Used only when the adapter config "obsx" is true, which only the
# bug tools set (ufa/adapters/godot_small_fps/bugs). It inherits every behaviour of
# ufa_hook.gd unchanged and only READS game state in addition:
#
#   * per physics tick, the robots' own dart record (Robot._last_dart, which the game sets
#     at every dart, Robot.gd line 38) and the player's health, sampled at two points of
#     each tick: on SceneTree.physics_frame (after the physics server's queries, so after
#     any HealthPack heal of the tick, and before any node's _physics_process) and in this
#     main loop's _process (after every node's _physics_process of the tick, so after any
#     dart). The health change between the two points of one tick is therefore darts only,
#     and the change between the end of one tick and the start of the next is heals only
#     (HealthPack._on_body_entered runs in the query flush; Robot._physics_process is the
#     only caller of Player.hurt).
#   * per robot, whether it is tipped past the game's own defeat test (Robot.gd line 51,
#     the same expression evaluated here), its two tilt angles and its _defeated flag;
#   * the controller's ground flag, noclip flag and the body's collision shape flag;
#   * whether this step pressed the fire action (a press edge, as ufa_hook.gd delivers it).
#
# Nothing is written to the game. No random number, no clock read, no node is added.

var ux_darts = []          # [{"tick", "robots": [names], "hp_before", "hp_after"}]
var ux_heals = []          # [{"tick", "delta"}] health change in a heal window, nonzero only
var ux_press = false
var ux_multi = 0           # physics frames that ran without a _process between them
var ux_pending = false
var ux_hp_ref = null       # health at the end of the last closed tick (or at the last state)
var ux_hp_tick = null      # health at the physics_frame point of the open tick
var ux_last = {}           # robot name -> _last_dart at the physics_frame point

func _ux_clear():
	ux_darts = []
	ux_heals = []
	ux_press = false
	ux_multi = 0

func _handle(line):
	var was_held = fire_held
	var r = super(line)
	if phase == "step" and ticks_left == STEP_TICKS:
		_ux_clear()
		ux_press = fire_held and not was_held
	elif phase == "settle":
		_ux_clear()
		ux_pending = false
		ux_hp_ref = null
	return r

func _on_physics_frame():
	super()
	if phase != "step":
		return
	var p = _player()
	if p == null:
		return
	if ux_pending:
		ux_multi += 1
	var hp = p.health
	if ux_hp_ref != null and hp != ux_hp_ref:
		ux_heals.append({"tick": tick, "delta": hp - ux_hp_ref})
	ux_hp_tick = hp
	ux_last = {}
	for r in _group_children("TheMap/Props/Robots"):
		ux_last[str(r.name)] = r.get("_last_dart")
	ux_pending = true

func _ux_close_tick():
	var p = _player()
	if p == null:
		ux_pending = false
		return
	var hp = p.health
	var who = []
	for r in _group_children("TheMap/Props/Robots"):
		var n = str(r.name)
		if ux_last.has(n) and r.get("_last_dart") != ux_last[n]:
			who.append(n)
	if who.size() > 0 or hp != ux_hp_tick:
		ux_darts.append({"tick": tick, "robots": who, "hp_before": ux_hp_tick, "hp_after": hp})
	ux_hp_ref = hp
	ux_pending = false

func _process(delta):
	if phase == "step" and ux_pending:
		_ux_close_tick()
	return super(delta)

func _state():
	var st = super()
	var p = _player()
	if p == null:
		return st
	var tilt = {}
	var lim = deg_to_rad(40)
	for r in _group_children("TheMap/Props/Robots"):
		var rot = r.rotation
		tilt[str(r.name)] = {"tipped": abs(rot.x) > lim or abs(rot.z) > lim,
			"x_deg": rad_to_deg(rot.x), "z_deg": rad_to_deg(rot.z), "defeated": r.get("_defeated")}
	var ctrl = p.get_node("Controller")
	st["ufa_x"] = {"darts": ux_darts, "heals": ux_heals, "press": ux_press, "multi": ux_multi,
		"tilt": tilt, "touching_ground": ctrl.get("touching_ground"), "noclip": ctrl.get("noclip"),
		"shape_disabled": p.get_node("CollisionShape3D").disabled, "on_floor": p.is_on_floor(),
		"paused": p.paused}
	ux_hp_ref = p.health
	return st
