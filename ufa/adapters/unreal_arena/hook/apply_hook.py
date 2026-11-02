#!/usr/bin/env python3
"""Install the UFA Unreal Arena hook into a WORKING COPY of the v0.1-5 source.

Usage: python3 apply_hook.py <source-root> [--revert]

Exact string edits, each asserted to match once. Nothing is injected. The hook is a
pure addition plus calls that return on a cached int while the cvar thesis_port is 0.
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

DECL = (
    "\n// THESIS-UFA (thesis_ctl.cpp): inert unless the cvar thesis_port is > 0.\n"
    "void ThesisCtl_Init();\nvoid ThesisCtl_PreFrame();\nvoid ThesisCtl_PostFrame();\n"
    "void ThesisCtl_Shutdown();\nint  ThesisCtl_IsControlled( int clientNum );\n"
    "int  ThesisCtl_Enabled();\n"
    "void ThesisCtl_AgentThink( gentity_t *self );\nvoid ThesisCtl_FillCmd( gentity_t *ent );\n"
    "void ThesisCtl_NoteShot( gentity_t *self );\n"
    "void ThesisCtl_NoteDamage( gentity_t *target, gentity_t *source, float take, int mod );\n"
    "void ThesisCtl_NoteDeath( gentity_t *target, gentity_t *source, int mod );\n")

EDITS = [
    ("src.cmake",
     "    ${GAMELOGIC_DIR}/sgame/sg_weapon.cpp\n",
     "    ${GAMELOGIC_DIR}/sgame/sg_weapon.cpp\n    ${GAMELOGIC_DIR}/sgame/thesis_ctl.cpp\n",
     "add the hook to the sgame list"),
    ("daemon/src/engine/qcommon/net_chan.cpp",
     "\t\ta->port = BigShort( ( short ) atoi( port ) );\n",
     "\t\t// THESIS-UFA: Swap16 sign extends, so a port above 32767 got a low byte of 0xFF\n"
     "\t\ta->port = ( short ) ( ( ( atoi( port ) & 0xff ) << 8 ) | ( ( atoi( port ) >> 8 ) & 0xff ) );\n",
     "address parse of high ports, needed by the viewer client"),
    ("src/sgame/sg_public.h",
     "bool          G_LineOfFire( const gentity_t *from, const gentity_t *to );\n",
     "bool          G_LineOfFire( const gentity_t *from, const gentity_t *to );\n" + DECL,
     "declare hook entry points"),
    ("src/sgame/sg_api.cpp",
     "\t\t\t\tG_RunFrame(levelTime);\n",
     "\t\t\t\tThesisCtl_PreFrame();   // THESIS-UFA: blocks for the action\n"
     "\t\t\t\tG_RunFrame(levelTime);\n"
     "\t\t\t\tThesisCtl_PostFrame();  // THESIS-UFA: emits the state line\n",
     "lockstep frame hooks"),
    ("src/sgame/sg_main.cpp",
     "\tLog::Notice( \"------- Game Initialization -------\" );\n",
     "\tThesisCtl_Init();   // THESIS-UFA: no-op unless thesis_port > 0\n"
     "\tLog::Notice( \"------- Game Initialization -------\" );\n",
     "open the channel in G_InitGame"),
    ("src/sgame/sg_main.cpp",
     "void G_ShutdownGame( int /* restart */ )\n{\n",
     "void G_ShutdownGame( int /* restart */ )\n{\n\tThesisCtl_Shutdown();   // THESIS-UFA\n",
     "close channel on shutdown"),
    ("src/sgame/sg_active.cpp",
     "\tent->client->pers.cmd.serverTime = level.time;\n\tClientThink_real( ent );\n",
     "\tent->client->pers.cmd.serverTime = level.time;\n"
     "\tThesisCtl_FillCmd( ent );   // THESIS-UFA: the agent slot's usercmd\n"
     "\tClientThink_real( ent );\n",
     "agent usercmd before Pmove"),
    ("src/sgame/sg_bot.cpp",
     "\tbotRouteTarget_t routeTarget;\n\n\tself->botMind->cmdBuffer = self->client->pers.cmd;\n",
     "\tbotRouteTarget_t routeTarget;\n\n"
     "\t// THESIS-UFA: bot slots are bots to the engine but no behaviour tree runs.\n"
     "\tif ( ThesisCtl_IsControlled( self->s.number ) )\n\t{\n"
     "\t\tThesisCtl_AgentThink( self );\n\t\treturn;\n\t}\n\n"
     "\tself->botMind->cmdBuffer = self->client->pers.cmd;\n",
     "no bot brain while armed"),
    ("src/sgame/sg_bot.cpp",
     "\tif ( !navMeshLoaded )\n\t{\n\t\tLog::Warn( \"No Navigation Mesh file is available for this map\" );\n",
     "\tif ( !navMeshLoaded && !ThesisCtl_Enabled() )   // THESIS-UFA: the release ships no navmesh\n"
     "\t{\n\t\tLog::Warn( \"No Navigation Mesh file is available for this map\" );\n",
     "slots without a navmesh while armed"),
    ("src/sgame/sg_bot.cpp",
     "\tbotMind->behaviorTree = ReadBehaviorTree( behavior, &treeList );\n\n\tif ( !botMind->behaviorTree )\n",
     "\tbotMind->behaviorTree = ThesisCtl_Enabled() ? nullptr : ReadBehaviorTree( behavior, &treeList );\n\n"
     "\tif ( !botMind->behaviorTree && !ThesisCtl_Enabled() )   // THESIS-UFA: the release ships no tree\n",
     "slots without a behaviour tree while armed"),
    ("src/sgame/sg_weapon.cpp",
     "void G_FireWeapon( gentity_t *self, weapon_t weapon, weaponMode_t weaponMode )\n{\n",
     "void G_FireWeapon( gentity_t *self, weapon_t weapon, weaponMode_t weaponMode )\n{\n"
     "\tThesisCtl_NoteShot( self );   // THESIS-UFA telemetry\n",
     "shot tap"),
    ("src/sgame/components/HealthComponent.cpp",
     "\t// Do the damage.\n\thealth -= take;\n",
     "\tThesisCtl_NoteDamage( entity.oldEnt, source, take, meansOfDeath );   // THESIS-UFA telemetry\n\n"
     "\t// Do the damage.\n\thealth -= take;\n",
     "damage tap"),
    ("src/sgame/components/HealthComponent.cpp",
     "\t\tif (client) entity.oldEnt->flags |= FL_NO_KNOCKBACK;\n",
     "\t\tThesisCtl_NoteDeath( entity.oldEnt, source, meansOfDeath );   // THESIS-UFA telemetry\n"
     "\t\tif (client) entity.oldEnt->flags |= FL_NO_KNOCKBACK;\n",
     "death tap"),
]

NEW_FILES = [("thesis_ctl.cpp", "src/sgame/thesis_ctl.cpp")]


def apply(root, revert):
    ok = True
    for rel, find, repl, desc in EDITS:
        path = os.path.join(root, rel)
        with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            src = fh.read()
        crlf = "\r\n" in src
        f, r = (find, repl) if not crlf else (find.replace("\n", "\r\n"), repl.replace("\n", "\r\n"))
        a, b = (r, f) if revert else (f, r)
        if not revert and src.count(b) == 1:
            print("  = already applied:", desc)
            continue
        if revert and src.count(a) == 0:
            print("  = already reverted:", desc)
            continue
        n = src.count(a)
        if n != 1:
            print("  ! FIND-COUNT %d for %s in %s" % (n, desc, rel))
            ok = False
            continue
        with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            fh.write(src.replace(a, b, 1))
        print("  + %s: %s" % ("reverted" if revert else "applied", desc))
    for name, rel in NEW_FILES:
        dst = os.path.join(root, rel)
        if revert:
            if os.path.exists(dst):
                os.remove(dst)
        else:
            shutil.copyfile(os.path.join(HERE, name), dst)
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--revert", action="store_true")
    a = ap.parse_args()
    if not os.path.isfile(os.path.join(a.root, "src", "sgame", "sg_main.cpp")):
        sys.exit("not an Unreal Arena source root: " + a.root)
    sys.exit(0 if apply(a.root, a.revert) else 1)


if __name__ == "__main__":
    main()
