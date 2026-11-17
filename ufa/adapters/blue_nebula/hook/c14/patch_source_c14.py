"""Contract 1.4: insert the two c14 hook calls into a WORKING COPY of the Blue Nebula v1.6.1 source that
``../patch_source.py`` has ALREADY patched. Applied only for the c14 build, after the original patch,
which is not edited.

Usage: python3 patch_source_c14.py <source-root>   (the directory holding src/)

Only game/game.cpp changes: a declaration of the two c14 callbacks beside the original hook
declarations, a call ``ufa_hook_c14_style(d, v, style)`` right after the original
``ufa_hook_kill`` call in ``game::killed`` (where the server's ``style`` bits are in scope) and a call
``ufa_hook_c14_announce(idx)`` at the top of ``game::announcef``. Both callbacks are defined in
``c14/ufa_hook.cpp`` and return at once unless the hook is armed (UFA_PORT) AND the switch UFA_C14 is 1;
they only store an int. Each anchor must match exactly once, otherwise the script stops without
writing. Idempotent: a file that already carries the c14 marker is left alone. The original patch
skips any file that already carries its own marker, so this script refuses a file WITHOUT it (the
original patch must have run first on a fresh copy of the source).
"""
import pathlib
import sys

MARK = "UFA c14 hook"
BASE_MARK = "UFA hook"


def patch(path, edits):
    p = pathlib.Path(path)
    s = p.read_bytes().decode("latin-1")
    crlf = "\r\n" in s
    if crlf:
        s = s.replace("\r\n", "\n")
    if MARK in s:
        print(f"already patched (c14): {path}")
        return
    if BASE_MARK not in s:
        sys.exit(f"{path} does not carry the original hook patch; run ../patch_source.py first")
    for anchor, new in edits:
        n = s.count(anchor)
        if n != 1:
            sys.exit(f"anchor matched {n} times in {path}: {anchor!r}")
        s = s.replace(anchor, new)
    if crlf:
        s = s.replace("\n", "\r\n")
    p.write_bytes(s.encode("latin-1"))
    print(f"patched (c14): {path}")


def main(root):
    src = pathlib.Path(root) / "src"
    decl = ('extern void ufa_hook_damage(gameent *d, gameent *v, int weap, int damage); '
            'extern void ufa_hook_kill(gameent *d, gameent *v, int weap, int flags);\n')
    kill = '        ufa_hook_kill(d, v, weap, flags);   // UFA hook\n'
    anc = ('    void announcef(int idx, int targ, gameent *d, bool forced, const char *msg, ...)\n'
           '    {\n')
    patch(src / "game/game.cpp", [
        (decl, decl + 'extern void ufa_hook_c14_style(gameent *d, gameent *v, int style); '
                      'extern void ufa_hook_c14_announce(int idx);   // UFA c14 hook\n'),
        (kill, kill + '        ufa_hook_c14_style(d, v, style);   // UFA c14 hook\n'),
        (anc, anc + '        ufa_hook_c14_announce(idx);   // UFA c14 hook\n'),
    ])


if __name__ == "__main__":
    main(sys.argv[1])
