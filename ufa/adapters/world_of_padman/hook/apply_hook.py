#!/usr/bin/env python3
"""Install the UFA hook into a WORKING COPY of the World of Padman source.

Usage: python3 apply_hook.py <wop-source-root> [--revert]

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
     "void G_LogHit(gentity_t *attacker);",
     "void G_LogHit(gentity_t *attacker);\n\n"
     "// THESIS-UFA (thesis_ctl.c): inert unless the cvar thesis_port is > 0.\n"
     "void ThesisCtl_Init(void);\n"
     "void ThesisCtl_PreFrame(void);\n"
     "void ThesisCtl_PostFrame(void);\n"
     "void ThesisCtl_Shutdown(int restart);\n"
     "int ThesisCtl_IsControlled(int clientNum);\n"
     "int ThesisCtl_Seed(void);\n"
     "void ThesisCtl_NoteShot(int clientNum);\n"
     "void ThesisCtl_NoteDamage(int attacker, int target, int amount, int mod);\n"
     "void ThesisCtl_NoteDeath(int attacker, int victim, int mod);\n"
     "void ThesisCtl_NotePickup(int clientNum);",
     "declare hook entry points"),
    ("code/game/g_main.c",
     "\tcase GAME_RUN_FRAME:\n\t\tG_RunFrame(arg0);\n\t\treturn 0;",
     "\tcase GAME_RUN_FRAME:\n\t\tThesisCtl_PreFrame();  // THESIS-UFA: blocks for the action\n"
     "\t\tG_RunFrame(arg0);\n\t\tThesisCtl_PostFrame(); // THESIS-UFA: emits the state line\n\t\treturn 0;",
     "lockstep frame hooks"),
    ("code/game/g_main.c",
     "\tsrand(randomSeed);\n",
     "\t// THESIS-UFA: pin the RNG when thesis_seed > 0. The native module shares\n"
     "\t// libc rand() with the engine and botlib, so this seeds all three.\n"
     "\tsrand(ThesisCtl_Seed() > 0 ? ThesisCtl_Seed() : randomSeed);\n",
     "guarded seed"),
    ("code/game/g_main.c",
     "static void G_ShutdownGame(int restart) {\n\tchar buff[MAX_CVAR_VALUE_STRING];\n\n",
     "static void G_ShutdownGame(int restart) {\n\tchar buff[MAX_CVAR_VALUE_STRING];\n\n"
     "\tThesisCtl_Shutdown(restart); // THESIS-UFA\n\n",
     "close channel on shutdown"),
    ("code/game/g_main.c",
     "\t\ttrap_GlobalMessage(NULL, va(\"starting map **%s**\", longName));\n\t}\n}\n",
     "\t\ttrap_GlobalMessage(NULL, va(\"starting map **%s**\", longName));\n\t}\n\n"
     "\tThesisCtl_Init(); // THESIS-UFA: no-op unless thesis_port > 0\n}\n",
     "open the channel at the end of G_InitGame"),
    ("code/game/g_client.c",
     "\t\tif (!G_BotConnect(clientNum, !firstTime)) {",
     "\t\t// THESIS-UFA: the agent slot is a bot to the engine but never gets a bot brain.\n"
     "\t\tif (!ThesisCtl_IsControlled(clientNum) && !G_BotConnect(clientNum, !firstTime)) {",
     "no bot AI on the agent slot"),
    ("code/game/g_weapon.c",
     "void G_FireWeapon(gentity_t *ent) {\n",
     "void G_FireWeapon(gentity_t *ent) {\n\tThesisCtl_NoteShot(ent->s.number); // THESIS-UFA telemetry\n",
     "shot tap"),
    ("code/game/g_combat.c",
     "\t// do the damage\n\tif (take) {\n",
     "\t// THESIS-UFA telemetry: damage after the armour split, health plus armour taken\n"
     "\tThesisCtl_NoteDamage(attacker ? attacker->s.number : ENTITYNUM_NONE, victim->s.number, take + asave, mod);\n\n"
     "\t// do the damage\n\tif (take) {\n",
     "damage tap"),
    ("code/game/g_combat.c",
     "\tif (level.intermissiontime) {\n\t\treturn;\n\t}\n\n\t// check for an almost flag/lolly capture\n",
     "\tif (level.intermissiontime) {\n\t\treturn;\n\t}\n\n"
     "\tThesisCtl_NoteDeath(attacker ? attacker->s.number : ENTITYNUM_NONE, self->s.number, meansOfDeath); // THESIS-UFA telemetry\n\n"
     "\t// check for an almost flag/lolly capture\n",
     "death tap"),
    ("code/game/g_items.c",
     "\tif (!respawn) {\n\t\treturn;\n\t}\n\n\t// play the normal pickup sound\n",
     "\tif (!respawn) {\n\t\treturn;\n\t}\n\n"
     "\tThesisCtl_NotePickup(other->s.number); // THESIS-UFA telemetry\n\n"
     "\t// play the normal pickup sound\n",
     "pickup tap"),
    # Pass 3: the agent takes a bot slot (SVF_BOT) because trap_BotUserCommand drives it.
    # Bot-only rules that change play are restored to the shipped human behaviour for the
    # controlled slot. Inert while thesis_port is unset (ThesisCtl_IsControlled returns 0).
    ("code/game/g_active.c",
     "\t} else if (ent->r.svFlags & SVF_BOT) {\n\t\tpm.tracemask = MASK_PLAYERSOLID | CONTENTS_BOTCLIP;",
     "\t} else if ((ent->r.svFlags & SVF_BOT) && !ThesisCtl_IsControlled(ent->s.number)) { // THESIS-UFA\n"
     "\t\tpm.tracemask = MASK_PLAYERSOLID | CONTENTS_BOTCLIP;",
     "agent is not blocked by botclip (human tracemask)"),
    ("code/game/g_client.c",
     "spawn_angles, !!(ent->r.svFlags & SVF_BOT));\n\t} else {\n\t\t// the first spawn should be at a good looking spot",
     "spawn_angles, !!(ent->r.svFlags & SVF_BOT) && !ThesisCtl_IsControlled(ent->s.number)); // THESIS-UFA\n"
     "\t} else {\n\t\t// the first spawn should be at a good looking spot",
     "agent uses human spawn points (team games)"),
    ("code/game/g_client.c",
     "SelectInitialSpawnPoint(spawn_origin, spawn_angles, !!(ent->r.svFlags & SVF_BOT));",
     "SelectInitialSpawnPoint(spawn_origin, spawn_angles,\n"
     "\t\t\t\t\t\t\t\t\t\t\t\t !!(ent->r.svFlags & SVF_BOT) && !ThesisCtl_IsControlled(ent->s.number)); // THESIS-UFA",
     "agent uses human spawn points (initial)"),
    ("code/game/g_client.c",
     "SelectSpawnPoint(client->ps.origin, spawn_origin, spawn_angles, !!(ent->r.svFlags & SVF_BOT));",
     "SelectSpawnPoint(client->ps.origin, spawn_origin, spawn_angles,\n"
     "\t\t\t\t\t\t\t\t\t  !!(ent->r.svFlags & SVF_BOT) && !ThesisCtl_IsControlled(ent->s.number)); // THESIS-UFA",
     "agent uses human spawn points (respawn)"),
    ("code/game/g_trigger.c",
     "\tif (other && other->client && !(other->r.svFlags & SVF_BOT)) {\n\t\tLogExit(",
     "\tif (other && other->client && (!(other->r.svFlags & SVF_BOT) || ThesisCtl_IsControlled(other->s.number))) { // THESIS-UFA\n"
     "\t\tLogExit(",
     "agent can touch trigger_exit like a human"),
    ("code/game/CMakeLists.txt",
     "set(LIB_SRCS g_syscalls.c)\n",
     "set(LIB_SRCS g_syscalls.c thesis_ctl.c)\n",
     "add the hook to the native module only, never the QVM"),
]

NEW_FILES = ["thesis_ctl.c"]


def apply(root, revert):
    ok = True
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
        sys.exit("not a WoP source root: " + a.root)
    sys.exit(0 if apply(a.root, a.revert) else 1)


if __name__ == "__main__":
    main()
