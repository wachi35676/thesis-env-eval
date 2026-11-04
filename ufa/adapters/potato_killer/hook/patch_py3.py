"""Guarded patches applied to the 2to3-converted working copy (never the pristine tree)."""
import pathlib
import re
import sys

src = pathlib.Path(sys.argv[1])


def edit(rel, fn):
    p = src / rel
    t = p.read_text()
    t2 = fn(t)
    assert t2 != t, "patch had no effect: " + rel
    p.write_text(t2)


def rep(old, new):
    def f(t):
        assert old in t, "missing: " + old
        return t.replace(old, new)
    return f


# py2 -> py3 operator names on the game's own vec class
edit("engine/vector.py", lambda t: t.replace("def __div__(a, k)", "def __truediv__(a, k)")
     .replace("def __idiv__(a, k)", "def __itruediv__(a, k)")
     .replace("def __nonzero__(self)", "def __bool__(self)"))
# py2 integer division
edit("pkgame/map.py", rep("range(10*self.size/32)", "range(10*self.size//32)"))
edit("engine/font.py", rep("size = im.get_width()/16", "size = im.get_width()//16"))
# file() -> open()
edit("engine/model.py", lambda t: re.sub(r"\bfile\(", "open(", t))


# Opt-in diagnostic (pass 3 defaults): the shipped Enemy-Enemy collision order uses id() (a memory
# address) and stays the DEFAULT. Setting UFA_DETERMINISTIC_TIEBREAK=1 at launch switches to a
# creation counter so the order is reproducible. Enemy.uid is bookkeeping only unless opted in.
def enemy_uid(t):
    old = "self.alive = True\n        self.t = 1"
    assert old in t
    t = t.replace(old, "global _UID\n        _UID += 1\n        self.uid = _UID\n        " + old)
    return t.replace("class Enemy(Movable):", "_UID = 0\n\n\nclass Enemy(Movable):")


edit("pkgame/objects.py", enemy_uid)
edit("pkgame/game.py", rep("id(obj) >= id(obj2)",
     "(obj.uid >= obj2.uid if _UFA_TIEBREAK else id(obj) >= id(obj2))"))
edit("pkgame/game.py", rep("class Game(State):",
     "_UFA_TIEBREAK = __import__('os').environ.get('UFA_DETERMINISTIC_TIEBREAK') == '1'\n\n\nclass Game(State):"))
