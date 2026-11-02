"""Insert the UFA hook calls into a WORKING COPY of the Blue Nebula v1.6.1 source.

Usage: python3 patch_source.py <source-root>   (the directory holding src/)

Every inserted call is inert unless UFA_PORT is set (see ufa_hook.cpp). Each anchor must
match exactly once, otherwise the script stops without writing. Idempotent: a file that
already carries the marker is left alone.
"""
import pathlib
import sys

MARK = "UFA hook"


def patch(path, edits):
    p = pathlib.Path(path)
    s = p.read_text()
    if MARK in s:
        print(f"already patched: {path}")
        return
    for anchor, new in edits:
        n = s.count(anchor)
        if n != 1:
            sys.exit(f"anchor matched {n} times in {path}: {anchor!r}")
        s = s.replace(anchor, new)
    p.write_text(s)
    print(f"patched: {path}")


def main(root):
    src = pathlib.Path(root) / "src"
    patch(src / "engine/main.cpp", [
        ('#include "engine.h"\n',
         '#include "engine.h"\n'
         '// UFA hook entry points, all no-ops unless UFA_PORT is set\n'
         'extern void ufa_hook_init(); extern void ufa_hook_frame(); extern bool ufa_hook_render(); extern void ufa_hook_postdraw();\n'),
        ('    for (bool first_frame = true; ; first_frame = false)\n    {\n',
         '    ufa_hook_init();   // UFA hook\n'
         '    for (bool first_frame = true; ; first_frame = false)\n    {\n'
         '        ufa_hook_frame();   // UFA hook\n'),
        ('            if(!minimized)\n            {\n                inbetweenframes = renderedframe = false;\n                gl_drawframe();\n',
         '            if(ufa_hook_render() && !minimized)   // UFA hook\n            {\n                inbetweenframes = renderedframe = false;\n                gl_drawframe();\n                ufa_hook_postdraw();   // UFA hook\n'),
    ])
    patch(src / "engine/server.cpp", [
        ('    int millis = SDL_GetTicks() - clockrealbase;\n',
         '    { extern bool ufa_hook_clock(int &); int vm; if(ufa_hook_clock(vm)) return vm; }   // UFA hook\n'
         '    int millis = SDL_GetTicks() - clockrealbase;\n'),
    ])
    patch(src / "game/game.cpp", [
        ('#include "game.h"\n',
         '#include "game.h"\n'
         '// UFA hook callbacks, no-ops unless UFA_PORT is set\n'
         'extern void ufa_hook_damage(gameent *d, gameent *v, int weap, int damage); extern void ufa_hook_kill(gameent *d, gameent *v, int weap, int flags);\n'),
        ('        hiteffect(weap, flags, damage, d, v, dir, vel, dist, v == &player1 || v->ai);\n',
         '        if(hitdealt(flags)) ufa_hook_damage(d, v, weap, damage);   // UFA hook\n'
         '        hiteffect(weap, flags, damage, d, v, dir, vel, dist, v == &player1 || v->ai);\n'),
        ('        d->obliterated = (style&FRAG_OBLITERATE)!=0;\n',
         '        d->obliterated = (style&FRAG_OBLITERATE)!=0;\n'
         '        ufa_hook_kill(d, v, weap, flags);   // UFA hook\n'),
    ])
    patch(src / "game/entities.cpp", [
        ('#include "game.h"\n',
         '#include "game.h"\n'
         'extern void ufa_hook_pickup(gameent *d, int ent, int weap);   // UFA hook, no-op unless UFA_PORT is set\n'),
        ('    void useeffects(gameent *d, int ent, int ammoamt, bool spawn, int weap, int drop, int ammo)\n    {\n',
         '    void useeffects(gameent *d, int ent, int ammoamt, bool spawn, int weap, int drop, int ammo)\n    {\n'
         '        ufa_hook_pickup(d, ent, weap);   // UFA hook\n'),
    ])
    patch(src / "shared/tools.cpp", [
        ('uint tmprnd() { return rndalg(); }\n',
         'uint tmprnd() { return rndalg(); }\n'
         'void ufa_seed_rnd(uint s) { rndalg.seed(s); }   // UFA hook, only called by an armed hook\n'),
    ])
    # cosmetic draws (particles, decals) get their own stream when armed, because their number
    # depends on the particle pool and on what was rendered, and they share the rules' RNG.
    # ufa_fxrnd() is rnd() when the hook is not armed.
    fx = ('#include "engine.h"\n',
          '#include "engine.h"\n'
          'extern int ufa_fxrnd(int);   // UFA hook\n'
          '#define rnd(x) ufa_fxrnd(x)\n')
    patch(src / "engine/renderparticles.cpp", [fx])
    patch(src / "engine/decal.cpp", [fx])
    patch(src / "cmake/build_client.cmake", [
        ('        game/weapons.cpp\n',
         '        game/weapons.cpp\n        game/ufa_hook.cpp # UFA hook\n'),
    ])


if __name__ == "__main__":
    main(sys.argv[1])
