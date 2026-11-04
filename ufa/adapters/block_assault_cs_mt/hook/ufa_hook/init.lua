--[[
UFA T1 hook for block_assault (CS:MT) on Luanti 5.18.

Runs inside the dedicated server as a world mod of the WORKING COPY only.
It adds no gameplay: it observes authoritative server state through the
game's own callbacks and globals, and it relays the agent's inputs.

Channel: newline-delimited JSON over TCP (luasocket from the insecure
environment, so the server config must list this mod in
secure.trusted_mods). One client (the Python adapter) at a time.

Inputs:
  * look (yaw, pitch): set on the server with set_look_horizontal/vertical,
    which the client applies (authoritative camera);
  * keys and mouse buttons (move, jump, sneak, dig fire, aux1 reload, number
    keys next_weapon): written to a persistent `xdotool -` pipe on the
    client's own Xvfb display, because Luanti computes player movement on the
    CLIENT and the server API cannot set player controls.
    Right click is NOT reload in this game: it toggles the scope (narrower
    fov, half speed). The action contract has no scope field, so it is unused.

Step: the reply to a "step" comes after STEP_S (133.3 ms) of SERVER game
time (summed globalstep dtime) has passed since the action was applied.
]]

local ie = core.request_insecure_environment()
if not ie then
	error("[ufa_hook] needs `secure.trusted_mods = ufa_hook` in the server config")
end
-- socket.lua itself calls the global require("socket.core"), which mod security
-- disables; swap the insecure require in only while luasocket loads.
local socket
do
	local old_require = require
	rawset(_G, "require", ie.require)
	local ok, mod = pcall(ie.require, "socket")
	rawset(_G, "require", old_require)
	if not ok then error(mod) end
	socket = mod
end

local PORT = tonumber(core.settings:get("ufa_port") or "40201")
local DISPLAY = core.settings:get("ufa_display") or ":310"
local AGENT = core.settings:get("ufa_agent") or "agent"
local CLIENT_FOV = tonumber(core.settings:get("ufa_client_fov") or "72")
local STEP_S = 1 / 7.5
local AUTO_RESPAWN = core.settings:get_bool("ufa_auto_respawn", true)

local srv = assert(socket.bind("127.0.0.1", PORT))
srv:settimeout(0)
core.log("action", "[ufa_hook] listening on 127.0.0.1:" .. PORT .. " display " .. DISPLAY)

local client, pend = nil, ""

-- xdotool pipe ------------------------------------------------------------
local xdo = nil
local function xdo_send(lines)
	if #lines == 0 then return end
	if not xdo then
		xdo = ie.io.popen("env DISPLAY=" .. DISPLAY .. " xdotool - >/dev/null 2>&1", "w")
	end
	if xdo then
		xdo:write(table.concat(lines, "\n") .. "\n")
		xdo:flush()
	end
end

-- episode state -------------------------------------------------------------
local ep = {tick = 0, t = 0.0, events = {}, active = false}
local pending = nil          -- {t = game time at which the step's reply is due}
local grid_t = 0.0           -- control grid, in game time
local last_dtime = 0.0
local held = {}              -- key name -> true while held through xdotool
local fire_held = false
local last_bot = {}          -- bot name -> last known canonical pos
local hp_last = nil          -- agent hp at the previous state build
local hp_seen = 0            -- damage already reported by a callback since then
local alive_last = nil
local death_seen, respawn_seen = false, false
local respawn_wait = 0
local alloc_timer = 0
local clock = 0.0            -- server game time since load, never reset
local last_spawn = -10.0     -- game time of the last teleport the game owes the body
local look_cmd = nil         -- {yaw, pitch, til}: look we set, until the client has echoed it
local reload_til = nil       -- game time at which the held reload key is released
local look_rate = nil        -- {dy, dp, ry, rp} rad: continuous look being spread over the step's ticks
-- engine game clock: core.get_gametime() is the engine's own m_game_time, whole seconds.
-- The sub-second part mirrors the engine's fraction counter from the same dtime the
-- engine adds (ServerEnvironment::step) and is re-synced on every whole-second change.
local gt_prev = nil
local gt_frac = 0.0
local function engine_time() return (gt_prev or 0) + gt_frac end
local ep_t0 = 0.0            -- engine_time() at episode reset

-- Dialogs for the agent's client are not displayed. An open formspec captures the
-- client's keyboard and mouse and clears its held keys, so the agent's actions would
-- silently stop reaching the body. MAPS:VOTE is re-sent through the vote, which the
-- periodic close in housekeeping cannot keep up with. Only the display is dropped:
-- the vote and every other server side rule run as shipped, and a bot-only vote ends
-- as it would with a player who did not vote. Text (shop, menus) needs right click on
-- world objects, which the action contract never sends.
local forms_dropped = 0
local show_formspec_orig = core.show_formspec
core.show_formspec = function(name, formname, formspec)
	if name == AGENT and formspec ~= "" then
		forms_dropped = forms_dropped + 1
		return
	end
	return show_formspec_orig(name, formname, formspec)
end

local function r4(x) return math.floor(x * 10000 + 0.5) / 10000 end
local function cpos(p) return {r4(p.x), r4(p.z), r4(p.y)} end   -- Luanti y-up -> canonical z-up
local function wrap(a)
	a = math.fmod(a, 360)
	if a <= -180 then a = a + 360 elseif a > 180 then a = a - 360 end
	return a
end

local function push(ev_type, source, target, amount, detail)
	if not ep.active then return end
	-- contract: the agent is always "self" in source and target
	if source == AGENT then source = "self" end
	if target == AGENT then target = "self" end
	table.insert(ep.events, {type = ev_type, tick = ep.tick, source = source or core.null,
		target = target or core.null, amount = amount or core.null, detail = detail or core.null})
end

local function agent_obj() return core.get_player_by_name(AGENT) end

local function obj_id(o)
	if not o then return nil end
	if o:is_player() then return o:get_player_name() end
	local le = o:get_luaentity()
	if le and le.bot_name then return le.bot_name end
	if le and le.name then return le.name end
	return "object"
end

local function is_agent(o) return o and o:is_player() and o:get_player_name() == AGENT end

local function agent_team()
	if bs and bs.player_team then return bs.player_team[AGENT] end
	return nil
end

local function agent_playing()
	if not bs then return true end
	return bs.is_playing[AGENT] == true and bs.spectator[AGENT] ~= true
end

-- friendly fire is on in this game, so a hit or kill must say whose side it hit
local function side_of(bot_name)
	local d = bots and bots.data and bots.data[bot_name]
	local team = agent_team()
	if d and d.team and team then
		return d.team == team and "bot_teammate" or "bot_enemy"
	end
	return "bot"
end

-- observation hooks (pure observers; they change nothing) -------------------
if BotsCallbacks then
	BotsCallbacks.RegisterOnHurtBot(function(self, puncher, damage)
		if is_agent(puncher) then
			local d = side_of(self.bot_name)
			push("hit", AGENT, self.bot_name, nil, d)
			push("damage_dealt", AGENT, self.bot_name, damage, d)
		end
	end)
	BotsCallbacks.RegisterOnKillBot(function(self, killer)
		if is_agent(killer) then
			push("kill", AGENT, self.bot_name, nil, side_of(self.bot_name))
		end
	end)
end

if bs_match then
	bs_match.register_OnMatchStart(function()
		-- bs_match_core's to_use_two respawns every player 0.5 s after this callback
		last_spawn = clock + 0.5
		push("round_start", nil, nil, nil, "match_start")
	end)
	bs_match.register_OnEndMatch(function(winner) push("round_end", nil, nil, nil, winner) end)
	bs_match.register_OnNewMatches(function() push("level_change", nil, nil, nil,
		maps and maps.current_map and maps.current_map.name or nil) end)
end

-- weapon fired: wrap the global projectile launcher (pass-through)
if rawget(_G, "rangedweapons_launch_projectile") then
	local orig = rangedweapons_launch_projectile
	rangedweapons_launch_projectile = function(player, ...)
		if is_agent(player) then
			push("weapon_fired", AGENT, nil, nil, player:get_wielded_item():get_name())
		end
		return orig(player, ...)
	end
end

core.register_on_player_hpchange(function(player, hp_change, reason)
	if player:get_player_name() ~= AGENT then return end
	if hp_change < 0 then
		hp_seen = hp_seen - hp_change
		local src = reason and reason.object and obj_id(reason.object) or (reason and reason.type) or nil
		push("damage_taken", src, AGENT, -hp_change, reason and reason.type or nil)
	end
end, false)

core.register_on_punchplayer(function(victim, hitter, tflp, caps, dir, damage)
	if is_agent(hitter) and victim:get_player_name() ~= AGENT then
		push("hit", AGENT, victim:get_player_name(), nil, "player")
		push("damage_dealt", AGENT, victim:get_player_name(), damage, "player")
	end
end)

core.register_on_dieplayer(function(player, reason)
	local name = player:get_player_name()
	if name == AGENT then
		death_seen = true
		push("death", reason and reason.object and obj_id(reason.object) or nil, AGENT, nil,
			reason and reason.type or nil)
	elseif reason and is_agent(reason.object) then
		push("kill", AGENT, name, nil, "player")
	end
end)

core.register_on_respawnplayer(function(player)
	if player:get_player_name() == AGENT then
		respawn_seen = true
		push("respawn", nil, AGENT, nil, "respawn")
	end
end)

if core.register_on_item_pickup then
	core.register_on_item_pickup(function(itemstack, picker)
		if is_agent(picker) then push("pickup", AGENT, itemstack:get_name(), itemstack:get_count(), nil) end
	end)
end

-- state ----------------------------------------------------------------------
local function weapon_ammo(player)
	local item = player:get_wielded_item():get_name()
	local mag, reserve = nil, nil
	if Shop and Shop.IdentifyWeapon and rangedweapons and rangedweapons.bullets then
		local w = Shop.IdentifyWeapon(item)
		if w and w.type and rangedweapons.bullets[w.type] then
			local b = rangedweapons.bullets[w.type][AGENT]
			if type(b) == "number" and b < 1e9 then mag = math.floor(b) end
			local an = rangedweapons.ammo_names[w.type] and rangedweapons.ammo_names[w.type][AGENT]
			if type(an) == "string" and an ~= "" then
				local inv = player:get_inventory()
				local n = 0
				for i = 1, inv:get_size("main") do
					local st = inv:get_stack("main", i)
					if st:get_name() == an then n = n + st:get_count() end
				end
				reserve = n
			end
		end
	end
	return item, mag, reserve
end

-- `x and y or null` loses a false value, so these two are spelled out. A nil here
-- is an omitted JSON key, which the adapter turns back into an explicit null.
local function hostile_of(team, other)
	if team == nil or other == nil then return nil end
	return other ~= team
end
local function los_of(eye, opos)
	if not eye then return nil end
	return (core.line_of_sight(eye, vector.offset(opos, 0, 1.5, 0)))
end

local function build_state()
	local p = agent_obj()
	local s = {pos = {0, 0, 0}, yaw_deg = 0, pitch_deg = 0, vel = core.null, hp = 0,
		hp_max = core.null, armor = core.null, weapon = core.null, ammo_mag = core.null,
		ammo_reserve = core.null, alive = false, crouched = core.null, fov_deg = CLIENT_FOV}
	local eye = nil
	local team = agent_team()
	if p then
		local pos = p:get_pos()
		local props = p:get_properties()
		eye = vector.offset(pos, 0, props.eye_height or 1.47, 0)
		s.pos = cpos(pos)
		-- a position packet the client sent before it saw our look can overwrite the
		-- server's copy for a tick; until it echoes, the commanded look is the truth
		local lh, lv = p:get_look_horizontal(), p:get_look_vertical()
		if look_cmd and clock < look_cmd.til then lh, lv = look_cmd.yaw, look_cmd.pitch end
		s.yaw_deg = r4(wrap(math.deg(lh) + 90))
		s.pitch_deg = r4(-math.deg(lv))
		local v = p:get_velocity()
		s.vel = v and cpos(v) or core.null
		s.hp = p:get_hp()
		s.hp_max = props.hp_max or 20
		if PlayerArmor and PlayerArmor.HeadHPDifference and PlayerArmor.HeadHPDifference[AGENT] then
			s.armor = ((PlayerArmor.HeadHPDifference[AGENT] or 0) + (PlayerArmor.DifferenceOfHP[AGENT] or 0)) * 5
		end
		local item, mag, reserve = weapon_ammo(p)
		if item ~= "" then s.weapon = item end
		s.ammo_mag = mag == nil and core.null or mag
		s.ammo_reserve = reserve == nil and core.null or reserve
		s.alive = p:get_hp() > 0 and agent_playing()
		s.crouched = p:get_player_control().sneak == true
		local f, mult = p:get_fov()
		if f and f > 0 then s.fov_deg = mult and f * CLIENT_FOV or f end
	end
	-- The game can take a lethal hit without an engine death: it moves the body to
	-- spectator or a respawn delay, so on_dieplayer and on_respawnplayer may not run.
	-- Authoritative hp and alive are diffed here and report only what callbacks missed.
	if p then
		if hp_last ~= nil and s.hp < hp_last and (hp_last - s.hp) > hp_seen then
			push("damage_taken", nil, AGENT, hp_last - s.hp - hp_seen, "derived")
		end
		if alive_last == true and not s.alive and not death_seen then
			push("death", nil, AGENT, nil, "derived")
		elseif alive_last == false and s.alive and not respawn_seen then
			push("respawn", nil, AGENT, nil, "derived")
		end
		hp_last, alive_last = s.hp, s.alive
		hp_seen, death_seen, respawn_seen = 0, false, false
	end
	local actors = {}
	local bot_box = nil          -- measured collision box {ymin, ymax} of a live bot (target_height check)
	if bots and bots.data then
		local names = {}
		for name in pairs(bots.data) do table.insert(names, name) end
		table.sort(names)
		for _, name in ipairs(names) do
			local d = bots.data[name]
			local o = d.object
			local opos = o and o:get_pos()
			local hp, alive, los = core.null, false, core.null
			if opos then
				last_bot[name] = cpos(opos)
				hp = o:get_hp()
				alive = (d.state == "alive") and hp > 0
				los = los_of(eye, opos)
				if not bot_box then
					local cb = o:get_properties().collisionbox
					if cb then bot_box = {r4(cb[2]), r4(cb[5])} end
				end
			end
			if last_bot[name] then
				table.insert(actors, {id = name, kind = "bot", team = d.team or core.null,
					pos = last_bot[name], hp = hp, alive = alive,
					hostile = hostile_of(team, d.team),
					los = los})
			end
		end
	end
	for _, op in ipairs(core.get_connected_players()) do
		local n = op:get_player_name()
		if n ~= AGENT then
			local opos = op:get_pos()
			local ot = bs and bs.player_team and bs.player_team[n]
			table.insert(actors, {id = n, kind = "player", team = ot or core.null, pos = cpos(opos),
				hp = op:get_hp(), alive = op:get_hp() > 0,
				hostile = hostile_of(team, ot),
				los = los_of(eye, opos)})
		end
	end
	local pk = rawget(_G, "PlayerKills") and PlayerKills[AGENT]
	local eye_now = core.null
	if p then
		-- the engine has no sneak eye offset (LocalPlayer::getEyeOffset is m_eye_height),
		-- so this moves only if the game changes the property or the offset
		local off = p:get_eye_offset()
		eye_now = r4((p:get_properties().eye_height or 1.47) + (off and off.y or 0) / 10)
	end
	local needs_release = core.null
	if p then
		-- shipped input: guns with automatic_gun > 0 fire every tick while LMB is held
		-- (bs_rangedweapons/cooldown_stuff.lua); every other wielded item (semi-automatic
		-- guns, grenades, knife) acts through on_use, which the client sends once per press
		local def = p:get_wielded_item():get_definition() or {}
		local gc = def.RW_gun_capabilities or def.RW_powergun_capabilities
		needs_release = not (gc and type(gc.automatic_gun) == "number" and gc.automatic_gun > 0)
	end
	local extra = {
		eye_height_now = eye_now,
		fire_needs_release = needs_release,
		forms_dropped = forms_dropped,
		team = team or core.null,
		spectator = bs and bs.spectator and bs.spectator[AGENT] == true or false,
		playing = agent_playing(),
		match_started = bs_match and bs_match.match_is_started or false,
		rounds_left = bs_match and bs_match.current_rounds or core.null,
		map = maps and maps.current_map and maps.current_map.name or core.null,
		kills = pk and pk.kills or core.null,
		deaths = pk and pk.deaths or core.null,
		connected = p ~= nil,
		units = "node=1m",
		server_dtime = r4(last_dtime),
		engine_gametime_s = gt_prev or core.null,
		hook_dtime_sum_s = r4(ep.t),
		bot_box_y = bot_box or core.null,
	}
	local evs = ep.events
	ep.events = {}
	return {
		tick = ep.tick, game_time_s = r4(engine_time() - ep_t0),
		self = s, actors = actors, events = evs,
		episode = {done = (p == nil), reason = (p == nil) and "agent_disconnected" or core.null},
		extra = extra,
	}
end

-- hotbar ---------------------------------------------------------------------
-- The hotbar holds ammo stacks and empties too, and an agent parked on one can never
-- fire. next_weapon therefore means what it means in the game's own HUD: the next slot
-- holding a weapon. Selection stays client side, by the slot's number key. Wheel clicks
-- are not used: the client reads one wheel step per frame, so a burst of them collapses
-- and the selection lands on the wrong slot.
local wield_target, wield_deadline = nil, 0

local function is_weapon(stack)
	if stack:is_empty() then return false end
	local name = stack:get_name()
	if Shop and Shop.IdentifyWeapon and Shop.IdentifyWeapon(name) then return true end
	local def = stack:get_definition()
	return def ~= nil and (def.RW_gun_capabilities ~= nil or def.type == "tool")
end

local function weapon_slots(p)
	local inv, out = p:get_inventory(), {}
	local n = math.min(p:hud_get_hotbar_itemcount(), inv:get_size("main"), 9)
	for i = 1, n do
		if is_weapon(inv:get_stack("main", i)) then table.insert(out, i) end
	end
	return out, n
end

local function select_slot(p, slot)
	if slot == p:get_wield_index() then return {} end
	wield_target, wield_deadline = slot, ep.t + 0.6
	return {"key " .. slot}
end

local function next_weapon_lines(p)
	if wield_target and p:get_wield_index() ~= wield_target and ep.t < wield_deadline then
		return {}      -- the previous selection has not reached the server yet
	end
	wield_target = nil
	local slots = weapon_slots(p)
	if #slots == 0 then return {} end
	local cur = p:get_wield_index()
	for _, s in ipairs(slots) do
		if s > cur then return select_slot(p, s) end
	end
	return select_slot(p, slots[1])
end

local function first_weapon_lines(p)
	local slots = weapon_slots(p)
	if #slots == 0 then return {} end
	return select_slot(p, slots[1])
end

-- input ----------------------------------------------------------------------
local MOVE_KEYS = {[1] = "w", [2] = "s", [3] = "a", [4] = "d"}
local TURN = {[0] = 0, [1] = 9.2, [2] = -9.2, [3] = 27.5, [4] = -27.5}
local PITCH = {[0] = 0, [1] = 9.2, [2] = -9.2}
local RELOAD_HOLD_S = 0.35

local function apply_look_tick(p, frac)
	-- spread the commanded look over the step: each tick adds its share of the step's
	-- rotation (ruling R10: never the whole step in one tick)
	if not look_rate or not p or not agent_playing() then look_rate = nil return end
	local dy, dp
	if frac >= 1 then
		dy, dp = look_rate.ry, look_rate.rp
	else
		dy, dp = look_rate.dy * frac, look_rate.dp * frac
		if math.abs(dy) > math.abs(look_rate.ry) then dy = look_rate.ry end
		if math.abs(dp) > math.abs(look_rate.rp) then dp = look_rate.rp end
	end
	look_rate.ry, look_rate.rp = look_rate.ry - dy, look_rate.rp - dp
	local live = look_cmd and clock < look_cmd.til
	local yaw = (live and look_cmd.yaw or p:get_look_horizontal()) + dy
	local v = (live and look_cmd.pitch or p:get_look_vertical()) - dp
	local lim = math.rad(89.5)
	if v > lim then v = lim elseif v < -lim then v = -lim end
	p:set_look_horizontal(yaw)
	p:set_look_vertical(v)
	look_cmd = {yaw = yaw, pitch = v, til = clock + 0.3}
	if look_rate.ry == 0 and look_rate.rp == 0 then look_rate = nil end
end

local function release_all()
	local lines = {}
	for k in pairs(held) do table.insert(lines, "keyup " .. k) end
	if fire_held then table.insert(lines, "mouseup 1") end
	if reload_til then table.insert(lines, "keyup e") end
	held, fire_held, reload_til = {}, false, nil
	look_rate = nil
	xdo_send(lines)
end

local function apply_action(a)
	local p = agent_obj()
	look_rate = nil
	local lk = a.look
	if type(lk) == "table" and tonumber(lk[1]) and tonumber(lk[2]) then
		-- contract 1.1 continuous look: positive dyaw turns left (look_horizontal grows),
		-- positive dpitch looks up (look_vertical shrinks). turn and pitch are 0 here.
		local dy, dp = math.rad(tonumber(lk[1])), math.rad(tonumber(lk[2]))
		if dy ~= 0 or dp ~= 0 then look_rate = {dy = dy, dp = dp, ry = dy, rp = dp} end
	else
		-- discrete turn and pitch verbs go through the same per tick spread as look
		-- (ruling R10: never the whole step's rotation in one tick)
		local dy = math.rad(TURN[a.turn or 0] or 0)
		local dp = math.rad(PITCH[a.pitch or 0] or 0)
		if dy ~= 0 or dp ~= 0 then look_rate = {dy = dy, dp = dp, ry = dy, rp = dp} end
	end
	local want = {}
	if MOVE_KEYS[a.move or 0] then want[MOVE_KEYS[a.move]] = true end
	if (a.jump or 0) == 1 then want["space"] = true end
	if (a.crouch or 0) == 1 then want["Shift_L"] = true end
	local lines = {}
	for k in pairs(held) do if not want[k] then table.insert(lines, "keyup " .. k) end end
	for k in pairs(want) do if not held[k] then table.insert(lines, "keydown " .. k) end end
	held = want
	if (a.fire or 0) == 1 then
		-- press only on the 0 to 1 edge and hold while fire stays 1, as shipped input does.
		-- Semi-automatic guns fire once per press; extra.fire_needs_release tells the
		-- policy which weapon that is.
		if not fire_held then table.insert(lines, "mousedown 1") end
		fire_held = true
	elseif fire_held then
		table.insert(lines, "mouseup 1")
		fire_held = false
	end
	-- reload: the game polls controls.aux1 every 0.2 s and acts on a press edge, so the
	-- key (default E) is held long enough to span one poll. `use` has no equivalent in
	-- this game and is a no-op.
	if (a.reload or 0) == 1 then
		if not reload_til then table.insert(lines, "keydown e") end
		reload_til = clock + RELOAD_HOLD_S
	end
	if (a.next_weapon or 0) == 1 and p then
		for _, l in ipairs(next_weapon_lines(p)) do table.insert(lines, l) end
	end
	xdo_send(lines)
end

-- channel ----------------------------------------------------------------------
local function send(obj)
	if not client then return end
	client:settimeout(5)
	local ok, err = client:send(core.write_json(obj) .. "\n")
	client:settimeout(0)
	if not ok then
		core.log("warning", "[ufa_hook] send failed: " .. tostring(err))
		client:close(); client = nil; pending = nil
	end
end

local function status()
	local p = agent_obj()
	return {status = true, connected = p ~= nil, playing = agent_playing() and p ~= nil,
		team = agent_team() or core.null, hp = p and p:get_hp() or core.null,
		settled = clock - last_spawn >= 0.6,
		match_started = bs_match and bs_match.match_is_started or false,
		map = maps and maps.current_map and maps.current_map.name or core.null}
end

local function handle(line)
	local msg = core.parse_json(line)
	if type(msg) ~= "table" then send({error = "bad json"}) return end
	if msg.cmd == "status" then
		send(status())
	elseif msg.cmd == "revive" then
		-- Episode start: a dead body otherwise stays in spectator until the round ends,
		-- up to the shipped 300 s limit. Put the body back through the game's own team
		-- allocation, which also respawns it and reissues the start inventory.
		local p = agent_obj()
		local team = bs and (bs.player_team[AGENT] or bs.died[AGENT])
		if p and team and maps and maps.theres_loaded_map then
			-- the delay's timer only runs in PvP mode 2, so a mode change strands the body
			-- at hp_max 0, where allocate_to_team alone cannot restore it. End it the
			-- game's own way first.
			if rawget(_G, "RespawnDelay") and RespawnDelay.players[AGENT] then
				RespawnDelay.RespawnPlayer(p)
			end
			bs.allocate_to_team(p, team, true, false, true)
			last_spawn = clock
			look_cmd = nil
		end
		send(status())
	elseif msg.cmd == "reset" then
		release_all()
		math.randomseed(tonumber(msg.seed) or 0)
		ep = {tick = 0, t = 0.0, events = {}, active = true}
		ep_t0 = engine_time()
		hp_last, alive_last, hp_seen, death_seen, respawn_seen = nil, nil, 0, false, false
		push("round_start", nil, nil, nil, "episode_reset")
		pending = nil
		grid_t = ep.t
		local p = agent_obj()
		if p then xdo_send(first_weapon_lines(p)) end
		-- opt-in diagnostic only (gameplay change): refill magazines at episode start.
		-- Default is shipped: the body keeps the ammunition the game gave it.
		if msg.refill_mags_diagnostic == true and rangedweapons and rangedweapons.bullets and rangedweapons.bullets_max then
			for typ, tbl in pairs(rangedweapons.bullets) do
				local max = rangedweapons.bullets_max[typ]
				if type(tbl) == "table" and type(max) == "table" and type(max[AGENT]) == "number"
						and max[AGENT] > 0 and max[AGENT] < 1e9 then
					tbl[AGENT] = max[AGENT]
				end
			end
		end
		send(build_state())
	elseif msg.cmd == "step" then
		apply_action(msg.action or {})
		-- the action lands one server tick after the last reply, so step on a fixed
		-- 133.3 ms grid of game time: anchoring on "now" would add that tick to every
		-- step. A grid that fell behind (adapter stalled) restarts from here.
		grid_t = grid_t + STEP_S
		if grid_t < ep.t then grid_t = ep.t + STEP_S end
		pending = {t = grid_t}
	elseif msg.cmd == "state" then
		send(build_state())
	elseif msg.cmd == "xdo" then          -- raw input lines (setup: pointer centring)
		xdo_send(msg.lines or {})
		send({ok = true})
	elseif msg.cmd == "close" then
		release_all()
		send({ok = true})
		if client then client:close() end
		client = nil; pending = nil
	else
		send({error = "unknown cmd " .. tostring(msg.cmd)})
	end
end

-- harness housekeeping: join a team through the game's own function, close
-- client dialogs that would swallow keyboard input, press respawn on death.
local function housekeeping(dtime)
	alloc_timer = alloc_timer + dtime
	if alloc_timer < 0.5 then return end
	alloc_timer = 0
	local p = agent_obj()
	if not p then return end
	-- a body in the game's respawn delay has hp 0 on purpose; the game ends the delay
	local in_delay = rawget(_G, "RespawnDelay") and RespawnDelay.players[AGENT]
	if bs and bs.auto_allocate_team and not bs.is_playing[AGENT] and bs.spectator[AGENT] ~= true
			and maps and maps.theres_loaded_map then
		bs.auto_allocate_team(p)
	end
	core.close_formspec(AGENT, "")
	if AUTO_RESPAWN and p:get_hp() <= 0 and not in_delay then
		respawn_wait = respawn_wait + 0.5
		if respawn_wait >= 1.5 and p.respawn then
			p:respawn()
			respawn_wait = 0
		end
	else
		respawn_wait = 0
	end
end

core.register_globalstep(function(dtime)
	ep.tick = ep.tick + 1
	ep.t = ep.t + dtime
	clock = clock + dtime
	do
		local gt = core.get_gametime()
		if gt_prev == nil then
			gt_prev, gt_frac = gt, 0.0
		elseif gt ~= gt_prev then
			gt_frac = gt_frac + dtime - (gt - gt_prev)
			gt_prev = gt
		else
			gt_frac = gt_frac + dtime
		end
		if gt_frac < 0 then gt_frac = 0 elseif gt_frac >= 1 then gt_frac = 0.9999 end
	end
	housekeeping(dtime)
	if reload_til and clock >= reload_til then
		reload_til = nil
		xdo_send({"keyup e"})
	end
	if not client then
		local c = srv:accept()
		if c then
			c:settimeout(0)
			c:setoption("tcp-nodelay", true)
			client, pend, pending = c, "", nil
			core.log("action", "[ufa_hook] adapter connected")
		end
	end
	last_dtime = dtime
	-- nearest tick to the grid point, so the mean step stays 133.3 ms at any tick length
	local due = pending and client and ep.t >= pending.t - dtime / 2
	if look_rate then apply_look_tick(agent_obj(), due and 1 or dtime / STEP_S) end
	if due then
		pending = nil
		send(build_state())
	end
	while client and not pending do
		local line, err, part = client:receive("*l", pend)
		if line then
			pend = ""
			handle(line)
		elseif err == "timeout" then
			pend = part or ""
			break
		else
			core.log("action", "[ufa_hook] adapter disconnected (" .. tostring(err) .. ")")
			client:close(); client = nil; pending = nil
			release_all()
			break
		end
	end
end)

core.register_on_shutdown(function()
	release_all()
	if xdo then xdo:close() end
	if client then client:close() end
	srv:close()
end)
