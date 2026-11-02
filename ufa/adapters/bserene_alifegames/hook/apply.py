"""Build the UFA working copy of bSerene. Never touches the pristine download.

    python apply.py          copy the data, patch Winmain.cpp, build Game_ufa.exe
    python apply.py revert   delete the working copy

Pristine source: D:\\fps-slr\\games\\R63008-bserene\\ (bin = data, src = code).
Working copy   : D:\\fps-slr\\adapters\\work\\R63008\\game\\.
Compiler       : i686-w64-mingw32-g++ in WSL Ubuntu. Run time needs no WSL and no DirectX.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R63008-bserene")
WORK = Path(r"D:\fps-slr\adapters\work\R63008\game")
WSL_WORK = "/mnt/d/fps-slr/adapters/work/R63008/game"
EXE = WORK / "Game_ufa.exe"

# (old, new, how many) applied in order to Winmain.cpp with line ends normalised to \n.
# Group 1 lets a modern compiler accept 1998 Visual C++. Group 2 is the hook itself.
# Group 3 fixes scanf calls whose format is wider than the variable (they overrun on a
# modern stack layout). None of them changes a game rule.
PATCHES: list[tuple[str, str, int]] = []


def P(old: str, new: str, n: int = 1) -> None:
    PATCHES.append((old, new, n))


# ---- group 2: hook attachment points
P("#include <conio.h>", "#include <conio.h>\n#include \"ufa_hook.h\"")
P("     lpszCmdParam = lpszCmdParam;\n", "     return UfaMain();\n     lpszCmdParam = lpszCmdParam;\n")
# one pump call per pass of the game's own main loop
P("     while(1)\n\n     {\n\n\t\t if((PeekMessage(&msg, NULL,0,0,PM_NOREMOVE)) && (g_playTime > 0))",
  "     while(1)\n\n     {\n\n\t\t UfaPump();\n\n\t\t if((PeekMessage(&msg, NULL,0,0,PM_NOREMOVE)) && (g_playTime > 0))")
# yaw. The keyboard path is all or nothing, the shipped joystick path is analog through this
# same Player::Turn call, and UfaSetAction clamps the rate to the shipped maximum.
P("\t\t\t\t\tif((GetAsyncKeyState(VK_CONTROL)) && (g_playTime > 0.01))\n",
  "\t\t\t\t\tif(g_ufaTurnRate != 0)\n\t\t\t\t\t\ttheWorld->m_Players[theWorld->activePlayer].Turn((D3DVALUE)g_ufaTurnRate);\n"
  "\t\t\t\t\tif((GetAsyncKeyState(VK_CONTROL)) && (g_playTime > 0.01))\n")
# the frame: keep World::Render (it advances agitated crystals), drop surfaces and text
P("BOOL RenderScene()\n\n{\n", "BOOL RenderScene()\n\n{\n\ttheWorld->Render();\n\treturn TRUE;\n")
# private fields the observation needs
P("\tSHORT ShowBossType()", "\tD3DVALUE UfaHealth()\t\t\t{return(health);}\n\tD3DVALUE UfaPosY()\t\t\t{return(posY);}\n\tD3DVALUE UfaAngle()\t\t\t{return(angle);}\n\tSHORT ShowBossType()", 1)
P("\tint  ShowPlayerNumber()", "\tD3DVALUE UfaAngle()\t\t\t{return(angle);}\n\tD3DVALUE UfaReload()\t\t\t{return(reloadTime);}\n\tint  ShowPlayerNumber()", 1)
# events
P("\t\tpNewProj->SetShooterNumber(playerNumber);\n\n\t\treloadTime = TIMEFORRELOAD;\n\n\t\tenergy = energy - ENERGYNEEDFORSHOT;\n",
  "\t\tpNewProj->SetShooterNumber(playerNumber);\n\n\t\treloadTime = TIMEFORRELOAD;\n\n\t\tenergy = energy - ENERGYNEEDFORSHOT;\n\t\tUfaShotFired(playerNumber , energy);\n")
P("\t\t\tMonster* pMonsterHit = theWorld->HitMonster(monstNumber , isDead ,\n\n\t\t\t\t\t\t\tpCurrentProjectile->ShowWeight() * pCurrentProjectile->ShowSpeed() );\n",
  "\t\t\tdouble ufaHpBefore = 0;\n\t\t\tfor(Monster* ufaM = GetFirstMonster(); ufaM != NULL; ufaM = GetNextMonster(ufaM))\n\t\t\t\tif(ufaM->ShowMonsterNumber() == monstNumber) ufaHpBefore = ufaM->UfaHealth();\n"
  "\t\t\tMonster* pMonsterHit = theWorld->HitMonster(monstNumber , isDead ,\n\n\t\t\t\t\t\t\tpCurrentProjectile->ShowWeight() * pCurrentProjectile->ShowSpeed() );\n"
  "\t\t\tUfaMonsterHit(pCurrentProjectile->ShowShooterNumber() , monstNumber , ufaHpBefore , pMonsterHit->UfaHealth() , isDead);\n")
P("\t\ttheWorld->m_Players[plNumber].GetHit(hitSize , true);\n",
  "\t\tUfaSetShooter(shooterNumber);\n\t\ttheWorld->m_Players[plNumber].GetHit(hitSize , true);\n\t\tUfaSetShooter(0);\n")
P("\tif(bPlayerHasWon)\n\n\t\treturn;\t\t\t//we don't want a victorious player to get killed!\n",
  "\tif(bPlayerHasWon)\n\n\t\treturn;\t\t\t//we don't want a victorious player to get killed!\n\tdouble ufaHealthBefore = health;\n")
P("\t\thealth = health - healthLost;\n\n\t}\n\n}\n\nvoid Player::Levitate()",
  "\t\thealth = health - healthLost;\n\n\t}\n\tUfaPlayerHit(playerNumber , ufaHealthBefore , health , fromDirectHit , 0);\n\n}\n\nvoid Player::Levitate()")
P("\tif(posY < -10)\n\n\t{\n\n\t\tposX = (D3DVALUE)20000.0;",
  "\tif(posY < -10)\n\n\t{\n\t\tUfaMonsterFell(monsterNumber);\n\n\t\tposX = (D3DVALUE)20000.0;")
P("\tpPowerup->ShowContents(crts , crls , iT , h , e , docNr);\n\n\tcredits = credits + crts;",
  "\tpPowerup->ShowContents(crts , crls , iT , h , e , docNr);\n\tUfaPickup(playerNumber , crts , crls , iT , h , e , docNr);\n\n\tcredits = credits + crts;")
# the hook body sits at the end of the one translation unit, so it sees every class
TAIL = "\n#include \"ufa_hook.inc\"\n"


def patched_source() -> str:
    text = (PRISTINE / "src" / "Winmain.cpp").read_bytes().decode("latin-1").replace("\r\n", "\n")
    text = text.replace("\r", "")
    text = re.sub(r"\n[ \t]*(?=\n)", "", text)      # upstream double-spaces every line
    for old, new, n in PATCHES:
        old = old.replace("\n\n", "\n")
        got = text.count(old)
        if got < 1 or (n and got != n):
            raise SystemExit(f"patch does not apply ({got} matches, wanted {n}): {old[:70]!r}")
        text = text.replace(old, new)
    text = fix_for_scope(text)
    text = fix_scanf(text)
    return text + TAIL


def fix_for_scope(text: str) -> str:
    """Visual C++ 5 kept a for-loop variable alive after the loop. Declare it in the function."""
    NL = chr(10)
    out, lines, i = [], text.split(NL), 0
    while i < len(lines):
        if not lines[i].startswith("{"):
            out.append(lines[i]); i += 1; continue
        j, depth = i, 0
        while True:
            code = re.sub(r'"(\\.|[^"\\])*"|\'(\\.|[^\'\\])*\'', "", lines[j]).split("//")[0]
            depth += code.count("{") - code.count("}")
            if depth == 0:
                break
            j += 1
        body = NL.join(lines[i + 1:j])
        names = {}
        for m in re.finditer(r"for\(\s*(int|WORD|SHORT|DWORD)\s+(\w+)\s*=", body):
            names.setdefault(m.group(2), m.group(1))
        hoist = []
        for name, ty in names.items():
            used_after = len(re.findall(r"for\(\s*" + name + r"\s*=", body)) > 0
            if used_after:
                body = re.sub(r"for\(\s*(int|WORD|SHORT|DWORD)\s+" + name + r"\s*=", "for(" + name + " =", body)
                hoist.append(f"{ty} {name};")
        out.append(lines[i])
        if hoist:
            out.append(" ".join(hoist))
        out.append(body)
        out.append(lines[j])
        i = j + 1
    return NL.join(out)


def fix_scanf(text: str) -> str:
    """fscanf with %d into a SHORT writes four bytes into two. Name the width instead."""
    shorts = set()
    for m in re.finditer(r"\bSHORT\s+([^;()=]+);", text):
        for name in m.group(1).split(","):
            name = name.strip().lstrip("*").strip()
            if re.fullmatch(r"[A-Za-z_]\w*", name):
                shorts.add(name)
    def repl(m: re.Match[str]) -> str:
        fmt, var = m.group(2), m.group(3)
        base = var.split(".")[-1].split("->")[-1]
        if base in shorts and "%d" in fmt:
            fmt = fmt.replace("%d", "%hd")
        elif base in shorts and "%f" in fmt:
            fmt = fmt.replace("%f", "%hd")   # upstream reads shorts with %f in places
        return f'{m.group(1)}"{fmt}" , &{var})'
    return re.sub(r'(fscanf\(\s*\w+\s*,\s*)"([^"]*)"\s*,\s*&([\w.\->\[\]]+)\)', repl, text)


def build() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    for f in (PRISTINE / "bin").iterdir():
        if f.is_file() and f.name.lower() != "game.exe":
            shutil.copy2(f, WORK / f.name)
    shutil.copy2(PRISTINE / "src" / "Dll.lib", WORK / "Dll.lib")
    shutil.copy2(PRISTINE / "src" / "World.h", WORK / "World.h")
    (WORK / "Winmain_ufa.cpp").write_bytes(patched_source().encode("latin-1"))
    for f in ("ufa_hook.h", "ufa_hook.inc"):
        shutil.copy2(HERE / f, WORK / f)
    fake = WORK / "fakedx"
    fake.mkdir(exist_ok=True)
    for f in (HERE / "fakedx").iterdir():
        shutil.copy2(f, fake / f.name)
    cmd = (f"cd {WSL_WORK} && i686-w64-mingw32-g++ -std=gnu++98 -fpermissive -w -O1 -DNDEBUG -DUFA_HOOK "
           "-Ifakedx -I. -o Game_ufa.exe Winmain_ufa.cpp Dll.lib "
           "-lddraw -ldsound -lwinmm -lws2_32 -lgdi32 -luser32 -mwindows -static-libgcc -static-libstdc++ "
           "-Wl,--enable-stdcall-fixup 2>&1 | head -60")
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-lc", cmd],
                       capture_output=True, text=True, timeout=900)
    sys.stdout.write(r.stdout + r.stderr)
    if not EXE.exists():
        raise SystemExit("build failed")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "revert":
        shutil.rmtree(WORK, ignore_errors=True)
    else:
        build()
