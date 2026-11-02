"""Apply (or revert) the UFA hook for Eidolon and build qagame.qvm.

Never touches the pristine download. Source of truth is the GPL mod source unpacked at
D:\\fps-slr\\adapters\\work\\R62309\\src (from modsource.rar). The patched copy is built in
D:\\fps-slr\\adapters\\work\\R62309\\build and the QVM is installed into the working game copy
D:\\fps-slr\\adapters\\work\\R62309\\game\\ufamod\\vm\\qagame.qvm (a separate fs_game folder, so
the shipped base/content.rv2 is never modified).

Usage (Windows python, from anywhere):
    python apply_hook.py build          # patch + compile + install
    python apply_hook.py stock          # compile the UNPATCHED source (sanity check vs shipped QVM)
    python apply_hook.py revert         # delete the installed ufamod folder and the build tree

Every hook is guarded by the cvar ufa_enable (default 0): with it off, the module runs the stock
code path (each hook returns at its first line).
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

WORK = Path(r"D:\fps-slr\adapters\work\R62309")
SRC = WORK / "src"
BUILD = WORK / "build"
GAME = WORK / "game"
MOD = GAME / "ufamod"
HERE = Path(__file__).resolve().parent

FILES = ["g_main", "bg_misc", "bg_lib", "bg_pmove", "bg_slidemove", "q_math", "q_shared",
         "ai_dmnet", "ai_dmq3", "ai_main", "ai_chat", "ai_cmd", "ai_team", "g_active",
         "g_arenas", "g_bot", "g_client", "g_cmds", "g_combat", "g_items", "g_mem", "g_misc",
         "g_missile", "g_mover", "g_session", "g_spawn", "g_svcmds", "g_target", "g_team",
         "g_trigger", "g_utils", "g_weapon", "ai_vcmd"]
# q3asm order copied from game.q3asm (g_syscalls comes from the hand-written .asm)
ASM_ORDER = ["g_main", "..\\g_syscalls", "bg_misc", "bg_lib", "bg_pmove", "bg_slidemove",
             "q_math", "q_shared", "ai_dmnet", "ai_dmq3", "ai_team", "ai_main", "ai_chat",
             "ai_cmd", "ai_vcmd", "g_active", "g_arenas", "g_bot", "g_client", "g_cmds",
             "g_combat", "g_items", "g_mem", "g_misc", "g_missile", "g_mover", "g_session",
             "g_spawn", "g_svcmds", "g_target", "g_team", "g_trigger", "g_utils", "g_weapon"]

PROTO = """
/* UFA hook prototypes (guarded by cvar ufa_enable, see ufa_hook.c) */
void UFA_Init(int restart);
void UFA_Frame(void);
void UFA_OnDamage(gentity_t *targ, gentity_t *attacker, int take, int mod);
void UFA_OnDeath(gentity_t *self, gentity_t *attacker, int mod);
void UFA_OnFire(gentity_t *ent);
void UFA_OnPickup(gentity_t *item, gentity_t *other);
void UFA_OnSpawn(gentity_t *ent);
float *UFA_SpawnAvoid(float *origin);
int UFA_IsAgentClient(int client);
void UFA_AgentUsercmd(int client, usercmd_t *uc, int time);
int UFA_FirstBotTime(int time);
void UFA_BotRestart(int restart);
"""

# (file, anchor text that must occur exactly once, replacement)
PATCHES = [
    ("g_local.h", "#include \"g_team.h\" // teamplay specific stuff",
     "#include \"g_team.h\" // teamplay specific stuff"),  # anchor check only, proto appended
    ("g_main.c", "\tG_RegisterCvars();\n\n\tG_ProcessIPBans();",
     "\tG_RegisterCvars();\n\tUFA_Init(restart);\n\n\tG_ProcessIPBans();"),
    ("g_main.c", "\t\ttrap_Cvar_Set(\"g_listEntity\", \"0\");\n\t}\n}",
     "\t\ttrap_Cvar_Set(\"g_listEntity\", \"0\");\n\t}\n\tUFA_Frame();\n}"),
    ("g_combat.c", "\t// do the damage\n\tif (take) {",
     "\tUFA_OnDamage(targ, attacker, take, mod);\n\t// do the damage\n\tif (take) {"),
    ("g_combat.c", "\tif ( self->client->ps.pm_type == PM_DEAD ) {\n\t\treturn;\n\t}\n",
     "\tif ( self->client->ps.pm_type == PM_DEAD ) {\n\t\treturn;\n\t}\n"
     "\tUFA_OnDeath(self, attacker, meansOfDeath);\n"),
    ("g_weapon.c", "void FireWeapon( gentity_t *ent ) {\n",
     "void FireWeapon( gentity_t *ent ) {\n\tUFA_OnFire(ent);\n"),
    ("g_items.c", "\tG_LogPrintf( \"Item: %i %s\\n\", other->s.number, ent->item->classname );\n",
     "\tG_LogPrintf( \"Item: %i %s\\n\", other->s.number, ent->item->classname );\n"
     "\tUFA_OnPickup(ent, other);\n"),
    ("g_client.c", "\t// run the presend to set anything else\n\tClientEndFrame( ent );\n\n"
     "\t// clear entity state values\n\tBG_PlayerStateToEntityState( &client->ps, &ent->s, qtrue );\n}",
     "\t// run the presend to set anything else\n\tClientEndFrame( ent );\n\n"
     "\t// clear entity state values\n\tBG_PlayerStateToEntityState( &client->ps, &ent->s, qtrue );\n"
     "\tUFA_OnSpawn(ent);\n}"),
    ("g_client.c", "\t\t\t\tspawnPoint = SelectSpawnPoint ( \n\t\t\t\t\tclient->ps.origin, \n",
     "\t\t\t\tspawnPoint = SelectSpawnPoint ( \n\t\t\t\t\tUFA_SpawnAvoid(client->ps.origin), \n"),
    ("ai_main.c", "\tBotSetupDeathmatchAI();\n\n\treturn qtrue;",
     "\tUFA_BotRestart(restart);\n\tBotSetupDeathmatchAI();\n\n\treturn qtrue;"),
    ("ai_main.c", "\telapsed_time = time - local_time;\n",
     "\tif (!local_time) local_time = UFA_FirstBotTime(time);\n\telapsed_time = time - local_time;\n"),
    ("ai_main.c", "\t\tBotUpdateInput(botstates[i], time, elapsed_time);\n"
     "\t\ttrap_BotUserCommand(botstates[i]->client, &botstates[i]->lastucmd);",
     "\t\tif (UFA_IsAgentClient(botstates[i]->client)) {\n"
     "\t\t\tUFA_AgentUsercmd(botstates[i]->client, &botstates[i]->lastucmd, time);\n"
     "\t\t} else {\n"
     "\t\tBotUpdateInput(botstates[i], time, elapsed_time);\n"
     "\t\t}\n"
     "\t\ttrap_BotUserCommand(botstates[i]->client, &botstates[i]->lastucmd);"),
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def copy_tree() -> None:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    ign = shutil.ignore_patterns("Release", "vm", "*.obj", "*.ncb", "*.pk3", "*.qvm")
    for sub in ("game", "cgame", "ui"):
        shutil.copytree(SRC / "code" / sub, BUILD / "code" / sub, ignore=ign)
    shutil.copytree(SRC / "ui", BUILD / "ui", ignore=ign)   # ai_dmnet.c includes ../../ui/menudef.h


def patch() -> None:
    gd = BUILD / "code" / "game"
    for fname, anchor, repl in PATCHES:
        p = gd / fname
        t = p.read_text(encoding="latin-1").replace("\r\n", "\n")
        n = t.count(anchor)
        if n != 1:
            raise SystemExit(f"anchor in {fname} found {n} times: {anchor[:60]!r}")
        t = t.replace(anchor, repl)
        if fname == "g_local.h":
            t = t + PROTO
        p.write_text(t, encoding="latin-1", newline="\n")
    shutil.copy2(HERE / "ufa_hook.c", gd / "ufa_hook.c")


def compile_qvm(files: list[str], asm_order: list[str]) -> Path:
    gd = BUILD / "code" / "game"
    vm = gd / "vm"
    vm.mkdir(exist_ok=True)
    binp = SRC / "bin"
    env = dict(__import__("os").environ)
    env["PATH"] = str(binp) + ";" + env.get("PATH", "")
    env.pop("LIBRARY", None)
    env.pop("INCLUDE", None)
    for f in files:
        cmd = [str(binp / "lcc.exe"), "-DQ3_VM", "-S", "-Wf-target=bytecode", "-Wf-g",
               "-I..\\..\\cgame", "-I..\\..\\game", "-I..\\..\\ui", f"..\\{f}.c"]
        r = subprocess.run(cmd, cwd=vm, env=env, capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f"lcc failed on {f}:\n{r.stdout}\n{r.stderr}")
        if r.stderr.strip():
            # keep warnings visible but short
            print(f"[{f}] " + r.stderr.strip().splitlines()[0])
    (gd / "game_ufa.q3asm").write_text("-o \"qagame\"\n" + "\n".join(asm_order) + "\n")
    r = subprocess.run([str(binp / "q3asm.exe"), "-f", "..\\game_ufa"], cwd=vm, env=env,
                       capture_output=True, text=True)
    print(r.stdout[-600:])
    if r.returncode != 0:
        raise SystemExit("q3asm failed:\n" + r.stderr)
    out = vm / "qagame.qvm"
    if not out.exists():
        raise SystemExit("no qagame.qvm produced")
    return out


# The closed engine's botlib draws from the exe's static C runtime rand (state at VA 0x4dc330), and
# the module cannot reach that state. The game syscall G_REAL_TIME is unused by the module, so its
# handler at VA 0x433fd4 becomes srand(raw arg). The patch goes to eidolon_ufa.exe in the working
# copy, the shipped eidolon.exe is left alone. File offset equals RVA in .text.
EXE_OFF = 0x33fd4
EXE_OLD = bytes.fromhex("8b4604" "50" "e813960000" "83c404" "5f" "5e")
EXE_NEW = bytes.fromhex("8b4604" "a330c34d00" "33c0" "5f" "5e" "c3" "90")


def patch_exe() -> None:
    src = GAME / "eidolon.exe"
    b = bytearray(src.read_bytes())
    if bytes(b[EXE_OFF:EXE_OFF + len(EXE_OLD)]) != EXE_OLD or len(EXE_OLD) != len(EXE_NEW):
        raise SystemExit("eidolon.exe does not match the expected G_REAL_TIME handler")
    b[EXE_OFF:EXE_OFF + len(EXE_NEW)] = EXE_NEW
    (GAME / "eidolon_ufa.exe").write_bytes(b)
    print("exe", sha(src), "->", sha(GAME / "eidolon_ufa.exe"))


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "build"
    if mode == "revert":
        shutil.rmtree(MOD, ignore_errors=True)
        shutil.rmtree(BUILD, ignore_errors=True)
        (GAME / "eidolon_ufa.exe").unlink(missing_ok=True)
        subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "rm", "-rf", "/var/tmp/ufa_R62309",
                        "/tmp/ufa_R62309"], check=False)
        print("reverted")
        return
    copy_tree()
    if mode == "stock":
        q = compile_qvm(FILES, ASM_ORDER)
        print("stock qvm", q.stat().st_size, sha(q))
        return
    patch()
    q = compile_qvm(FILES + ["ufa_hook"], ASM_ORDER + ["ufa_hook"])
    (MOD / "vm").mkdir(parents=True, exist_ok=True)
    shutil.copy2(q, MOD / "vm" / "qagame.qvm")
    print("installed", MOD / "vm" / "qagame.qvm", q.stat().st_size, sha(q))
    patch_exe()


if __name__ == "__main__":
    main()
