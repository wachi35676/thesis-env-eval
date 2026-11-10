"""Observation only addition to the ET: Legacy rollout hook copy, 2026-11-09, for ET-DMG-01 (R-b,
ruling E1 as carried to ET by H13). Applied after apply_obs_rollout.py and apply_obs_capture.py,
ONLY to the private rollout hook copy, never to the adapter's default tree or runtime.

  ThesisCtl_PerpSpeed(attacker, target)
          a read only helper, the same definition as OpenArena's (E1). The target's horizontal
          speed across the attacker's horizontal view direction, in units per second, from the
          server's own ps.velocity and ps.viewangles, or -1 when either is not a client. It
          writes nothing, allocates nothing and draws no random number. The ET-DMG-01 guarded
          block calls this same function.
  dc      per step, up to 8 records of the agent's damage calls that took health, each
          [damage as passed to G_DamageExt, health taken, target, means of death, the helper's
          value at the damage tap truncated toward zero (-1 not a client), 1 when the target was
          alive before the call, the helper's exact value at the tap, ufa_meas_bf]
  ufa_meas_bf
          a float that only the separate measurement copy writes (apply_meas_dmg.py), with the
          helper's value at the Bullet_Fire_Extended site just before G_DamageExt. It stays -2
          in the hook, patched and sabotage copies.

The incoming damage is kept in a new local at the entry of G_DamageExt, before any shipped
change to it. Nothing here reads a random number or a clock or changes a game value.

    python apply_obs_dmgcall.py <tree>          apply, asserting each anchor once
    python apply_obs_dmgcall.py <tree> --check  exit 0 when already applied
"""
from __future__ import annotations

import sys
from pathlib import Path

MARK = "rollout 2026-11-09 (observation only, damage calls)"

FUNCS = r"""
/* rollout 2026-11-09 (observation only, damage calls): ET-DMG-01 record */
#define TB_DCMAX 8
float        ufa_meas_bf = -2.f;   /* written only by the measurement copy, apply_meas_dmg.py */
static int   tb_dc_n[TB_MAXAGENTS];
static int   tb_dc_in[TB_MAXAGENTS][TB_DCMAX], tb_dc_take[TB_MAXAGENTS][TB_DCMAX];
static int   tb_dc_tgt[TB_MAXAGENTS][TB_DCMAX], tb_dc_mod[TB_MAXAGENTS][TB_DCMAX];
static int   tb_dc_perp[TB_MAXAGENTS][TB_DCMAX], tb_dc_alive[TB_MAXAGENTS][TB_DCMAX];
static float tb_dc_gd[TB_MAXAGENTS][TB_DCMAX], tb_dc_bf[TB_MAXAGENTS][TB_DCMAX];

float ThesisCtl_PerpSpeed(int attacker, int target)
{
	gentity_t *a, *t;
	vec3_t    fwd;
	float     fx, fy, n, v;

	if (attacker < 0 || attacker >= MAX_CLIENTS || target < 0 || target >= MAX_CLIENTS)
	{
		return -1.f;
	}
	a = &g_entities[attacker];
	t = &g_entities[target];
	if (!a->client || !t->client)
	{
		return -1.f;
	}
	AngleVectors(a->client->ps.viewangles, fwd, NULL, NULL);
	fx = fwd[0];
	fy = fwd[1];
	n  = sqrt(fx * fx + fy * fy);
	if (n < 1e-6f)
	{
		return 0.f;          /* looking straight up or down: no horizontal direction */
	}
	v = t->client->ps.velocity[0] * (-fy / n) + t->client->ps.velocity[1] * (fx / n);
	return v < 0.f ? -v : v;
}

void ThesisCtl_NoteDamageCall(int attacker, int target, int dmg_in, int take, int mod, int alive)
{
	int   i = tb_ufa_idx(attacker), k;
	float v;

	if (i < 0 || target < 0 || target >= MAX_CLIENTS)
	{
		return;
	}
	k = tb_dc_n[i];
	if (k >= TB_DCMAX)
	{
		return;
	}
	v                  = ThesisCtl_PerpSpeed(attacker, target);
	tb_dc_in[i][k]    = dmg_in;
	tb_dc_take[i][k]  = take;
	tb_dc_tgt[i][k]   = target;
	tb_dc_mod[i][k]   = mod;
	tb_dc_perp[i][k]  = v < 0.f ? -1 : (int)v;
	tb_dc_alive[i][k] = alive;
	tb_dc_gd[i][k]    = v;
	tb_dc_bf[i][k]    = ufa_meas_bf;
	tb_dc_n[i]        = k + 1;
}
"""

EMIT = (
    "\t/* rollout 2026-11-09 (observation only, damage calls) */\n"
    "\t{\n"
    "\t\tint ufa_k;\n"
    "\n"
    "\t\tCom_sprintf(p + used, cap - used, \",\\\"dc\\\":[\");\n"
    "\t\tused = strlen(p);\n"
    "\t\tfor (ufa_k = 0; ufa_k < tb_dc_n[idx]; ufa_k++)\n"
    "\t\t{\n"
    "\t\t\tCom_sprintf(p + used, cap - used, \"%s[%i,%i,%i,%i,%i,%i,%.4f,%.4f]\", ufa_k ? \",\" : \"\",\n"
    "\t\t\t            tb_dc_in[idx][ufa_k], tb_dc_take[idx][ufa_k], tb_dc_tgt[idx][ufa_k],\n"
    "\t\t\t            tb_dc_mod[idx][ufa_k], tb_dc_perp[idx][ufa_k], tb_dc_alive[idx][ufa_k],\n"
    "\t\t\t            tb_dc_gd[idx][ufa_k], tb_dc_bf[idx][ufa_k]);\n"
    "\t\t\tused = strlen(p);\n"
    "\t\t}\n"
    "\t\tCom_sprintf(p + used, cap - used, \"]\");\n"
    "\t\tused = strlen(p);\n"
    "\t}\n"
)

EDITS = [
    ("src/game/g_local.h",
     "void ThesisCtl_NoteHeal(int clientNum, int amount);",
     "void ThesisCtl_NoteHeal(int clientNum, int amount);\n"
     "float ThesisCtl_PerpSpeed(int attacker, int target);   /* " + MARK + ", read only */\n"
     "void ThesisCtl_NoteDamageCall(int attacker, int target, int dmg_in, int take, int mod, int alive);\n"
     "extern float ufa_meas_bf;"),
    ("src/game/thesis_ctl.c",
     "void ThesisCtl_NoteHeal(int clientNum, int amount)\n",
     FUNCS.lstrip("\n") + "\nvoid ThesisCtl_NoteHeal(int clientNum, int amount)\n"),
    ("src/game/thesis_ctl.c",
     "\tCom_sprintf(p + used, cap - used,\n\t            \",\\\"h_team\\\":",
     EMIT + "\tCom_sprintf(p + used, cap - used,\n\t            \",\\\"h_team\\\":"),
    ("src/game/thesis_ctl.c",
     "\t\ttb_ufa_heal[i]      = 0;   /* rollout 2026-11-08 (observation only) */\n",
     "\t\ttb_ufa_heal[i]      = 0;   /* rollout 2026-11-08 (observation only) */\n"
     "\t\ttb_dc_n[i]          = 0;   /* " + MARK + " */\n"),
    ("src/game/g_combat.c",
     "\tqboolean    wasAlive, onSameTeam;\n",
     "\tqboolean    wasAlive, onSameTeam;\n"
     "\tint         ufa_dmg_in = damage;   /* " + MARK + " */\n"),
    ("src/game/g_combat.c",
     "\t\t                     take, hitEventType == HIT_HEADSHOT);   // THESIS-BRIDGE telemetry\n",
     "\t\t                     take, hitEventType == HIT_HEADSHOT);   // THESIS-BRIDGE telemetry\n"
     "\t\tThesisCtl_NoteDamageCall(attacker ? attacker->s.number : ENTITYNUM_NONE, targ->s.number,\n"
     "\t\t                         ufa_dmg_in, take, mod, wasAlive ? 1 : 0);   /* " + MARK + " */\n"),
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
