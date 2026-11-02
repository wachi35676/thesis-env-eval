r"""Rebuild the working copy of the engine from the pristine source and apply the UFA changes.

Run with any Python 3 (Windows or WSL). It only writes under the study work folder of R61857.
Stage 1, port: libpng 1.6 accessors, renamed jpeg_mem_src, no root check, makefile fixes.
Stage 2, hook: every other change is compiled only under -DUFA_HOOK and does nothing at run time
unless the environment variable UFA_HOOK_PORT is set.
"""
from __future__ import annotations
import shutil
import sys
from pathlib import Path

IS_NT = sys.platform == "win32"
BASE = Path(r"D:\fps-slr\adapters\work\R61857") if IS_NT else Path("/mnt/d/fps-slr/adapters/work/R61857")
PRISTINE = Path(r"D:\fps-slr\games\R61857-paintball2\src\trunk\paintball2") if IS_NT else \
    Path("/mnt/d/fps-slr/games/R61857-paintball2/src/trunk/paintball2")
HOOK = Path(__file__).resolve().parent
ENG = BASE / "engine"
TAB = "\t"
BS = "\\"
NL = "\n"


def sub(rel: str, pairs: list[tuple[str, str]]) -> None:
    p = ENG / rel
    s = p.read_bytes().decode("latin-1")
    crlf = "\r\n" in s and not rel.endswith("makefile")
    for a, b in pairs:
        a2 = a.replace(NL, "\r\n") if crlf else a
        b2 = b.replace(NL, "\r\n") if crlf else b
        if a2 not in s:
            raise SystemExit(f"{rel}: pattern not found: {a[:60]!r}")
        s = s.replace(a2, b2)
    p.write_bytes(s.encode("latin-1"))


def port() -> None:
    sub("ref_gl/gl_image.c", [
        ("info_ptr->height", "png_get_image_height(png_ptr, info_ptr)"),
        ("info_ptr->width", "png_get_image_width(png_ptr, info_ptr)"),
        ("info_ptr->color_type", "png_get_color_type(png_ptr, info_ptr)"),
        ("info_ptr->bit_depth", "png_get_bit_depth(png_ptr, info_ptr)"),
        ("png_set_gray_1_2_4_to_8", "png_set_expand_gray_1_2_4_to_8"),
        ("if ((png_check_sig(PngFileBuffer.Buffer, 8)) == 0)", "if (png_sig_cmp(PngFileBuffer.Buffer, 0, 8) != 0)"),
        ("void jpeg_mem_src(j_decompress_ptr cinfo, byte *mem, int len)",
         "void pb2_jpeg_mem_src(j_decompress_ptr cinfo, byte *mem, int len)"),
        ("jpeg_mem_src(&cinfo, rawdata, rawsize);", "pb2_jpeg_mem_src(&cinfo, rawdata, rawsize);"),
    ])
    sub("linux/sys_linux.c", [
        (TAB + "if (getuid() == 0 || geteuid() == 0) " + NL + TAB + TAB +
         'Sys_Error("Paintball 2 does not run as root for security reasons.");',
         TAB + "/* UFA port: run as root inside WSL under Xvfb, nothing exposed */"),
    ])
    stats = "$(BUILDDIR)/client/cl_stats.o"
    demo = "$(BUILDDIR)/client/cl_demoplayer.o"
    hook = "$(BUILDDIR)/client/ufa_hook.o"
    hookc = "$(BUILDDIR)/client/ufa_cl.o"
    sub("makefile", [
        (f"$(BUILDDIR)/client/vid_common.o{TAB}  {stats} {BS}",
         f"$(BUILDDIR)/client/vid_common.o{TAB}  {stats} {BS}{NL}{TAB}{demo} {hook} {hookc} {BS}"),
        (f"{stats} :      $(CLIENT_DIR)/cl_stats.c;{TAB}{TAB}$(DO_CC)",
         f"{stats} :      $(CLIENT_DIR)/cl_stats.c;{TAB}{TAB}$(DO_CC){NL}"
         f"{demo} : $(CLIENT_DIR)/cl_demoplayer.c;{TAB}$(DO_CC){NL}"
         f"{hook} : $(COMMON_DIR)/ufa_hook.c;{TAB}$(DO_CC){NL}"
         f"{hookc} : $(COMMON_DIR)/ufa_cl.c;{TAB}$(DO_CC)"),
        (f"{TAB}$(CC) $(CFLAGS) -o $@ $(PB2_OBJS) $(CD_OBJS) $(PB2_AS_OBJS) $(LDFLAGS)",
         f"{TAB}$(CC) $(CFLAGS) -no-pie -Wl,--dynamic-list=ufa_dynlist.txt -o $@ $(PB2_OBJS) $(CD_OBJS) $(PB2_AS_OBJS) $(LDFLAGS)"),
    ])


def hook() -> None:
    shutil.copy(HOOK / "ufa_hook.c", ENG / "qcommon" / "ufa_hook.c")
    shutil.copy(HOOK / "ufa_cl.c", ENG / "qcommon" / "ufa_cl.c")
    (ENG / "ufa_dynlist.txt").write_text(
        "{ T_Damage; fire_paintball; Killed; gettimeofday; time; gethostbyname; connect; sendto; UFA_SetBotImport; UFA_BotEvent; ufa_active; ufa_vtime; };\n")
    sub("linux/sys_linux.c", [
        (TAB + "Qcommon_Init(argc, argv);" + NL,
         "#ifdef UFA_HOOK" + NL + TAB + "{ extern int ufa_active; if (getenv(\"UFA_HOOK_PORT\")) ufa_active = 1; }" + NL +
         "#endif" + NL + TAB + "Qcommon_Init(argc, argv);" + NL +
         "#ifdef UFA_HOOK" + NL + TAB + "{ extern void UFA_Main(char **); if (getenv(\"UFA_HOOK_PORT\")) UFA_Main(argv); }" + NL +
         "#endif" + NL),
        (TAB + 'GetGameAPI = (void *)dlsym(game_library, "GetGameAPI");',
         "#ifdef UFA_HOOK" + NL + TAB + "{ extern void UFA_GameLoaded(void *); UFA_GameLoaded(game_library); }" + NL +
         "#endif" + NL + TAB + 'GetGameAPI = (void *)dlsym(game_library, "GetGameAPI");'),
    ])
    sub("linux/q_shlinux.c", [
        (TAB + "gettimeofday(&tp, &tzp);" + NL + TAB + NL + TAB + "if (!secbase)",
         "#ifdef UFA_HOOK" + NL + TAB + "{ extern int ufa_active, ufa_vtime; if (ufa_active) { curtime = ufa_vtime; return curtime; } }" + NL +
         "#endif" + NL + TAB + "gettimeofday(&tp, &tzp);" + NL + TAB + NL + TAB + "if (!secbase)"),
    ])
    sub("client/cl_input.c", [
        (TAB + "CL_FinishMove(&cmd);" + NL,
         TAB + "CL_FinishMove(&cmd);" + NL + "#ifdef UFA_HOOK" + NL +
         TAB + "{ extern void UFA_OverrideCmd(usercmd_t *); UFA_OverrideCmd(&cmd); }" + NL + "#endif" + NL),
    ])
    sub("client/cl_main.c", [
        (TAB + "SCR_UpdateScreen();" + NL + NL + TAB + "if (host_speeds->value)" + NL + TAB + TAB + "time_after_ref",
         "#ifdef UFA_HOOK" + NL + TAB + "{ extern int ufa_norender; if (!ufa_norender) SCR_UpdateScreen(); }" + NL +
         "#else" + NL + TAB + "SCR_UpdateScreen();" + NL + "#endif" + NL + NL + TAB + "if (host_speeds->value)" + NL + TAB + TAB + "time_after_ref"),
    ])
    sub("bots/bot_main.c", [
        (TAB + TAB + "bi = *import;" + NL + TAB + "}" + NL,
         TAB + TAB + "bi = *import;" + NL + "#ifdef UFA_HOOK" + NL +
         TAB + TAB + "{ extern void UFA_SetBotImport(void *) __attribute__((weak)); if (UFA_SetBotImport) UFA_SetBotImport(&bi); }" + NL +
         "#endif" + NL + TAB + "}" + NL),
    ])
    sub("bots/bot_event.c", [
        ("void BotHandleGameEvent (game_event_t event, edict_t *ent, void *data1, void *data2)" + NL + "{" + NL,
         "void BotHandleGameEvent (game_event_t event, edict_t *ent, void *data1, void *data2)" + NL + "{" + NL +
         "#ifdef UFA_HOOK" + NL + TAB + "{ extern void UFA_BotEvent(int, edict_t *, void *, void *) __attribute__((weak)); if (UFA_BotEvent) UFA_BotEvent(event, ent, data1, data2); }" + NL +
         "#endif" + NL),
    ])


def main() -> None:
    if ENG.exists():
        shutil.rmtree(ENG)
    shutil.copytree(PRISTINE, ENG, ignore=shutil.ignore_patterns("build_release", "win32", "xfire", ".git"))
    port()
    hook()
    print("ok", ENG)


if __name__ == "__main__":
    main()
