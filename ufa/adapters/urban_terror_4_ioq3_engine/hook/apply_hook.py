#!/usr/bin/env python3
"""Install the UFA Urban Terror engine hook into a WORKING COPY of ioq3-for-UrbanTerror-4.

Usage: python3 apply_hook.py <engine-root> [--revert]

Exact string edits, each asserted to match once. Nothing is injected. The hook is a
pure addition plus guards that are stock while the cvar thesis_port is unset. The
closed game module (zUrT43_qvm.pk3) is never touched.
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

EDITS = [
    ("code/server/server.h",
     "void\t\tSV_BotFrame( int time );\n",
     "void\t\tSV_BotFrame( int time );\n\n"
     "// THESIS-UFA (thesis_ctl.c): inert unless the cvar thesis_port is > 0.\n"
     "int  ThesisCtl_Enabled(void);\n"
     "int  ThesisCtl_Seed(int fallback);\n"
     "int  ThesisCtl_Millis(int real);\n"
     "int  ThesisCtl_RealTime(qtime_t *qt, int real);\n"
     "void ThesisCtl_LogTap(const void *data, int len);\n"
     "void ThesisCtl_Step(int frameMsec);\n",
     "declare hook entry points"),
    ("code/server/sv_main.c",
     "\tif ( com_dedicated->integer && sv.timeResidual < frameMsec ) {\n",
     "\tif ( ThesisCtl_Enabled() ) {\n\t\tsv.timeResidual = frameMsec;\t// THESIS-UFA: lockstep, the wall clock does not pace\n\t}\n"
     "\tif ( com_dedicated->integer && sv.timeResidual < frameMsec ) {\n",
     "lockstep ignores the wall clock"),
    ("code/server/sv_main.c",
     "\tif (com_dedicated->integer) SV_BotFrame (sv.time);\n\n\t// run the game simulation in chunks\n"
     "\twhile ( sv.timeResidual >= frameMsec ) {\n",
     "\tif ( ThesisCtl_Enabled() ) {\n\t\tThesisCtl_Step( frameMsec );\t// THESIS-UFA: one whole control step\n\t\tsv.timeResidual = 0;\n\t}\n"
     "\tif (com_dedicated->integer && !ThesisCtl_Enabled()) SV_BotFrame (sv.time);\n\n\t// run the game simulation in chunks\n"
     "\twhile ( sv.timeResidual >= frameMsec ) {\n",
     "control step replaces the frame loop"),
    ("code/server/sv_game.c",
     "\tcase G_MILLISECONDS:\n\t\treturn Sys_Milliseconds();\n",
     "\tcase G_MILLISECONDS:\n\t\treturn ThesisCtl_Millis( Sys_Milliseconds() );\t// THESIS-UFA\n",
     "virtual QVM clock"),
    ("code/server/sv_game.c",
     "\tcase G_REAL_TIME:\n\t\treturn Com_RealTime( VMA(1) );\n",
     "\tcase G_REAL_TIME:\n\t\treturn ThesisCtl_RealTime( VMA(1), Com_RealTime( VMA(1) ) );\t// THESIS-UFA\n",
     "virtual QVM calendar"),
    ("code/server/sv_game.c",
     "\tcase G_FS_WRITE:\n\t\tFS_Write( VMA(1), args[2], args[3] );\n",
     "\tcase G_FS_WRITE:\n\t\tThesisCtl_LogTap( VMA(1), args[2] );\t// THESIS-UFA\n\t\tFS_Write( VMA(1), args[2], args[3] );\n",
     "log tap"),
    ("code/server/sv_game.c",
     "\tVM_Call (gvm, GAME_INIT, sv.time, Com_Milliseconds(), restart);\n",
     "\tVM_Call (gvm, GAME_INIT, sv.time, ThesisCtl_Seed( Com_Milliseconds() ), restart);\t// THESIS-UFA\n",
     "pin the QVM seed"),
    ("Makefile",
     "  $(B)/ded/sv_world.o \\\n",
     "  $(B)/ded/sv_world.o \\\n  $(B)/ded/thesis_ctl.o \\\n",
     "add the hook to the dedicated object list"),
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
        dst = os.path.join(root, "code", "server", name)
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
    if not os.path.isfile(os.path.join(a.root, "code", "server", "sv_main.c")):
        sys.exit("not an engine root: " + a.root)
    sys.exit(0 if apply(a.root, a.revert) else 1)


if __name__ == "__main__":
    main()
