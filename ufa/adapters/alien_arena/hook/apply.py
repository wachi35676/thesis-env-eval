#!/usr/bin/env python3
"""Apply the UFA hook to the WORKING COPY build tree (never the pristine download).

Run inside WSL:  python3 apply.py /root/ufa-R16166/build <hook_dir>
Revert:          python3 apply.py /root/ufa-R16166/build --revert
Each patched file is saved once as <file>.ufa-orig. Every site is a no-op unless
UFA_PORT is set in the environment. See ../ADAPTER.md.
"""
import os
import shutil
import sys

root = sys.argv[1]
SITES = [
    ("source/game/g_main.c",
     "void G_RunFrame (void)\n{\n\tint\t\ti, numActiveClients = 0;\n\tedict_t\t*ent;\n",
     "void UFA_FrameBegin(void);\nvoid G_RunFrame (void)\n{\n\tint\t\ti, numActiveClients = 0;\n"
     "\tedict_t\t*ent;\n\n\tUFA_FrameBegin();\n"),
    ("source/game/g_main.c",
     "\tClientEndServerFrames ();\n\n\t// For bot debugging\n",
     "\tClientEndServerFrames ();\n\n\t{ extern void UFA_FrameEnd(void); UFA_FrameEnd(); }\n\n"
     "\t// For bot debugging\n"),
    ("source/game/acesrc/acebot_ai.c",
     "void ACEAI_Think (edict_t *self)\n{\n\tusercmd_t\tucmd;\n",
     "int UFA_AgentThink(edict_t *self);\nvoid ACEAI_Think (edict_t *self)\n{\n\tusercmd_t\tucmd;\n\n"
     "\tif (UFA_AgentThink(self))\n\t\treturn;\n"),
    ("source/game/g_combat.c",
     "// do the damage\n\tif (take)\n",
     "// do the damage\n\t{ extern void UFA_OnDamage(edict_t*, edict_t*, int, int); "
     "UFA_OnDamage(targ, attacker, take, mod); }\n\tif (take)\n"),
    ("source/game/p_client.c",
     "\tmod = meansOfDeath & ~MOD_FRIENDLY_FIRE;\n\n\tif (self->in_vehicle) \n",
     "\tmod = meansOfDeath & ~MOD_FRIENDLY_FIRE;\n\n\t{ extern void UFA_OnDie(edict_t*, edict_t*); "
     "UFA_OnDie(self, attacker); }\n\n\tif (self->in_vehicle) \n"),
    ("source/game/g_items.c",
     "\tif (taken)\n\t{\n\t\t// flash the screen\n",
     "\tif (taken)\n\t{\n\t\t{ extern void UFA_OnPickup(edict_t*, edict_t*); UFA_OnPickup(ent, other); }\n"
     "\t\t// flash the screen\n"),
    ("source/unix/sys_unix.c",
     "\tstdin_enabled = true;\n\tif ( set_nonblock_stdin() == -1 )\n\t{\n\t\texit(1);\n\t}\n"
     "\tstdout_enabled = terminal_stdout_exists();\n\tstderr_enabled = terminal_stderr_exists();\n"
     "\tif ( !stdout_enabled || !stderr_enabled )\n\t{\n\t\texit(1);\n\t}\n",
     "\tif ( getenv(\"UFA_PORT\") )\n\t{ /* driven by the adapter, no terminal */\n"
     "\t\tstdin_enabled = false;\n\t\tstdout_enabled = true;\n\t\tstderr_enabled = true;\n\t}\n\telse\n\t{\n"
     "\tstdin_enabled = true;\n\tif ( set_nonblock_stdin() == -1 )\n\t{\n\t\texit(1);\n\t}\n"
     "\tstdout_enabled = terminal_stdout_exists();\n\tstderr_enabled = terminal_stderr_exists();\n"
     "\tif ( !stdout_enabled || !stderr_enabled )\n\t{\n\t\texit(1);\n\t}\n\t}\n"),
    ("source/unix/sys_unix.c",
     "\t\t\t || !terminal_stdout_exists() );\n",
     "\t\t\t || (!terminal_stdout_exists() && !getenv(\"UFA_PORT\")) );\n"),
]
INCLUDE = '\n#include "acesrc/acebot.h"\n#include "ufa_hook.c"\n'


def main() -> None:
    if len(sys.argv) > 2 and sys.argv[2] == "--revert":
        for rel, _, _ in SITES:
            p = os.path.join(root, rel)
            if os.path.exists(p + ".ufa-orig"):
                shutil.move(p + ".ufa-orig", p)
        h = os.path.join(root, "source/game/ufa_hook.c")
        if os.path.exists(h):
            os.remove(h)
        return
    hook_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(os.path.abspath(__file__))
    done = set()
    for rel, old, new in SITES:
        p = os.path.join(root, rel)
        if not os.path.exists(p + ".ufa-orig"):
            shutil.copy2(p, p + ".ufa-orig")
        if rel not in done:
            shutil.copy2(p + ".ufa-orig", p)
            done.add(rel)
        s = open(p, newline="", encoding="latin-1").read()
        if s.count(old) != 1:
            sys.exit(f"site not unique in {rel}: {s.count(old)}")
        s = s.replace(old, new)
        if rel.endswith("g_main.c") and INCLUDE not in s:
            s += INCLUDE
        open(p, "w", newline="", encoding="latin-1").write(s)
    with open(os.path.join(hook_dir, "ufa_hook.c"), encoding="latin-1", newline="") as f:
        src = f.read().replace("\r\n", "\n")
    open(os.path.join(root, "source/game/ufa_hook.c"), "w", newline="", encoding="latin-1").write(src)
    print("applied")


main()
