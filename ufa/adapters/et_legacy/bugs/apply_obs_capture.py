"""Observation only addition to the ET: Legacy rollout hook copy, 2026-11-09 (ruling H9 item 2).

Applied ONLY to the private rollout hook copy, after apply_obs_rollout.py, never to the
adapter's default tree or runtime. It records the agent's captures of a spawn flag
(team_WOLF_checkpoint with the SPAWNPOINT flag, checkpoint_spawntouch in g_team.c) and the
state of the flag's targeted spawn points right after the shipped code toggled them.

New fields of the agent record (thesis_ctl.c):

  cpn     spawn flag captures by the agent so far (the call sits at the end of
          checkpoint_spawntouch, so the shipped early returns are not counted)
  cpown, cpownn
          after the latest capture, how many of the flag's targeted spawn points of the
          agent's own team carry spawnflags bit 2 (enabled), and how many there are
  cpopp, cpoppn
          the same for the other team's targeted spawn points

The shipped consequence (g_team.c, the "activate all targets" loop of checkpoint_spawntouch)
sets bit 2 on every targeted spawn of the capturing team and clears it on every targeted spawn
of the other team, so a clean capture has cpown == cpownn and cpopp == 0. The count reads
g_entities through G_FindByTargetnameFast, which only searches. Nothing here reads a random
number or a clock or changes a game value.

    python apply_obs_capture.py <tree>          apply, asserting each anchor once
    python apply_obs_capture.py <tree> --check  exit 0 when already applied
"""
from __future__ import annotations

import sys
from pathlib import Path

MARK = "rollout 2026-11-09 (observation only, capture)"

FUNCS = r"""
/* rollout 2026-11-09 (observation only, capture): spawn flag captures of the agent */
static int   tb_ufa_cpn[TB_MAXAGENTS], tb_ufa_cpown[TB_MAXAGENTS], tb_ufa_cpownn[TB_MAXAGENTS];
static int   tb_ufa_cpopp[TB_MAXAGENTS], tb_ufa_cpoppn[TB_MAXAGENTS];

void ThesisCtl_NoteCapture(int clientNum, int own_on, int own_n, int opp_on, int opp_n)
{
	int i = tb_ufa_idx(clientNum);

	if (i < 0)
	{
		return;
	}
	tb_ufa_cpn[i]++;
	tb_ufa_cpown[i]  = own_on;
	tb_ufa_cpownn[i] = own_n;
	tb_ufa_cpopp[i]  = opp_on;
	tb_ufa_cpoppn[i] = opp_n;
}
"""

EMIT = (
    "\t/* rollout 2026-11-09 (observation only, capture) */\n"
    "\tCom_sprintf(p + used, cap - used,\n"
    "\t            \",\\\"cpn\\\":%i,\\\"cpown\\\":%i,\\\"cpownn\\\":%i,\\\"cpopp\\\":%i,\\\"cpoppn\\\":%i\",\n"
    "\t            tb_ufa_cpn[idx], tb_ufa_cpown[idx], tb_ufa_cpownn[idx], tb_ufa_cpopp[idx],\n"
    "\t            tb_ufa_cpoppn[idx]);\n"
    "\tused = strlen(p);\n"
)

NOTE = (
    "\t/* rollout 2026-11-09 (observation only, capture): the targeted spawns after the capture */\r\n"
    "\t{\r\n"
    "\t\tint        ufa_own_on = 0, ufa_own_n = 0, ufa_opp_on = 0, ufa_opp_n = 0, ufa_h;\r\n"
    "\t\tgentity_t  *ufa_t   = NULL;\r\n"
    "\t\tconst char *ufa_own = other->client->sess.sessionTeam == TEAM_AXIS ? \"team_CTF_redspawn\" : \"team_CTF_bluespawn\";\r\n"
    "\t\tconst char *ufa_opp = other->client->sess.sessionTeam == TEAM_AXIS ? \"team_CTF_bluespawn\" : \"team_CTF_redspawn\";\r\n"
    "\r\n"
    "\t\tif (self->target)\r\n"
    "\t\t{\r\n"
    "\t\t\tufa_h = BG_StringHashValue(self->target);\r\n"
    "\t\t\twhile ((ufa_t = G_FindByTargetnameFast(ufa_t, self->target, ufa_h)) != NULL)\r\n"
    "\t\t\t{\r\n"
    "\t\t\t\tif (!strcmp(ufa_t->classname, ufa_own))\r\n"
    "\t\t\t\t{\r\n"
    "\t\t\t\t\tufa_own_n++;\r\n"
    "\t\t\t\t\tufa_own_on += (ufa_t->spawnflags & 2) ? 1 : 0;\r\n"
    "\t\t\t\t}\r\n"
    "\t\t\t\telse if (!strcmp(ufa_t->classname, ufa_opp))\r\n"
    "\t\t\t\t{\r\n"
    "\t\t\t\t\tufa_opp_n++;\r\n"
    "\t\t\t\t\tufa_opp_on += (ufa_t->spawnflags & 2) ? 1 : 0;\r\n"
    "\t\t\t\t}\r\n"
    "\t\t\t}\r\n"
    "\t\t}\r\n"
    "\t\tThesisCtl_NoteCapture(other->s.number, ufa_own_on, ufa_own_n, ufa_opp_on, ufa_opp_n);\r\n"
    "\t}\r\n"
)

# the end of checkpoint_spawntouch: its toggle loop closes, then the function, then the
# doc comment of SP_team_WOLF_checkpoint (the anchor is asserted to occur once)
END_SPAWNTOUCH = "\t\t}\r\n\t}\r\n}\r\n\r\n/**\r\n * @brief SP_team_WOLF_checkpoint"

EDITS = [
    ("src/game/g_local.h",
     "void ThesisCtl_NoteHeal(int clientNum, int amount);",
     "void ThesisCtl_NoteHeal(int clientNum, int amount);\n"
     "void ThesisCtl_NoteCapture(int clientNum, int own_on, int own_n, int opp_on, int opp_n);   /* " + MARK + " */"),
    ("src/game/thesis_ctl.c",
     "void ThesisCtl_NoteHeal(int clientNum, int amount)\n",
     FUNCS.lstrip("\n") + "\nvoid ThesisCtl_NoteHeal(int clientNum, int amount)\n"),
    ("src/game/thesis_ctl.c",
     "\tCom_sprintf(p + used, cap - used,\n\t            \",\\\"h_team\\\":",
     EMIT + "\tCom_sprintf(p + used, cap - used,\n\t            \",\\\"h_team\\\":"),
    ("src/game/thesis_ctl.c",
     "\t\ttb_ufa_rvn[i] = tb_ufa_spn[i] = tb_ufa_heal[i] = 0;",
     "\t\ttb_ufa_rvn[i] = tb_ufa_spn[i] = tb_ufa_heal[i] = 0;\n"
     "\t\ttb_ufa_cpn[i] = 0;   /* " + MARK + " */"),
    ("src/game/g_team.c",
     END_SPAWNTOUCH,
     "\t\t}\r\n\t}\r\n" + NOTE + "}\r\n\r\n/**\r\n * @brief SP_team_WOLF_checkpoint"),
]


def apply(tree: Path, check: bool = False) -> int:
    done = MARK in (tree / "src/game/thesis_ctl.c").read_bytes().decode("latin-1")
    if check:
        return 0 if done else 1
    if done:
        print("already applied")
        return 0
    texts: dict[str, str] = {}
    for rel, old, new in EDITS:
        t = texts.get(rel)
        if t is None:
            t = (tree / rel).read_bytes().decode("latin-1")
        n = t.count(old)
        if n != 1:
            raise SystemExit(f"{rel}: anchor found {n} times: {old[:60]!r}")
        texts[rel] = t.replace(old, new)
    for rel, t in texts.items():
        (tree / rel).write_bytes(t.encode("latin-1"))
    print("applied", len(EDITS), "edits to", len(texts), "files")
    return 0


if __name__ == "__main__":
    sys.exit(apply(Path(sys.argv[1]), "--check" in sys.argv[2:]))
