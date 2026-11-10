#!/usr/bin/env python3
"""Observation only hook additions of 2026-11-07, for a WORKING COPY that already carries
the contract 1.3 hook (thesis_ctl.c sha256 48f3f30e...).

    python apply_obs_2026_11_07.py <gamecode-root>

Rulings E1 and E2 of 2026-11-07 (DECISION-LOG), GATES-PROPOSAL-2026-11-07.md parts (a.2)
and (a.5). Each edit is an exact string replacement asserted to match once, and every
edit only ADDS observation:

  * ``ThesisCtl_PerpSpeed(attacker, target)``, a read only helper. It returns the
    target's horizontal speed across the attacker's horizontal view direction, in units
    per second, from the server's own ``ps.velocity`` and ``ps.viewangles``, or -1 when
    either is not a client. It writes nothing, allocates nothing and draws no random
    number. The R-b and RP-b guarded blocks call this same function.
  * ``tb_rv``, one value per agent damage record, the helper's value at the damage tap
    truncated toward zero (the floor, since the value is not negative), emitted as the NEW
    key ``dmg_perp`` parallel to ``dmg_recs``.
  * ``exc``, the agent's ``ps.persistant[PERS_EXCELLENT_COUNT]``, a new field of the agent
    line.

Every existing key keeps its bytes, so an adapter that does not know the new keys reads
the new runtime exactly as before. The repository's ``thesis_ctl.c`` is NOT edited: the
live training runtime /root/ufa-N0026/rt was built from it and its sha256 is pinned in
D:/fps-slr/locks/oa_runtime.done. These edits are applied only to separate copies built
for the 2026-11-07 armed set.
"""
from __future__ import annotations

import os
import sys

HOOK_SHA = "48f3f30ef63f244ba4a6037299c0524ed7985e09c3ed6100fd335ee284d53489"

EDITS = [
    ("code/game/g_local.h",
     "void ThesisCtl_NotePickup(int clientNum, int itemEnt);\n",
     "void ThesisCtl_NotePickup(int clientNum, int itemEnt);\n"
     "float ThesisCtl_PerpSpeed(int attacker, int target);   /* THESIS-UFA 2026-11-07: read only, no state */\n",
     "declare the read only helper"),
    ("code/game/thesis_ctl.c",
     "static int tb_rec_over = 0;                /* records dropped because a list was full, cumulative */\n",
     "static int tb_rec_over = 0;                /* records dropped because a list was full, cumulative */\n"
     "static int tb_rv[TB_MAXREC];               /* 2026-11-07: target speed across the attacker's view at the "
     "damage tap, u/s, floor, -1 not a client */\n",
     "per record speed array"),
    ("code/game/thesis_ctl.c",
     "void ThesisCtl_NoteDamage(int attacker, int target, int damage, int mod)\n{\n",
     "/* 2026-11-07 (rulings E1 and E3): horizontal speed of the target across the attacker's\n"
     " * horizontal view direction, in units per second, from the server's own ps.velocity\n"
     " * and ps.viewangles at the moment of the call. Pure: reads two playerStates, writes\n"
     " * nothing, draws no random number. -1 when either is not a client. */\n"
     "float ThesisCtl_PerpSpeed(int attacker, int target)\n"
     "{\n"
     "\tgentity_t *a, *t;\n"
     "\tvec3_t     fwd;\n"
     "\tfloat      fx, fy, n, v;\n"
     "\n"
     "\tif (attacker < 0 || attacker >= MAX_CLIENTS || target < 0 || target >= MAX_CLIENTS) {\n"
     "\t\treturn -1.f;\n"
     "\t}\n"
     "\ta = &g_entities[attacker];\n"
     "\tt = &g_entities[target];\n"
     "\tif (!a->client || !t->client) {\n"
     "\t\treturn -1.f;\n"
     "\t}\n"
     "\tAngleVectors(a->client->ps.viewangles, fwd, NULL, NULL);\n"
     "\tfx = fwd[0];\n"
     "\tfy = fwd[1];\n"
     "\tn  = sqrt(fx * fx + fy * fy);\n"
     "\tif (n < 1e-6f) {\n"
     "\t\treturn 0.f;          /* looking straight up or down: no horizontal direction */\n"
     "\t}\n"
     "\tv = t->client->ps.velocity[0] * (-fy / n) + t->client->ps.velocity[1] * (fx / n);\n"
     "\treturn v < 0.f ? -v : v;\n"
     "}\n"
     "\n"
     "void ThesisCtl_NoteDamage(int attacker, int target, int damage, int mod)\n{\n",
     "the read only helper"),
    ("code/game/thesis_ctl.c",
     "\t\t\ttb_rd[tb_rd_n][3] = kind;\n",
     "\t\t\ttb_rd[tb_rd_n][3] = kind;\n"
     "\t\t\ttb_rv[tb_rd_n] = (int)ThesisCtl_PerpSpeed(attacker, target);   /* 2026-11-07, observation only */\n",
     "record the speed per agent damage call"),
    ("code/game/thesis_ctl.c",
     "\t\tTB_EMIT(\"],\\\"pwq\\\":%i,\\\"pwi\\\":%i,\\\"rec_over\\\":%i\",\n",
     "\t\tTB_EMIT(\"],\\\"dmg_perp\\\":[\");   /* 2026-11-07: parallel to dmg_recs, a NEW key */\n"
     "\t\tfor (i = 0; i < tb_rd_n; i++) {\n"
     "\t\t\tTB_EMIT(\"%s%i\", i ? \",\" : \"\", tb_rv[i]);\n"
     "\t\t}\n"
     "\t\tTB_EMIT(\"],\\\"pwq\\\":%i,\\\"pwi\\\":%i,\\\"rec_over\\\":%i\",\n",
     "emit dmg_perp"),
    ("code/game/thesis_ctl.c",
     "\\\"score\\\":%i,\\\"powerups\\\":%i,\"\n",
     "\\\"score\\\":%i,\\\"exc\\\":%i,\\\"powerups\\\":%i,\"\n",
     "exc in the agent line format"),
    ("code/game/thesis_ctl.c",
     "\t\t        ps->persistant[PERS_SCORE], pw, ps->stats[STAT_HOLDABLE_ITEM],\n",
     "\t\t        ps->persistant[PERS_SCORE], ps->persistant[PERS_EXCELLENT_COUNT], pw, ps->stats[STAT_HOLDABLE_ITEM],\n",
     "exc in the agent line arguments"),
]


def apply_text(rel: str, src: str) -> str:
    crlf = "\r\n" in src
    for r, find, repl, desc in EDITS:
        if r != rel:
            continue
        f, n = (find, repl) if not crlf else (find.replace("\n", "\r\n"), repl.replace("\n", "\r\n"))
        if src.count(f) != 1:
            raise SystemExit(f"{rel}: anchor for '{desc}' matched {src.count(f)} times, expected 1")
        src = src.replace(f, n, 1)
    return src


def main(root: str) -> int:
    import hashlib
    tc = os.path.join(root, "code/game/thesis_ctl.c")
    h = hashlib.sha256(open(tc, "rb").read()).hexdigest()
    if h != HOOK_SHA:
        print(f"thesis_ctl.c sha256 {h} is not the contract 1.3 hook {HOOK_SHA}")
        return 3
    for rel in sorted({e[0] for e in EDITS}):
        p = os.path.join(root, rel)
        with open(p, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            src = fh.read()
        out = apply_text(rel, src)
        with open(p, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            fh.write(out)
        print("applied", rel)
    print("thesis_ctl.c sha256", hashlib.sha256(open(tc, "rb").read()).hexdigest())
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1]))
