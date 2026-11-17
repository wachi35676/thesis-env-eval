extends "res://ufa_hook.gd"
# UFA contract 1.4 extension for Battle of Bottles (R63380, Godot 3.4.4). Not part of the game.
# Used ONLY when the adapter's fix group contract_1_4 is on (ufa/adapters/battle_of_bottles/c14.py),
# from a private copy of the game whose project.godot names THIS file as the UfaHook autoload,
# never from the shared working copy. It inherits every behaviour of ufa_hook.gd unchanged (its
# own calls to _obs() are self calls and reach this override) and only READS two more facts:
#   on_wall       the player's KinematicBody.is_on_wall(), the engine's own wall contact result
#                 of the last move_and_slide (Player.gd process_movement)
#   wave_timer_s  Map3's WaveCooldown Timer.time_left, the seconds the game holds before it
#                 queues the next wave (Map3.gd _on_WaveCooldown_timeout), null while stopped
# Nothing is written to the game. No random number, no clock read, no node is added.
# Godot 3 syntax: the parent's function is called as ._obs().

func _obs():
	var o = ._obs()
	var p = _player()
	if p != null:
		o["on_wall"] = p.is_on_wall()
	var wt = null
	var s = get_tree().current_scene
	if s != null and s.has_node("WaveCooldown"):
		var tm = s.get_node("WaveCooldown")
		if not tm.is_stopped():
			wt = tm.time_left
	o["wave_timer_s"] = wt
	return o
