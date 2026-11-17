extends "res://ufa_hook.gd"
# UFA contract 1.4 extension for unfa FPS (R16276, Godot 3.0.6). Not part of the game.
# Used ONLY when the adapter's fix group contract_1_4 is on (ufa/adapters/fps2_unfa/c14.py),
# from a private copy of the game that also carries a byte copy of ufa_hook.gd at res://,
# never from the shared working copy. It inherits every behaviour of ufa_hook.gd unchanged
# (its own calls to _state() are self calls and reach this override) and only READS one
# more engine fact: the player's KinematicBody.is_on_wall(), the engine's own wall contact
# result of the last move_and_slide. Nothing is written to the game.
# No random number, no clock read, no node is added.
# Godot 3 syntax: the parent's function is called as ._state().

func _state():
	var st = ._state()
	var p = _player()
	if p != null and st.has("player"):
		st["player"]["on_wall"] = p.is_on_wall()
	return st
