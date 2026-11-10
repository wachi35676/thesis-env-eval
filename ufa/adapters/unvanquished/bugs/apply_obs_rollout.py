"""Observation only additions to the Unvanquished hook, rollout of 2026-11-08.

Applied ONLY to the private hook-only copy of the game logic
(D:/fps-slr/adapters/work/N0035/bugs/rollout-2026-11-08/hook, a copy of /root/ufa-N0035/src/src),
never to /root/ufa-N0035/src or its runtime /root/ufa-N0035/rt. Same pattern as
ufa/adapters/world_of_padman/bugs/apply_obs_rollout.py.

New fields of the agent record (sgame/thesis_ctl.cpp):

  rfn               ammunition refills of the agent so far (G_RefillAmmo tap, after the refill)
  rfammo, rfclips   the agent's magazine and spare clips just after the latest refill
  rfmaxammo, rfmaxclips
                    the shipped maxAmmo and maxClips of the weapon refilled (BG_Weapon)
  spn, spyaw        spawns of the agent so far (ClientSpawn, just before the view is set) and
                    the yaw the shipped code is about to give the view

Nothing here reads a random number, a clock or changes a game value. The edits outside
thesis_ctl.cpp are one call each in G_RefillAmmo and ClientSpawn.

    python apply_obs_rollout.py <tree>          apply, asserting each anchor once
    python apply_obs_rollout.py <tree> --check  exit 0 when already applied
"""
from __future__ import annotations

import sys
from pathlib import Path

MARK = "rollout 2026-11-08 (observation only)"

STUBS = ("void ThesisCtl_NoteDeath(gentity_t *, gentity_t *, int) {}\n",
         "void ThesisCtl_NoteDeath(gentity_t *, gentity_t *, int) {}\n"
         "void ThesisCtl_NoteRefill(gentity_t *) {}   /* rollout 2026-11-08 (observation only) */\n"
         "void ThesisCtl_NoteSpawn(gentity_t *, float) {}\n")

FUNCS = r"""
/* rollout 2026-11-08 (observation only): refill and spawn records of the agent */

void ThesisCtl_NoteRefill(gentity_t *self)
{
	if (!tb_enabled || !self || !self->client || self->num() != tb_agent) {
		return;
	}
	const weaponAttributes_t *wa = BG_Weapon(self->client->ps.stats[STAT_WEAPON]);
	tb_ufa_rfn++;
	tb_ufa_rfammo     = self->client->ps.ammo;
	tb_ufa_rfclips    = self->client->ps.clips;
	tb_ufa_rfmaxammo  = wa->maxAmmo;
	tb_ufa_rfmaxclips = wa->maxClips;
}

void ThesisCtl_NoteSpawn(gentity_t *ent, float yaw)
{
	if (!tb_enabled || !ent || ent->num() != tb_agent) {
		return;
	}
	tb_ufa_spn++;
	tb_ufa_spyaw = yaw;
}

int ThesisCtl_IsControlled(int clientNum)
"""

EDITS = [
    ("sgame/sg_public.h",
     "void ThesisCtl_NoteDeath( gentity_t *target, gentity_t *source, int mod );",
     "void ThesisCtl_NoteDeath( gentity_t *target, gentity_t *source, int mod );\n"
     "void ThesisCtl_NoteRefill( gentity_t *self );   /* rollout 2026-11-08 (observation only) */\n"
     "void ThesisCtl_NoteSpawn( gentity_t *ent, float yaw );"),
    ("sgame/thesis_ctl.cpp", STUBS[0], STUBS[1]),
    ("sgame/thesis_ctl.cpp",
     "static int   tb_rebases = 0;   /* in step re-bases on a game set view, cumulative */\n",
     "static int   tb_rebases = 0;   /* in step re-bases on a game set view, cumulative */\n"
     "/* rollout 2026-11-08 (observation only): refill and spawn records of the agent */\n"
     "static int   tb_ufa_rfn = 0, tb_ufa_rfammo = 0, tb_ufa_rfclips = 0, tb_ufa_rfmaxammo = 0, tb_ufa_rfmaxclips = 0;\n"
     "static int   tb_ufa_spn = 0;\n"
     "static float tb_ufa_spyaw = 0.f;\n"),
    ("sgame/thesis_ctl.cpp", "\nint ThesisCtl_IsControlled(int clientNum)\n", FUNCS),
    ("sgame/thesis_ctl.cpp",
     "\t\tTB_EMIT(\"]},\");\n",
     "\t\t/* rollout 2026-11-08 (observation only) */\n"
     "\t\tTB_EMIT(\"],\\\"rfn\\\":%i,\\\"rfammo\\\":%i,\\\"rfclips\\\":%i,\\\"rfmaxammo\\\":%i,\\\"rfmaxclips\\\":%i,"
     "\\\"spn\\\":%i,\\\"spyaw\\\":%.3f},\",\n"
     "\t\t        tb_ufa_rfn, tb_ufa_rfammo, tb_ufa_rfclips, tb_ufa_rfmaxammo, tb_ufa_rfmaxclips,\n"
     "\t\t        tb_ufa_spn, tb_ufa_spyaw);\n"),
    ("sgame/sg_weapon.cpp",
     "\tG_ForceWeaponChange( self, (weapon_t) self->client->ps.weapon );\n\n\treturn true;\n",
     "\tThesisCtl_NoteRefill( self );   /* rollout 2026-11-08 (observation only) */\n"
     "\tG_ForceWeaponChange( self, (weapon_t) self->client->ps.weapon );\n\n\treturn true;\n"),
    ("sgame/sg_client.cpp",
     "\tclient->ps.pm_flags |= PMF_RESPAWNED;\n",
     "\tclient->ps.pm_flags |= PMF_RESPAWNED;\n"
     "\tThesisCtl_NoteSpawn( ent, spawn_angles[ YAW ] );   /* rollout 2026-11-08 (observation only) */\n"),
]


# Second group, 2026-11-09 (observation only), for UNV-DMG-01 (R-b, ruling H13). Two read only
# helpers and four fields on each agent damage record against a client:
#   perp  floor of ThesisCtl_PerpSpeed(agent, target) at the damage tap: the target's horizontal
#         velocity across the agent's horizontal view direction, u/s
#   pgd   the same value, exact (%.3f), for the E1 margin measurement
#   base  ThesisCtl_ClassSpeed(target) = g_speed times the target class's speed (its run speed)
#   raw   the damage before modifiers (HandleDamage's amount)
#   pbf   only when the measurement block MEAS-UNV-DMG-01 set it at the FireBullet site
# The one edit outside thesis_ctl.cpp and sg_public.h passes amount into the hook's own damage
# call in HealthComponent::HandleDamage. Nothing reads a random number, a clock or changes a
# game value.
MARK2 = "rollout 2026-11-09 (observation only)"

FUNCS2 = r"""
/* rollout 2026-11-09 (observation only): R-b helpers and the per hit record */

static int   tb_ufa_pbf_set = 0;
static float tb_ufa_pbf = 0.f;

float ThesisCtl_PerpSpeed(gentity_t *attacker, gentity_t *target)
{
	if (!attacker || !target || !attacker->client || !target->client) {
		return -1.f;
	}
	float yaw = DEG2RAD(attacker->client->ps.viewangles[YAW]);
	const float *v = target->client->ps.velocity;
	return fabsf(-sinf(yaw) * v[0] + cosf(yaw) * v[1]);
}

float ThesisCtl_ClassSpeed(gentity_t *target)
{
	if (!target || !target->client) {
		return -1.f;
	}
	return g_speed.Get() * BG_Class(target->client->ps.stats[STAT_CLASS])->speed;
}

void ThesisCtl_NoteShotPerp(float v)
{
	tb_ufa_pbf_set = 1;
	tb_ufa_pbf = v;
}

void ThesisCtl_NoteDamageRaw(gentity_t *target, gentity_t *source, float take, float amount, int mod)
{
	if (!tb_enabled || tb_agent < 0) {
		tb_ufa_pbf_set = 0;
		return;
	}
	gentity_t *ag = &g_entities[tb_agent];

	if (source == ag && target != ag && target->client) {
		float pgd = ThesisCtl_PerpSpeed(ag, target);
		if (tb_ufa_pbf_set) {
			TB_Ev("{\"e\":\"out\",\"tgt\":%i,\"kind\":\"%s\",\"rel\":\"%s\",\"amt\":%.2f,\"mod\":%i,"
			      "\"perp\":%i,\"pgd\":%.3f,\"base\":%.3f,\"raw\":%.2f,\"pbf\":%.3f}",
			      target->num(), TB_Kind(target), TB_Rel(ag, target), take, mod,
			      (int)floorf(pgd), pgd, ThesisCtl_ClassSpeed(target), amount, tb_ufa_pbf);
		} else {
			TB_Ev("{\"e\":\"out\",\"tgt\":%i,\"kind\":\"%s\",\"rel\":\"%s\",\"amt\":%.2f,\"mod\":%i,"
			      "\"perp\":%i,\"pgd\":%.3f,\"base\":%.3f,\"raw\":%.2f}",
			      target->num(), TB_Kind(target), TB_Rel(ag, target), take, mod,
			      (int)floorf(pgd), pgd, ThesisCtl_ClassSpeed(target), amount);
		}
		tb_ufa_pbf_set = 0;
		return;
	}
	tb_ufa_pbf_set = 0;
	ThesisCtl_NoteDamage(target, source, take, mod);
}

int ThesisCtl_IsControlled(int clientNum)
"""

EDITS2 = [
    ("sgame/sg_public.h",
     "void ThesisCtl_NoteSpawn( gentity_t *ent, float yaw );",
     "void ThesisCtl_NoteSpawn( gentity_t *ent, float yaw );\n"
     "/* rollout 2026-11-09 (observation only) */\n"
     "float ThesisCtl_PerpSpeed( gentity_t *attacker, gentity_t *target );\n"
     "float ThesisCtl_ClassSpeed( gentity_t *target );\n"
     "void ThesisCtl_NoteShotPerp( float v );\n"
     "void ThesisCtl_NoteDamageRaw( gentity_t *target, gentity_t *source, float take, float amount, int mod );"),
    ("sgame/thesis_ctl.cpp",
     "void ThesisCtl_NoteSpawn(gentity_t *, float) {}\n",
     "void ThesisCtl_NoteSpawn(gentity_t *, float) {}\n"
     "/* rollout 2026-11-09 (observation only) */\n"
     "float ThesisCtl_PerpSpeed(gentity_t *, gentity_t *) { return -1.f; }\n"
     "float ThesisCtl_ClassSpeed(gentity_t *) { return -1.f; }\n"
     "void ThesisCtl_NoteShotPerp(float) {}\n"
     "void ThesisCtl_NoteDamageRaw(gentity_t *, gentity_t *, float, float, int) {}\n"),
    ("sgame/thesis_ctl.cpp", "\nint ThesisCtl_IsControlled(int clientNum)\n", FUNCS2),
    ("sgame/components/HealthComponent.cpp",
     "\tThesisCtl_NoteDamage( entity.oldEnt, source, take, meansOfDeath );   // THESIS-UFA telemetry\n",
     "\tThesisCtl_NoteDamageRaw( entity.oldEnt, source, take, amount, meansOfDeath );   // THESIS-UFA telemetry, rollout 2026-11-09 (observation only)\n"),
]


def _group(tree: Path, edits: list, label: str) -> None:
    texts: dict[str, str] = {}
    for rel, old, new in edits:
        t = texts.get(rel)
        if t is None:
            t = (tree / rel).read_bytes().decode("utf-8")
        n = t.count(old)
        if n != 1:
            raise SystemExit(f"{rel}: anchor found {n} times: {old[:60]!r}")
        texts[rel] = t.replace(old, new)
    for rel, t in texts.items():
        (tree / rel).write_bytes(t.encode("utf-8"))
    print("applied", label, len(edits), "edits to", len(texts), "files")


def apply(tree: Path, check: bool = False) -> int:
    hook = (tree / "sgame/thesis_ctl.cpp").read_bytes().decode("utf-8")
    d1, d2 = hook.count(MARK) > 0, hook.count(MARK2) > 0
    if check:
        return 0 if d1 and d2 else 1
    if not d1:
        _group(tree, EDITS, "2026-11-08")
    if not d2:
        _group(tree, EDITS2, "2026-11-09")
    if d1 and d2:
        print("already applied")
    return 0

if __name__ == "__main__":
    sys.exit(apply(Path(sys.argv[1]), "--check" in sys.argv[2:]))
