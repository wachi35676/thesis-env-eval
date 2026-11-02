/*
 * thesis_gate.h -- ET: Legacy analogue of bridges/acr/patches/thesis_gate.h.
 *
 * The armed set is read once from the cvar `thesis_bugs` ("60", "60,61", ...).
 * With the cvar unset or empty, thesis_armed() is false for every id, so every
 * guarded site takes its VERBATIM-ORIGINAL branch and the binary is
 * behaviourally identical to stock ET: Legacy. That is the dormancy claim the
 * clean leg of every self-test runs on.
 *
 * thesis_fired(id) bumps a per-bug counter which the bridge reports in every
 * state line as `fired`: the direct causal oracle for "did this defect
 * actually execute this episode".
 *
 * OWNERSHIP: exactly one translation unit (thesis_ctl.c) defines
 * THESIS_GATE_OWNER before including this header and owns the single copy of
 * the armed set and the counters; every other TU that carries a guarded site
 * gets the extern view, so a counter incremented in g_weapon.c is the same
 * counter the bridge reports.
 *
 * DETERMINISM RULE (inherited from bugspec.py): a guarded branch must not
 * consume rand()/crandom() draws that the original branch would not consume.
 * ET's whole game module draws from one libc stream seeded once at
 * g_main.c:1427, so an extra draw shifts every downstream spawn and
 * reinforcement offset.
 */

#ifndef THESIS_GATE_H
#define THESIS_GATE_H

#define THESIS_GATE_MAXBUG 256

#ifdef THESIS_GATE_OWNER

int  thesis_gate_loaded = 0;
char thesis_gate_armed[THESIS_GATE_MAXBUG];
long thesis_fire_count[THESIS_GATE_MAXBUG];
/*
 * ATTRIBUTION (section 1.5 rule 4). Every firing records the AUTHORITATIVE
 * body whose action satisfied the guarded predicate -- the attacker in
 * G_DamageExt, the shooter in Bullet_Endpos, the scoring client in
 * G_AddSkillPoints -- never a default of 0 and never the bridge's idea of who
 * is acting. `thesis_fire_agent[k]` counts only the firings whose body is a
 * bridge-controlled agent slot, so the agent-attributed share is measured, not
 * argued. A site with no body at all (a map-script action) passes -1 and can
 * never be agent-attributed; those are class A by construction.
 */
long thesis_fire_agent[THESIS_GATE_MAXBUG];
int  thesis_fire_body[THESIS_GATE_MAXBUG];

/* Parse a comma-separated id list into the armed set. NULL/empty => disarm. */
void thesis_gate_set(const char *s)
{
	int i;

	thesis_gate_loaded = 1;
	for (i = 0; i < THESIS_GATE_MAXBUG; i++)
	{
		thesis_gate_armed[i] = 0;
		thesis_fire_count[i] = 0;
		thesis_fire_agent[i] = 0;
		thesis_fire_body[i]  = -1;
	}
	if (!s || !*s)
	{
		return;
	}
	while (*s)
	{
		while (*s == ',' || *s == ' ')
		{
			s++;
		}
		if (*s >= '0' && *s <= '9')
		{
			int v = 0;

			while (*s >= '0' && *s <= '9')
			{
				v = v * 10 + (*s++ - '0');
			}
			if (v >= 0 && v < THESIS_GATE_MAXBUG)
			{
				thesis_gate_armed[v] = 1;
			}
		}
		else if (*s)
		{
			s++;
		}
	}
}

int thesis_armed(int id)
{
	if (!thesis_gate_loaded)
	{
		return 0;
	}
	return (id >= 0 && id < THESIS_GATE_MAXBUG) ? thesis_gate_armed[id] : 0;
}

void thesis_fired(int id)
{
	if (id >= 0 && id < THESIS_GATE_MAXBUG)
	{
		thesis_fire_count[id]++;
	}
}

/* `body` is the authoritative client number that caused the guarded branch to
 * run, or -1 for a site with no body (a map-script action). */
void thesis_fired_by(int id, int body)
{
	if (id < 0 || id >= THESIS_GATE_MAXBUG)
	{
		return;
	}
	thesis_fire_count[id]++;
	thesis_fire_body[id] = body;
	if (body >= 0 && ThesisCtl_IsControlled(body))
	{
		thesis_fire_agent[id]++;
	}
}

/*
 * SABOTAGE ROUTES (section 1.5 rule 2). A detector must fire when the
 * authoritative variable it reads is perturbed by a route that is NOT the
 * injection; otherwise its only divergence generator is the injection's own
 * guard and it is a closed loop. Each sabotage id S6x perturbs the SAME
 * authoritative observable as bug 6x, at a DIFFERENT site, and is compiled in
 * ONLY when THESIS_SABOTAGE is defined. The evaluation binary is built without
 * it, so the branches and the cvar name are not present in that object at all
 * -- verifiable with `strings qagame.mp.x86_64.so | grep thesis_sabotage`.
 */
#ifdef THESIS_SABOTAGE
char thesis_sab_armed[THESIS_GATE_MAXBUG];

void thesis_sab_set(const char *s)
{
	int i;

	for (i = 0; i < THESIS_GATE_MAXBUG; i++)
	{
		thesis_sab_armed[i] = 0;
	}
	if (!s || !*s)
	{
		return;
	}
	while (*s)
	{
		while (*s == ',' || *s == ' ')
		{
			s++;
		}
		if (*s >= '0' && *s <= '9')
		{
			int v = 0;

			while (*s >= '0' && *s <= '9')
			{
				v = v * 10 + (*s++ - '0');
			}
			if (v >= 0 && v < THESIS_GATE_MAXBUG)
			{
				thesis_sab_armed[v] = 1;
			}
		}
		else if (*s)
		{
			s++;
		}
	}
}

int thesis_sabotage(int id)
{
	return (id >= 0 && id < THESIS_GATE_MAXBUG) ? thesis_sab_armed[id] : 0;
}
#endif /* THESIS_SABOTAGE */

#else  /* extern view for every other TU */

extern int  thesis_gate_loaded;
extern char thesis_gate_armed[THESIS_GATE_MAXBUG];
extern long thesis_fire_count[THESIS_GATE_MAXBUG];
extern long thesis_fire_agent[THESIS_GATE_MAXBUG];
extern int  thesis_fire_body[THESIS_GATE_MAXBUG];

extern void thesis_gate_set(const char *s);
extern int  thesis_armed(int id);
extern void thesis_fired(int id);
extern void thesis_fired_by(int id, int body);

#ifdef THESIS_SABOTAGE
extern char thesis_sab_armed[THESIS_GATE_MAXBUG];
extern void thesis_sab_set(const char *s);
extern int  thesis_sabotage(int id);
#endif

#endif /* THESIS_GATE_OWNER */

#endif /* THESIS_GATE_H */
