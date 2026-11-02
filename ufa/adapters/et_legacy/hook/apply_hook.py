#!/usr/bin/env python3
"""apply_hook.py -- install the UFA ET: Legacy hook (lockstep control channel)
into a WORKING COPY of the etlegacy source tree.

Derived from bridges/etlegacy/patches/apply_bridge.py (frozen, read only): the
same exact-string, asserted-once EDITS (hunks 1-6 and the unguarded telemetry
taps 8, 8b, 8c, 8d, pickup and dynamite), MINUS every bug and sabotage hunk and
the gate-header includes that only those hunks needed. Nothing is injected:
the hook is a pure addition plus two guards that are behaviourally stock while
the cvar thesis_port is unset.

Usage:
    python3 apply_hook.py <etlegacy-source-root> [--revert]
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- the hunks
#
# (relative path, find, replace, short description)

EDITS = [
    # ---- 1. forward declarations for the bridge entry points --------------
    ("src/game/g_local.h",
     "int trap_BotAllocateClient(int clientNum);",
     "int trap_BotAllocateClient(int clientNum);\n"
     "\n"
     "// THESIS-BRIDGE (thesis_ctl.c): lockstep control channel. Every one of\n"
     "// these is inert unless the cvar thesis_port is > 0.\n"
     "void ThesisCtl_Init(void);\n"
     "void ThesisCtl_PreFrame(void);\n"
     "void ThesisCtl_PostFrame(void);\n"
     "void ThesisCtl_Shutdown(int restart);\n"
     "int  ThesisCtl_IsControlled(int clientNum);\n"
     "int  ThesisCtl_Seed(void);\n"
     "void ThesisCtl_NoteShot(int clientNum);\n"
     "void ThesisCtl_NoteDamage(int attacker, int target, int damage);\n"
     "void ThesisCtl_NoteDeath(int victim, int attacker, int mod);\n"
     "#define THESIS_EV_PICKUP    0\n"
     "#define THESIS_EV_PLANT     1\n"
     "#define THESIS_EV_DEFUSE    2\n"
     "#define THESIS_EV_CONSTRUCT 3\n"
     "#define THESIS_EV_REVIVE    4\n"
     "void ThesisCtl_NoteEvent(int clientNum, int kind);\n"
     "void ThesisCtl_NoteHitLoc(int attacker, int damage, int headshot);\n"
     "void ThesisCtl_NoteSpread(int clientNum, const vec3_t muzzle,\n"
     "                          const vec3_t aim, const vec3_t endpos);",
     "declare bridge entry points"),

    # ---- 2. the lockstep hooks around G_RunFrame --------------------------
    # Placed in the GAME_RUN_FRAME vmMain case, immediately after the stock
    # Omni-bot update, so the agent's usercmd is pushed on exactly the same
    # seam and at exactly the same point in the frame as a bot's.
    ("src/game/g_main.c",
     """	case GAME_RUN_FRAME:
#ifdef FEATURE_OMNIBOT
		Bot_Interface_Update();
#endif
		G_RunFrame(arg0);
		return 0;""",
     """	case GAME_RUN_FRAME:
#ifdef FEATURE_OMNIBOT
		Bot_Interface_Update();
#endif
		ThesisCtl_PreFrame();   // THESIS-BRIDGE: blocks for the controller's action
		G_RunFrame(arg0);
		ThesisCtl_PostFrame();  // THESIS-BRIDGE: emits the authoritative state line
		return 0;""",
     "lockstep pre/post frame hooks"),

    # ---- 3. seed pinning (GUARDED; original kept verbatim in the else) ----
    ("src/game/g_main.c",
     """	srand(randomSeed);

	G_RegisterCvars();""",
     """	// THESIS-BRIDGE: pin the game-module RNG when thesis_seed > 0. The stock
	// seed is Com_Milliseconds() (src/server/sv_game.c:788), which differs on
	// every boot and makes episodes irreproducible.
	if (ThesisCtl_Seed() > 0)
	{
		srand(ThesisCtl_Seed());
	}
	else
	{
		srand(randomSeed);
	}

	G_RegisterCvars();""",
     "guarded deterministic seed"),

    # ---- 4. open the control channel once the level is fully initialised ---
    ("src/game/g_main.c",
     """#ifdef FEATURE_MULTIVIEW
	// Reinstate any MV views for clients -- need to do this after all init is complete
	// --- maybe not the best place to do this... seems to be some race conditions on map_restart
	G_spawnPrintf(DP_MVSPAWN, level.time + 2000, NULL);
#endif
}""",
     """#ifdef FEATURE_MULTIVIEW
	// Reinstate any MV views for clients -- need to do this after all init is complete
	// --- maybe not the best place to do this... seems to be some race conditions on map_restart
	G_spawnPrintf(DP_MVSPAWN, level.time + 2000, NULL);
#endif

	ThesisCtl_Init();   // THESIS-BRIDGE: no-op unless thesis_port > 0
}""",
     "open control channel at end of G_InitGame"),

    # ---- 5. close it on shutdown -----------------------------------------
    ("src/game/g_main.c",
     """void G_ShutdownGame(int restart)
{
	time_t aclock;
	char   timeFt[32];""",
     """void G_ShutdownGame(int restart)
{
	time_t aclock;
	char   timeFt[32];

	// THESIS-BRIDGE: keeps the control socket across a map_restart
	ThesisCtl_Shutdown(restart);""",
     "close control channel on shutdown"),

    # ---- 6. keep Omni-bot's hands off the agent slot (GUARDED) ------------
    # The agent must connect with isBot = qtrue (that is what sets SVF_BOT and
    # ent->inuse, g_client.c:2514-2517). Without this guard the Omni-bot
    # library would be told a new bot exists and would drive the agent's
    # usercmds itself, silently overwriting the policy's actions.
    ("src/game/g_client.c",
     """#ifdef FEATURE_OMNIBOT
	if (!(tv & 1))
	{
		Bot_Event_ClientConnected(clientNum, isBot);
	}
#endif""",
     """#ifdef FEATURE_OMNIBOT
	// THESIS-BRIDGE: an agent slot is engine-side a bot, but must never be
	// offered to the Omni-bot library, which would overwrite its usercmds.
	// ThesisCtl_IsControlled() is 0 for every slot when the bridge is dormant,
	// so this is stock behaviour on an unbridged run.
	if (!(tv & 1) && !ThesisCtl_IsControlled(clientNum))
	{
		Bot_Event_ClientConnected(clientNum, isBot);
	}
#endif""",
     "suppress Omni-bot hand-off for agent slots"),

    # ---- 8. telemetry taps (UNGUARDED: identical on clean and armed) ------
    ("src/game/g_weapon.c",
     """void FireWeapon(gentity_t *ent)
{
	// dead guys don't fire guns
	if (ent->client->ps.pm_type == PM_DEAD)
	{
		return;
	}""",
     """void FireWeapon(gentity_t *ent)
{
	// dead guys don't fire guns
	if (ent->client->ps.pm_type == PM_DEAD)
	{
		return;
	}

	ThesisCtl_NoteShot(ent->s.number);   // THESIS-BRIDGE telemetry (unguarded)""",
     "shot telemetry tap"),

    ("src/game/g_combat.c",
     "\t\ttarg->health -= take;",
     "\t\tThesisCtl_NoteDamage(attacker ? attacker->s.number : ENTITYNUM_NONE,\n"
     "\t\t                     targ->s.number, take);   // THESIS-BRIDGE telemetry\n"
     "\t\tThesisCtl_NoteHitLoc(attacker ? attacker->s.number : ENTITYNUM_NONE,\n"
     "\t\t                     take, hitEventType == HIT_HEADSHOT);   // THESIS-BRIDGE telemetry\n"
     "\t\ttarg->health -= take;",
     "damage + hit-location telemetry tap"),

    # UFA event honesty: who ended a life, with the game's own means of death.
    ("src/game/g_combat.c",
     "\tself->client->ps.persistant[PERS_KILLED]++;",
     "\tThesisCtl_NoteDeath(self->s.number, attacker ? attacker->s.number : ENTITYNUM_NONE,\n"
     "\t                    meansOfDeath);   // THESIS-BRIDGE telemetry\n"
     "\tself->client->ps.persistant[PERS_KILLED]++;",
     "death attribution telemetry tap"),

    # UFA cadence, GUARDED by the engine cvar thesis_exact_rate (unset = stock).
    # Stock frame length is 1000 / sv_fps truncated: 33 ms at sv_fps 30, so four
    # frames are 132 ms and the clock runs 1 percent slow. With the cvar set,
    # frame boundaries sit on floor(k * 1000 / sv_fps): 33, 33, 34 ms, so a four
    # frame step is 133, 133 or 134 ms and the mean is exactly 133.33.
    ("src/server/sv_main.c",
     "\tframeMsec = 1000 / sv_fps->integer;\n\n\tsv.timeResidual += msec;",
     "\tframeMsec = 1000 / sv_fps->integer;\n"
     "\n"
     "\t// THESIS-BRIDGE: exact rate, only when the cvar is set\n"
     "\tif (Cvar_VariableIntegerValue(\"thesis_exact_rate\"))\n"
     "\t{\n"
     "\t\tlong long fps = sv_fps->integer;\n"
     "\t\tlong long k   = ((long long)sv.time * fps + 999) / 1000;\n"
     "\n"
     "\t\tframeMsec = (int)(((k + 1) * 1000) / fps - sv.time);\n"
     "\t}\n"
     "\n"
     "\tsv.timeResidual += msec;",
     "guarded exact frame rate"),

    # ---- 8b. class-procedure taps (UNGUARDED). ET's P/RP surface lives in
    # the engineer's pliers procedures; without these two taps the only class
    # procedure the bridge could see was the dynamite plant.
    ("src/game/g_weapon.c",
     """	traceEnt->health = PLIERS_TASK_COMPLETED;

	trap_SendServerCommand(ent - g_entities, "cp \\"Dynamite defused\\" 1");""",
     """	traceEnt->health = PLIERS_TASK_COMPLETED;

	ThesisCtl_NoteEvent(ent->s.number, THESIS_EV_DEFUSE);   // THESIS-BRIDGE telemetry

	trap_SendServerCommand(ent - g_entities, "cp \\"Dynamite defused\\" 1");""",
     "dynamite defuse telemetry tap"),

    ("src/game/g_weapon.c",
     """		G_AddSkillPoints(ent, SK_EXPLOSIVES_AND_CONSTRUCTION, xpperround, "constructing");""",
     """		G_AddSkillPoints(ent, SK_EXPLOSIVES_AND_CONSTRUCTION, xpperround, "constructing");

		ThesisCtl_NoteEvent(ent->s.number, THESIS_EV_CONSTRUCT);   // THESIS-BRIDGE telemetry""",
     "construction telemetry tap"),

    # ---- 8c. PER-SHOT SPREAD (UNGUARDED). The angle between the aim vector
    # and the bullet's actual end position IS the cone the game rolled for that
    # shot. Detector 61 reads this per-shot statistic instead of pass 2's
    # per-episode accuracy ratio, which false-positived on clean data (G9).
    ("src/game/g_weapon.c",
     """	Bullet_Endpos(ent, spread, &end);""",
     """	Bullet_Endpos(ent, spread, &end);

	ThesisCtl_NoteSpread(ent->s.number, muzzleTrace, forward, end);   // THESIS-BRIDGE telemetry""",
     "per-shot spread telemetry tap"),

    # ---- 8d. REVIVE tap. ps.persistant[PERS_REVIVE_COUNT] counts revives
    # RECEIVED (g_client.c:3180), not revives GIVEN, so pass 2's `revives`
    # field could never show the agent PERFORMING the procedure. This tap sits
    # on the REVIVER inside ReviveEntity, after every stock guard.
    ("src/game/g_weapon.c",
     """	traceEnt->client->pers.lastrevive_client = ent->s.clientNum;""",
     """	traceEnt->client->pers.lastrevive_client = ent->s.clientNum;

	ThesisCtl_NoteEvent(ent->s.number, THESIS_EV_REVIVE);   // THESIS-BRIDGE telemetry""",
     "revive-performed telemetry tap"),

    # item-pickup tap: placed AFTER the stock "item wasn't picked up" bail, so
    # it counts only pickups the game actually granted (g_items.c Touch_Item).
    ("src/game/g_items.c",
     """	// item wasn't picked up
	if (!respawn)
	{
		return;
	}""",
     """	// item wasn't picked up
	if (!respawn)
	{
		return;
	}

	ThesisCtl_NoteEvent(other->s.number, THESIS_EV_PICKUP);   // THESIS-BRIDGE telemetry""",
     "item pickup telemetry tap"),

    # dynamite-arm tap: after every stock guard in G_ArmDynamite has passed.
    ("src/game/g_weapon.c",
     """	// dyno chaining
	traceEnt->onobjective = NULL;

	G_PrintClientSpammyCenterPrint(ent - g_entities, "Arming dynamite...");""",
     """	// dyno chaining
	traceEnt->onobjective = NULL;

	ThesisCtl_NoteEvent(ent->s.number, THESIS_EV_PLANT);   // THESIS-BRIDGE telemetry

	G_PrintClientSpammyCenterPrint(ent - g_entities, "Arming dynamite...");""",
     "dynamite arm telemetry tap"),
]

NEW_FILES = ["thesis_ctl.c", "thesis_gate.h"]

def apply(root, revert):
    ok = True
    for rel, find, repl, desc in EDITS:
        path = os.path.join(root, rel)
        with open(path, "r", encoding="utf-8", errors="surrogateescape") as fh:
            src = fh.read()

        a, b = (repl, find) if revert else (find, repl)

        # Most hunks are additive, so `find` is a substring of `repl`. Whether a
        # hunk is in place must be judged on `repl` alone: judging on `find` as
        # well reapplied additive hunks on a second run and doubled the taps.
        if src.count(repl) == (0 if revert else 1):
            print("  = already %s: %s (%s)" %
                  ("reverted" if revert else "applied", desc, rel))
            continue

        n = src.count(a)
        if n != 1:
            print("  ! FIND-COUNT %d (expected 1) for '%s' in %s" % (n, desc, rel))
            ok = False
            continue

        with open(path, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(src.replace(a, b, 1))
        print("  + %s: %s (%s)" % ("reverted" if revert else "applied", desc, rel))

    for name in NEW_FILES:
        dst = os.path.join(root, "src", "game", name)
        if revert:
            if os.path.exists(dst):
                os.remove(dst)
                print("  + removed src/game/%s" % name)
        else:
            shutil.copyfile(os.path.join(HERE, name), dst)
            print("  + installed src/game/%s (picked up by the ETLSources.cmake glob)" % name)

    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", help="etlegacy source root")
    ap.add_argument("--revert", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(os.path.join(args.root, "src", "game", "g_main.c")):
        sys.exit("not an etlegacy source root: %s" % args.root)

    print("%s bridge %s %s" % ("reverting" if args.revert else "applying",
                               "from" if args.revert else "to", args.root))
    sys.exit(0 if apply(args.root, args.revert) else 1)


if __name__ == "__main__":
    main()
