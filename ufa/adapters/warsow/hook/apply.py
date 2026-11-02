#!/usr/bin/env python3
"""Apply the UFA hook to a COPY of the qfusion source (commit b9ea97f).

Usage: apply.py <source_dir> <hook_dir>

Every edit is one line that calls into ufa_hook.cpp, and every hook entry is a no-op unless
UFA_PORT is set. The pristine download and the clone are never edited.
"""
import shutil
import sys
from pathlib import Path

src, hook = Path(sys.argv[1]), Path(sys.argv[2])
game = src / "game"
INC = '#include "g_local.h"\n'
INCH = '#include "g_local.h"\n#include "ufa_hook.h"\n'
EDITS = [
    ("g_syscalls.h",
     "static inline unsigned int trap_Milliseconds( void )\n{\n\treturn GAME_IMPORT.Milliseconds();",
     "extern int ufa_armed;\nextern unsigned int ufa_vclock;\n"
     "static inline unsigned int trap_Milliseconds( void )\n{\n"
     "\tif( ufa_armed )\n\t\treturn ufa_vclock;\n\treturn GAME_IMPORT.Milliseconds();"),
    ("g_syscalls.cpp", "globals.RunFrame = G_RunFrame;", "globals.RunFrame = ufa_run_frame;"),
    ("g_syscalls.cpp", "globals.SnapFrame = G_SnapFrame;", "globals.SnapFrame = ufa_snap_frame;"),
    ("g_syscalls.cpp", INC, INCH),
    ("g_main.cpp", '\tG_Printf( "==== G_Init ====\\n" );\n',
     '\tG_Printf( "==== G_Init ====\\n" );\n\tufa_init( &seed );\n'),
    ("g_main.cpp", INC, INCH),
    ("g_spawn.cpp", "unsigned int levelTime, unsigned int serverTime, unsigned int realTime )\n{\n",
     "unsigned int levelTime, unsigned int serverTime, unsigned int realTime )\n{\n"
     "\tufa_init_level( &levelTime, &serverTime, &realTime );\n"),
    ("g_spawn.cpp", INC, INCH),
    ("p_client.cpp", "\tself->r.client->level.respawnCount++;\n",
     "\tself->r.client->level.respawnCount++;\n\tufa_on_respawn( self, ghost ? 1 : 0 );\n"),
    ("p_client.cpp",
     "\t\tif( !ent->think && AI_GetType( ent->ai ) == AI_ISBOT )\n\t\t\tAI_Think( ent );",
     "\t\tif( !ent->think && AI_GetType( ent->ai ) == AI_ISBOT )\n\t\t{\n"
     "\t\t\tif( ufa_is_agent( ent ) )\n\t\t\t\tufa_agent_think( ent );\n"
     "\t\t\telse\n\t\t\t\tAI_Think( ent );\n\t\t}"),
    ("p_client.cpp", INC, INCH),
    ("g_combat.cpp", "\ttarg->health = targ->health - take;\n",
     "\ttarg->health = targ->health - take;\n\tufa_on_damage( targ, attacker, take, asave, mod );\n"),
    ("g_combat.cpp", "\ttarg->deadflag = DEAD_DEAD;\n\ttarg->enemy = attacker;\n",
     "\ttarg->deadflag = DEAD_DEAD;\n\ttarg->enemy = attacker;\n\tufa_on_killed( targ, attacker, mod );\n"),
    ("g_combat.cpp", INC, INCH),
    ("p_weapon.cpp",
     "firedef = ( parm & EV_INVERSE ) ? &weapondef->firedef : &weapondef->firedef_weak;\n",
     "firedef = ( parm & EV_INVERSE ) ? &weapondef->firedef : &weapondef->firedef_weak;\n"
     "\tufa_on_fire( ent, parm );\n"),
    ("p_weapon.cpp", INC, INCH),
    ("g_items.cpp", "\tif( ent->spawnflags & ITEM_TIMED )\n\t\tent->r.owner = other;\n\n\t// flash the screen",
     "\tufa_on_pickup( other, ent->classname );\n\n"
     "\tif( ent->spawnflags & ITEM_TIMED )\n\t\tent->r.owner = other;\n\n\t// flash the screen"),
    ("g_items.cpp", INC, INCH),
    ("ai/bot_spawn.cpp", "\t//set up for Spawn\n\tBOT_Respawn( ent );\n\n\t//stay as spectator",
     "\tufa_on_bot( ent );\n\n\t//set up for Spawn\n\tBOT_Respawn( ent );\n\n\t//stay as spectator"),
    ("ai/bot_spawn.cpp", '#include "ai_local.h"\n', '#include "ai_local.h"\n#include "../ufa_hook.h"\n'),
]
for rel, old, new in EDITS:
    p = game / rel
    t = p.read_bytes().decode("latin-1").replace("\r\n", "\n")
    if t.count(old) < 1:
        raise SystemExit(f"apply site not found in {rel}: {old[:60]!r}")
    p.write_bytes(t.replace(old, new, 1).encode("latin-1"))
for f in ("ufa_hook.cpp", "ufa_hook.h"):
    shutil.copy(hook / f, game / f)
print("hook applied to", game)
