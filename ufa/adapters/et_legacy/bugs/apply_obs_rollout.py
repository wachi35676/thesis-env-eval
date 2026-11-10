"""Observation only additions to the ET: Legacy hook, rollout of 2026-11-08.

Applied ONLY to the private hook-only copy of the rollout
(D:/fps-slr/adapters/work/R48712/bugs/rollout-2026-11-08/hook), never to the adapter's
default tree D:/fps-slr/adapters/work/R48712/src or its runtime /root/ufa-R48712/rt.
Same pattern as ufa/adapters/world_of_padman/bugs/apply_obs_rollout.py.

New fields of the agent record (thesis_ctl.c):

  wstate  ps->weaponstate (WEAPON_RELOADING is 5 in bg_public.h), so the adapter can send
          extra.reload_active and the shared AMM gate sees a reload that the game starts
          by itself as well as one the policy presses
  rvn     revives completed by the agent so far (ReviveEntity tap, after the health is set)
  rvtgt, rvhp, rvmax0, rvfull
          the latest of those: the revived client, its health after ReviveEntity set it,
          its STAT_MAX_HEALTH read BEFORE ClientSpawn, and 1 when the agent had the skill
          SK_MEDIC_FULL_REVIVE at that moment (the two inputs of the shipped rule)
  spn, spyaw, sprev
          spawns of the agent so far (ClientSpawn, just before the view angle is set),
          the yaw the shipped code is about to give the view, and 1 for a revive spawn
  heal    health given to the agent by trigger_heal (health cabinets) in this step

Nothing here reads a random number, a clock or changes a game value. The edits outside
thesis_ctl.c are one call each in ReviveEntity, ClientSpawn and heal_touch.

    python apply_obs_rollout.py <tree>          apply, asserting each anchor once
    python apply_obs_rollout.py <tree> --check  exit 0 when already applied
"""
from __future__ import annotations

import sys
from pathlib import Path

MARK = "rollout 2026-11-08 (observation only)"

FUNCS = r"""
/* rollout 2026-11-08 (observation only): revive, spawn and heal records of the agent */
static int   tb_ufa_rvn[TB_MAXAGENTS], tb_ufa_rvtgt[TB_MAXAGENTS], tb_ufa_rvhp[TB_MAXAGENTS];
static int   tb_ufa_rvmax0[TB_MAXAGENTS], tb_ufa_rvfull[TB_MAXAGENTS];
static int   tb_ufa_spn[TB_MAXAGENTS], tb_ufa_sprev[TB_MAXAGENTS], tb_ufa_heal[TB_MAXAGENTS];
static float tb_ufa_spyaw[TB_MAXAGENTS];

static int tb_ufa_idx(int clientNum)
{
	int i;

	if (!tb_enabled)
	{
		return -1;
	}
	for (i = 0; i < tb_nagents; i++)
	{
		if (tb_agent[i] == clientNum)
		{
			return i;
		}
	}
	return -1;
}

void ThesisCtl_NoteRevive(int medic, int target, int health, int max0, int full)
{
	int i = tb_ufa_idx(medic);

	if (i < 0)
	{
		return;
	}
	tb_ufa_rvn[i]++;
	tb_ufa_rvtgt[i]  = target;
	tb_ufa_rvhp[i]   = health;
	tb_ufa_rvmax0[i] = max0;
	tb_ufa_rvfull[i] = full;
}

void ThesisCtl_NoteSpawn(int clientNum, float yaw, int revived)
{
	int i = tb_ufa_idx(clientNum);

	if (i < 0)
	{
		return;
	}
	tb_ufa_spn[i]++;
	tb_ufa_spyaw[i] = yaw;
	tb_ufa_sprev[i] = revived ? 1 : 0;
}

void ThesisCtl_NoteHeal(int clientNum, int amount)
{
	int i = tb_ufa_idx(clientNum);

	if (i < 0)
	{
		return;
	}
	tb_ufa_heal[i] += amount;
}
"""

EMIT = (
    "\t/* rollout 2026-11-08 (observation only) */\n"
    "\tCom_sprintf(p + used, cap - used,\n"
    "\t            \",\\\"wstate\\\":%i,\\\"rvn\\\":%i,\\\"rvtgt\\\":%i,\\\"rvhp\\\":%i,\\\"rvmax0\\\":%i,\\\"rvfull\\\":%i,\"\n"
    "\t            \"\\\"spn\\\":%i,\\\"spyaw\\\":%.2f,\\\"sprev\\\":%i,\\\"heal\\\":%i\",\n"
    "\t            ps->weaponstate, tb_ufa_rvn[idx], tb_ufa_rvtgt[idx], tb_ufa_rvhp[idx],\n"
    "\t            tb_ufa_rvmax0[idx], tb_ufa_rvfull[idx], tb_ufa_spn[idx], tb_ufa_spyaw[idx],\n"
    "\t            tb_ufa_sprev[idx], tb_ufa_heal[idx]);\n"
    "\tused = strlen(p);\n"
)

EDITS = [
    # declarations
    ("src/game/g_local.h",
     "void ThesisCtl_NoteEvent(int clientNum, int kind);",
     "void ThesisCtl_NoteEvent(int clientNum, int kind);\n"
     "/* rollout 2026-11-08 (observation only) */\n"
     "void ThesisCtl_NoteRevive(int medic, int target, int health, int max0, int full);\n"
     "void ThesisCtl_NoteSpawn(int clientNum, float yaw, int revived);\n"
     "void ThesisCtl_NoteHeal(int clientNum, int amount);"),
    # the record functions, after the per agent statics
    ("src/game/thesis_ctl.c",
     "static int   tb_spread_n[TB_MAXAGENTS];\n",
     "static int   tb_spread_n[TB_MAXAGENTS];\n" + FUNCS),
    # emission, before the block that opens the rays array
    ("src/game/thesis_ctl.c",
     "\tCom_sprintf(p + used, cap - used,\n\t            \",\\\"h_team\\\":",
     EMIT + "\tCom_sprintf(p + used, cap - used,\n\t            \",\\\"h_team\\\":"),
    # per step reset of the heal accumulator, with the other accumulators
    ("src/game/thesis_ctl.c",
     "\t\ttb_acc_revdone[i]   = 0;\n",
     "\t\ttb_acc_revdone[i]   = 0;\n\t\ttb_ufa_heal[i]      = 0;   /* rollout 2026-11-08 (observation only) */\n"),
    # totals reset at init, with the other totals
    ("src/game/thesis_ctl.c",
     "\t\ttb_tot_revdone[i]  = 0;\n",
     "\t\ttb_tot_revdone[i]  = 0;\n"
     "\t\ttb_ufa_rvn[i] = tb_ufa_spn[i] = tb_ufa_heal[i] = 0;   /* rollout 2026-11-08 (observation only) */\n"),
    # ReviveEntity: the two inputs of the shipped rule, read before ClientSpawn
    ("src/game/g_weapon.c",
     "\t// keep class special weapon time to keep them from exploiting revives\n",
     "\t/* rollout 2026-11-08 (observation only): inputs of the shipped revive health rule */\n"
     "\tint ufa_rv_max0 = traceEnt->client->ps.stats[STAT_MAX_HEALTH];\n"
     "\tint ufa_rv_full = BG_IsSkillAvailable(ent->client->sess.skill, SK_FIRST_AID, SK_MEDIC_FULL_REVIVE) ? 1 : 0;\n"
     "\n"
     "\t// keep class special weapon time to keep them from exploiting revives\n"),
    ("src/game/g_weapon.c",
     "\tThesisCtl_NoteEvent(ent->s.number, THESIS_EV_REVIVE);   // THESIS-BRIDGE telemetry\n",
     "\tThesisCtl_NoteEvent(ent->s.number, THESIS_EV_REVIVE);   // THESIS-BRIDGE telemetry\n"
     "\tThesisCtl_NoteRevive(ent->s.number, traceEnt->s.number, traceEnt->health, ufa_rv_max0, ufa_rv_full);   /* rollout 2026-11-08 (observation only) */\n"),
    # ClientSpawn: the yaw about to be applied, before the shipped branch on revived
    ("src/game/g_client.c",
     "\tclient->ps.pm_flags |= PMF_RESPAWNED;\n",
     "\tclient->ps.pm_flags |= PMF_RESPAWNED;\n"
     "\tThesisCtl_NoteSpawn(ent->s.number, spawn_angles[YAW], revived);   /* rollout 2026-11-08 (observation only) */\n"),
    # trigger_heal (health cabinets)
    ("src/game/g_trigger.c",
     "\t\ttouchClients[i]->health += healvalue;\n",
     "\t\ttouchClients[i]->health += healvalue;\n"
     "\t\tThesisCtl_NoteHeal(touchClients[i]->s.number, healvalue);   /* rollout 2026-11-08 (observation only) */\n"),
]


def apply(tree: Path, check: bool = False) -> int:
    done = (tree / "src/game/thesis_ctl.c").read_text(encoding="latin-1").count(MARK) > 0
    if check:
        return 0 if done else 1
    if done:
        print("already applied")
        return 0
    texts: dict[str, str] = {}
    for rel, old, new in EDITS:
        t = texts.get(rel)
        if t is None:
            t = (tree / rel).read_text(encoding="latin-1")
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
