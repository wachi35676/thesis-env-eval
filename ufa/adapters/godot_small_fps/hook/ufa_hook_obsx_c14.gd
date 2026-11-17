extends "res://ufa_hook_obsx.gd"
# UFA contract 1.4 extension of the obsx variant (bug tools) for Godot Small FPS (R48774).
# Used ONLY when both the config "obsx" and the fix group contract_1_4 are on. It inherits every
# behaviour of ufa_hook_obsx.gd (and so of ufa_hook.gd) unchanged and only READS the player's
# CharacterBody3D.is_on_wall(). Nothing is written to the game.

func _state():
	var st = super._state()
	var p = _player()
	if p != null and st.has("player"):
		st["player"]["on_wall"] = p.is_on_wall()
	return st
