extends "res://ufa_hook.gd"
# UFA contract 1.4 extension for Godot Small FPS (R48774). Not part of the game.
# Used ONLY when the adapter's fix group contract_1_4 is on (ufa/adapters/godot_small_fps/c14.py),
# from a private copy of the game, never from the shared working copy. It inherits every behaviour
# of ufa_hook.gd unchanged and only READS one more engine fact: the player's
# CharacterBody3D.is_on_wall(), the engine's own wall contact result of the last move_and_slide.
# Nothing is written to the game. No random number, no clock read, no node is added.

func _state():
	var st = super._state()
	var p = _player()
	if p != null and st.has("player"):
		st["player"]["on_wall"] = p.is_on_wall()
	return st
