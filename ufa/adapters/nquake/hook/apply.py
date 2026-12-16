"""Apply or revert the UFA hook on working copies of mvdsv and KTX. The pristine game is never written.

    python ufa/adapters/nquake/hook/apply.py apply    clone if missing, patch, build, assemble data
    python ufa/adapters/nquake/hook/apply.py revert   delete the working copies, data and WSL build

Every edit sits under #ifdef UFA_HOOK, and the hook is armed only when UFA_PORT is set.
Runs on Windows and drives WSL for the build.
"""
import pathlib, re, shutil, subprocess, sys

HERE = pathlib.Path(__file__).resolve().parent
WORK = pathlib.Path(r"D:\fps-slr\adapters\work\R63090")
GAME = pathlib.Path(r"D:\fps-slr\games\R63090-nquake\game")
WSL_WORK = "/mnt/d/fps-slr/adapters/work/R63090"
WSL_BUILD = "/root/ufa-R63090"
MVDSV_COMMIT = "ada2a9e"
KTX_COMMIT = "ff2472f"
EZQUAKE_COMMIT = "6601c7ca"


def wsl(script: str, timeout: int = 900) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True,
                       text=True, timeout=timeout)
    if r.returncode:
        raise SystemExit(r.stdout[-2000:] + r.stderr[-2000:])
    return r.stdout


def rd(path: pathlib.Path) -> str:
    return path.read_bytes().decode("utf-8", "surrogateescape")


def wr(path: pathlib.Path, s: str) -> None:
    path.write_bytes(s.encode("utf-8", "surrogateescape"))


def sub(path: pathlib.Path, old: str, new: str, count: int = 1) -> None:
    s = rd(path)
    if new in s:
        return
    nl = "\r\n" if "\r\n" in s else "\n"
    old, new = old.replace("\n", nl), new.replace("\n", nl)
    if old not in s:
        raise SystemExit(f"patch anchor missing in {path}: {old!r}")
    wr(path, s.replace(old, new, count))


def patch() -> None:
    ktx = WORK / "ktx"
    src = ktx / "src"
    shutil.copy(HERE / "ufa_hook.c", src / "ufa_hook.c")
    sub(ktx / "CMakeLists.txt", '\t"${DIR_SRC}/admin.c"\n', '\t"${DIR_SRC}/ufa_hook.c"\n\t"${DIR_SRC}/admin.c"\n')
    sub(src / "g_main.c", "\t\t\tG_InitGame(arg0, arg1);\n",
        "#ifdef UFA_HOOK\n\t\t\t{ extern void ufa_init(void); ufa_init(); }\n#endif\n\t\t\tG_InitGame(arg0, arg1);\n")
    sub(src / "g_main.c", "\t\t\t\textern void BotStartFrame(void);\n\n\t\t\t\tif (bots_enabled())\n\t\t\t\t{\n\t\t\t\t\tBotStartFrame();\n\t\t\t\t}\n",
        "\t\t\t\textern void BotStartFrame(void);\n\n#ifdef UFA_HOOK\n\t\t\t\t{ extern void ufa_boundary(void); ufa_boundary(); }\n#endif\n"
        "\t\t\t\tif (bots_enabled())\n\t\t\t\t{\n\t\t\t\t\tBotStartFrame();\n\t\t\t\t}\n"
        "#ifdef UFA_HOOK\n\t\t\t\t{ extern void ufa_end_frame(void); ufa_end_frame(); }\n#endif\n")
    sub(src / "bot_commands.c", "\t\t\t// Logic that gets called every frame for every frogbot\n\t\t\tif (self->isBot)\n\t\t\t{\n",
        "#ifdef UFA_HOOK\n\t\t\t{\n\t\t\t\textern int ufa_is_agent(gedict_t *);\n\t\t\t\textern void ufa_agent_cmd(gedict_t *);\n"
        "\t\t\t\tif (ufa_is_agent(self))\n\t\t\t\t{\n\t\t\t\t\tufa_agent_cmd(self);\n\t\t\t\t\tcontinue;\n\t\t\t\t}\n\t\t\t}\n#endif\n"
        "\t\t\t// Logic that gets called every frame for every frogbot\n\t\t\tif (self->isBot)\n\t\t\t{\n")
    sub(src / "bot_botthink.c", "void BotsThinkTime(gedict_t *self)\n{\n",
        "void BotsThinkTime(gedict_t *self)\n{\n#ifdef UFA_HOOK\n\t{ extern int ufa_is_agent(gedict_t *); if (ufa_is_agent(self)) return; }\n#endif\n")
    # 2026-12-16: the engine calls BotBlocked for every client in a bot slot after a blocked move; for our agent it replaced the command
    sub(src / "bot_blocked.c", "void BotBlocked(void)\n{\n",
        "void BotBlocked(void)\n{\n#ifdef UFA_HOOK\n\t{ extern int ufa_is_agent(gedict_t *); if (ufa_is_agent(self)) return; }\n#endif\n")
    sub(src / "combat.c", "\t\ttarg->s.v.health -= take;\n",
        "\t\ttarg->s.v.health -= take;\n#ifdef UFA_HOOK\n\t\t{ extern void ufa_on_damage(gedict_t *, gedict_t *, float, float); ufa_on_damage(targ, attacker, take, save); }\n#endif\n")
    sub(src / "combat.c", "\tgedict_t *oself;\n\n#ifdef BOT_SUPPORT\n\tBotPlayerKilledEvent(targ, attacker, inflictor);\n",
        "\tgedict_t *oself;\n\n#ifdef UFA_HOOK\n\t{ extern void ufa_on_killed(gedict_t *, gedict_t *); ufa_on_killed(targ, attacker); }\n#endif\n#ifdef BOT_SUPPORT\n\tBotPlayerKilledEvent(targ, attacker, inflictor);\n")
    sub(src / "weapons.c", "\tself->lastwepfired = self->s.v.weapon;\n\n\ttrap_makevectors(self->s.v.v_angle);\t// calculate forward angle for velocity\n",
        "\tself->lastwepfired = self->s.v.weapon;\n#ifdef UFA_HOOK\n\t{ extern void ufa_on_fired(gedict_t *); ufa_on_fired(self); }\n#endif\n\n\ttrap_makevectors(self->s.v.v_angle);\t// calculate forward angle for velocity\n")
    items = src / "items.c"
    s = rd(items)
    if "ufa_on_pickup" not in s:
        nl = "\r\n" if "\r\n" in s else "\n"
        s = s.replace('stuffcmd(other, "bf\\n");', "UFA_PICKUP(); stuffcmd(other, \"bf\\n\");")
        s = (f"#ifdef UFA_HOOK{nl}extern void ufa_on_pickup(struct gedict_s *, struct gedict_s *);{nl}"
             f"#define UFA_PICKUP() ufa_on_pickup(other, self){nl}#else{nl}#define UFA_PICKUP() ((void)0){nl}#endif{nl}") + s
        wr(items, s)
    sub(WORK / "mvdsv" / "src" / "sv_sys_unix.c", "\t\tcurtime = newtime;\n\t\tSV_Frame (time1);\n\n\t\t// extrasleep",
        "#ifdef UFA_HOOK\n\t\t// Lockstep: the frame time is fixed. 1e-9 keeps SV_RunBots from skipping on float rounding.\n"
        "\t\tif (getenv(\"UFA_PORT\"))\n\t\t\ttime1 = (double)(1.0f / 75.0f) + 1e-9;\n#endif\n"
        "\t\tcurtime = newtime;\n\t\tSV_Frame (time1);\n\n\t\t// extrasleep")


def apply() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    for name, url, commit in (("mvdsv", "https://github.com/QW-Group/mvdsv.git", MVDSV_COMMIT),
                              ("ktx", "https://github.com/QW-Group/ktx.git", KTX_COMMIT)):
        if not (WORK / name).exists():
            wsl(f"cd {WSL_WORK} && git clone -q {url} {name} && cd {name} && git checkout -q {commit}")
    patch()
    wsl(f"""set -e; mkdir -p {WSL_BUILD}; cd {WSL_BUILD}
cmake -S {WSL_WORK}/mvdsv -B b-mvdsv -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS=-DUFA_HOOK >/dev/null
ninja -C b-mvdsv | tail -1
cmake -S {WSL_WORK}/ktx -B b-ktx -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS=-DUFA_HOOK >/dev/null
ninja -C b-ktx | tail -1
G={WSL_WORK.replace('adapters/work/R63090', 'games/R63090-nquake/game')}
mkdir -p data/id1 data/qw/maps
cp -u $G/id1/pak0.pak $G/id1/gpl_maps.pk3 data/id1/
python3 -m zipfile -e $G/qw/ktx.pk3 data/qw
python3 -m zipfile -e $G/id1/gpl_maps.pk3 data/id1
cp -u $G/qw/maps/*.bsp data/qw/maps/
cp b-ktx/qwprogs.so data/qw/qwprogs.so
cp b-mvdsv/mvdsv data/mvdsv
""")
    # The screenshot client: ezQuake built from source, because the shipped Linux binary needs
    # libraries Ubuntu 24.04 lacks and the shipped Windows binary draws black off screen.
    if not (WORK / "ezquake-source").exists():
        wsl(f"cd {WSL_WORK} && git clone -q https://github.com/QW-Group/ezquake-source.git ezquake-source "
            f"&& cd ezquake-source && git checkout -q {EZQUAKE_COMMIT} && git submodule update --init src/qwprot")
    wsl(f"""set -e; cd {WSL_BUILD}
apt-get install -y --no-install-recommends libsdl2-dev libspeex-dev libspeexdsp-dev libsndfile1-dev libfreetype-dev libjansson-dev libgl-dev libglu1-mesa-dev libxxf86vm-dev libcurl4-openssl-dev >/dev/null
cmake -S {WSL_WORK}/ezquake-source -B b-ez -G Ninja -DCMAKE_BUILD_TYPE=Release -DUSE_SYSTEM_LIBS=ON -DENABLE_LTO=OFF >/dev/null
nice ninja -C b-ez | tail -1
G={WSL_WORK.replace('adapters/work/R63090', 'games/R63090-nquake/game')}
mkdir -p ezquake client/id1 client/qw client/ezquake
cp b-ez/ezquake-linux-x86_64 ezquake/
cp -u $G/id1/pak0.pak $G/id1/gpl_maps.pk3 client/id1/
cp -u $G/qw/*.pk3 client/qw/
cp -ru $G/qw/maps client/qw/
cp -u $G/ezquake/ezquake.pk3 client/ezquake/
""", timeout=1800)
    print("applied")


def revert() -> None:
    wsl(f"rm -rf {WSL_BUILD}")
    for name in ("mvdsv", "ktx", "ezquake-source"):
        shutil.rmtree(WORK / name, ignore_errors=True)
    print("reverted")


if __name__ == "__main__":
    {"apply": apply, "revert": revert}[sys.argv[1]]()
