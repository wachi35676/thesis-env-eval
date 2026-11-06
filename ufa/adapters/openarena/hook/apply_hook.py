#!/usr/bin/env python3
"""Install the UFA OpenArena hook into a WORKING COPY of OpenArena/gamecode.

Usage: python3 apply_hook.py <gamecode-root> [--revert]

Exact string edits, each asserted to match once. Nothing is injected. The hook
is a pure addition plus guards that are stock while the cvar thesis_port is unset.
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

EDITS = [
    ("code/game/g_local.h",
     "void G_RunThink (gentity_t *ent);",
     "void G_RunThink (gentity_t *ent);\n\n"
     "// THESIS-UFA (thesis_ctl.c): inert unless the cvar thesis_port is > 0.\n"
     "void ThesisCtl_Init(void);\n"
     "void ThesisCtl_PreFrame(void);\n"
     "void ThesisCtl_PostFrame(void);\n"
     "void ThesisCtl_Shutdown(int restart);\n"
     "int  ThesisCtl_IsControlled(int clientNum);\n"
     "int  ThesisCtl_Seed(void);\n"
     "void ThesisCtl_NoteShot(int clientNum);\n"
     "void ThesisCtl_NoteDamage(int attacker, int target, int damage, int mod);\n"
     "void ThesisCtl_NoteDeath(int attacker, int victim, int mod);\n"
     "void ThesisCtl_NotePickup(int clientNum, int itemEnt);",
     "declare hook entry points"),
    ("code/game/g_main.c",
     "\tcase GAME_RUN_FRAME:\n\t\tG_RunFrame( arg0 );\n\t\treturn 0;",
     "\tcase GAME_RUN_FRAME:\n\t\tThesisCtl_PreFrame();   // THESIS-UFA: blocks for the action\n"
     "\t\tG_RunFrame( arg0 );\n\t\tThesisCtl_PostFrame();  // THESIS-UFA: emits the state line\n\t\treturn 0;",
     "lockstep frame hooks"),
    ("code/game/g_main.c",
     "\tsrand( randomSeed );\n",
     "\t// THESIS-UFA: pin the RNG when thesis_seed > 0. The native module shares\n"
     "\t// libc rand() with the engine and botlib, so this seeds all three.\n"
     "\tsrand( ThesisCtl_Seed() > 0 ? ThesisCtl_Seed() : randomSeed );\n",
     "guarded seed"),
    ("code/game/g_main.c",
     "void G_ShutdownGame( int restart )\n{\n\tG_Printf (\"==== ShutdownGame ====\\n\");\n",
     "void G_ShutdownGame( int restart )\n{\n\tThesisCtl_Shutdown( restart );   // THESIS-UFA\n"
     "\tG_Printf (\"==== ShutdownGame ====\\n\");\n",
     "close channel on shutdown"),
    ("code/game/g_client.c",
     "\t\tif( !G_BotConnect( clientNum, !firstTime ) ) {",
     "\t\t// THESIS-UFA: the agent slot is a bot to the engine but never gets a bot brain.\n"
     "\t\tif( !ThesisCtl_IsControlled( clientNum ) && !G_BotConnect( clientNum, !firstTime ) ) {",
     "no bot AI on the agent slot"),
    ("code/game/g_weapon.c",
     "void FireWeapon( gentity_t *ent )\n{\n",
     "void FireWeapon( gentity_t *ent )\n{\n\tThesisCtl_NoteShot( ent->s.number );   // THESIS-UFA telemetry\n",
     "shot tap"),
    ("code/game/g_combat.c",
     "\t// do the damage\n\tif (take) {\n",
     "\t// THESIS-UFA telemetry: damage after the armour split, health plus armour taken\n"
     "\tThesisCtl_NoteDamage( attacker ? attacker->s.number : ENTITYNUM_NONE, targ->s.number, take + asave, mod );\n\n"
     "\t// do the damage\n\tif (take) {\n",
     "damage tap"),
    ("code/game/g_combat.c",
     "\tif ( level.intermissiontime ) {\n\t\treturn;\n\t}\n\n//unlagged - backward reconciliation #2\n"
     "\t// make sure the body shows up in the client's current position\n",
     "\tif ( level.intermissiontime ) {\n\t\treturn;\n\t}\n\n"
     "\tThesisCtl_NoteDeath( attacker ? attacker->s.number : ENTITYNUM_NONE, self->s.number, meansOfDeath );   // THESIS-UFA telemetry\n\n"
     "//unlagged - backward reconciliation #2\n"
     "\t// make sure the body shows up in the client's current position\n",
     "death tap"),
    ("code/game/g_items.c",
     "\tif ( !respawn ) {\n\t\treturn;\n\t}\n\n\t// play the normal pickup sound\n",
     "\tif ( !respawn ) {\n\t\treturn;\n\t}\n\n"
     "\tThesisCtl_NotePickup( other->s.number, ent->s.number );   // THESIS-UFA telemetry\n\n"
     "\t// play the normal pickup sound\n",
     "pickup tap"),
    ("code/game/g_main.c",
     "\t\tG_RunScript(va(\"mapscripts/g_default_%i.cfg\",g_gametype.integer) );\n}\n",
     "\t\tG_RunScript(va(\"mapscripts/g_default_%i.cfg\",g_gametype.integer) );\n\n"
     "\tThesisCtl_Init();   // THESIS-UFA: no-op unless thesis_port > 0\n}\n",
     "open the channel at the end of G_InitGame"),
    ("Makefile",
     "  $(B)/$(BASEGAME)/game/g_weapon.o \\\n",
     "  $(B)/$(BASEGAME)/game/g_weapon.o \\\n  $(B)/$(BASEGAME)/game/thesis_ctl.o \\\n",
     "add the hook to the baseoa object list"),
]

# Contract 1.3 (2026-11-05): two taps gained an argument (observation only). A tree that
# already carries the pre-1.3 hook is upgraded in place by these exact replacements.
UPGRADES = [
    ("code/game/g_local.h",
     "void ThesisCtl_NoteDamage(int attacker, int target, int damage);\n",
     "void ThesisCtl_NoteDamage(int attacker, int target, int damage, int mod);\n"),
    ("code/game/g_local.h",
     "void ThesisCtl_NotePickup(int clientNum);\n",
     "void ThesisCtl_NotePickup(int clientNum, int itemEnt);\n"),
    ("code/game/g_combat.c",
     "targ->s.number, take + asave );\n",
     "targ->s.number, take + asave, mod );\n"),
    ("code/game/g_items.c",
     "\tThesisCtl_NotePickup( other->s.number );   // THESIS-UFA telemetry\n",
     "\tThesisCtl_NotePickup( other->s.number, ent->s.number );   // THESIS-UFA telemetry\n"),
]


def upgrade(root):
    """Bring a tree that carries the pre-1.3 hook to the 1.3 taps (no-op on a fresh tree)."""
    for rel, old, new in UPGRADES:
        path = os.path.join(root, rel)
        with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            src = fh.read()
        crlf = "\r\n" in src
        o, n = (old, new) if not crlf else (old.replace("\n", "\r\n"), new.replace("\n", "\r\n"))
        if src.count(o) == 1 and src.count(n) == 0:
            with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
                fh.write(src.replace(o, n, 1))
            print("  ^ upgraded to 1.3:", rel)


NEW_FILES = ["thesis_ctl.c"]


def apply(root, revert):
    ok = True
    if not revert:
        upgrade(root)
    for rel, find, repl, desc in EDITS:
        path = os.path.join(root, rel)
        with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            src = fh.read()
        crlf = "\r\n" in src
        f, r = (find, repl) if not crlf else (find.replace("\n", "\r\n"), repl.replace("\n", "\r\n"))
        a, b = (r, f) if revert else (f, r)
        # Most replacements contain their find string, so test the longer text first.
        if len(b) > len(a) and src.count(b) == 1:
            print("  = already applied:", desc)
            continue
        if len(b) < len(a) and src.count(a) == 0 and src.count(b) >= 1:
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
    for name in NEW_FILES:
        dst = os.path.join(root, "code", "game", name)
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
    if not os.path.isfile(os.path.join(a.root, "code", "game", "g_main.c")):
        sys.exit("not a gamecode root: " + a.root)
    sys.exit(0 if apply(a.root, a.revert) else 1)


if __name__ == "__main__":
    main()
