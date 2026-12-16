"""ET: Legacy more-bugs design table, 2026-12-07 (bug label rule of 2026-12-07). Standard library only.

One row per new cause (ids ETM-*). The same row drives the stream gate (custom_20261207.py) and the guarded C patch
(make_armed_set_20261207.py), so the gate and the patch read the same definition.

Row fields
  id, kind (R, P, RP), tier (simple, complex), steps (the chain, game enforced links, for the label table)
  ev      the last event: HIT (the agent's MP40 round damages a living enemy), KILL (the agent kills an enemy with the MP40),
          GAIN (the MP40 reserve rises), RLD (an MP40 reload moves rounds from reserve to clip), HEAL (a health cabinet heals the agent),
          FIRE (the agent fires an MP40 round), DEATH (the agent dies)
  pre     prefix conditions on the agent's life: SR0 (the life spawned with an empty MP40 reserve), S30 (SR0 and more than 30 MP40
          rounds fired in the life: the 31st round needs a refilled clip, which is a reserve gain then a reload, or the two step weapon
          swap route of picking up an enemy Thompson then a loaded MP40, g_items.c:423-434, 481-486, 530, 555), S60 (SR0 and more than 60
          rounds: GAIN > refill > refill, the second refill forced by the 30 round clip; one gain can fund both reloads), RSP (the life began by a respawn after a
          death in this round), RSP2 (the life began by a respawn after two or more deaths in this round), R0G (an earlier reload in this life left the reserve at 0)
  cond    reflex or event conditions on the last event (see custom_20261207.py for the stream reading and make_armed_set for the C)
  ch, bit the effect channel and bit: D = the agent's scoreboard death counter (PERS_KILLED), K = its scoreboard kill counter
          (sess.kills). The patch adds 2^bit to the counter when it acts. Both counters are statistics only (no game rule, no body reads them).
"""
D, K = "D", "K"

ROWS = [
 # ---------------- R: one event with a reflex condition, no game enforced chain ----------------
 dict(id="ETM-R-01", kind="R", tier="simple", ev="HIT", pre=[], cond={"dist_min": 800}, steps="far hit (800 units or more)"),
 dict(id="ETM-R-02", kind="R", tier="simple", ev="HIT", pre=[], cond={"head": True}, steps="headshot"),
 dict(id="ETM-R-03", kind="R", tier="simple", ev="HIT", pre=[], cond={"speed_min": 300}, steps="hit while moving at 300 or more (above the 256 run speed)"),
 dict(id="ETM-R-04", kind="R", tier="simple", ev="HIT", pre=[], cond={"air": True}, steps="hit while airborne"),
 dict(id="ETM-R-05", kind="R", tier="simple", ev="KILL", pre=[], cond={"dist_max": 200}, steps="kill within 200 units"),
 dict(id="ETM-R-06", kind="R", tier="simple", ev="KILL", pre=[], cond={"prevkill_s": 3.0}, steps="kill within 3 s of the previous kill"),
 dict(id="ETM-R-07", kind="R", tier="simple", ev="HIT", pre=[], cond={"hurt_s": 1.0}, steps="hit within 1 s after taking enemy damage (reaction)"),
 dict(id="ETM-R-08", kind="R", tier="simple", ev="HIT", pre=[], cond={"hits": [4, 0.8]}, steps="fourth hit within 0.8 s (tracking burst)"),
 dict(id="ETM-R-09", kind="R", tier="simple", ev="KILL", pre=[], cond={"head": True}, steps="headshot kill"),
 dict(id="ETM-R-10", kind="R", tier="simple", ev="KILL", pre=[], cond={"dist_min": 700}, steps="kill 700 units or more away"),
 dict(id="ETM-R-11", kind="R", tier="simple", ev="HIT", pre=[], cond={"dist_max": 150}, steps="point blank hit (150 units or less)"),
 dict(id="ETM-R-12", kind="R", tier="complex", ev="HIT", pre=[], cond={"dist_min": 600, "speed_min": 200}, steps="hit 600+ away while moving 200+"),
 dict(id="ETM-R-13", kind="R", tier="complex", ev="HIT", pre=[], cond={"head": True, "dist_min": 500}, steps="headshot 500+ away"),
 dict(id="ETM-R-14", kind="R", tier="complex", ev="HIT", pre=[], cond={"air": True, "dist_min": 400}, steps="airborne hit 400+ away"),
 dict(id="ETM-R-15", kind="R", tier="complex", ev="KILL", pre=[], cond={"prevkill_s": 3.0, "dist_min": 500}, steps="kill 500+ away within 3 s of the previous kill"),
 dict(id="ETM-R-16", kind="R", tier="complex", ev="HIT", pre=[], cond={"head": True, "hurt_s": 1.0}, steps="headshot within 1 s after taking enemy damage"),
 dict(id="ETM-R-17", kind="R", tier="complex", ev="HIT", pre=[], cond={"speed_min": 200, "hurt_s": 1.0}, steps="hit while moving 200+ within 1 s after taking enemy damage"),
 dict(id="ETM-R-18", kind="R", tier="complex", ev="HIT", pre=[], cond={"head": True, "heads": [2, 2.0]}, steps="second headshot within 2 s"),
 # ---------------- P: a game enforced chain of two or more steps, no reflex condition ----------------
 # A bare aimed hit or kill as the last step is not counted as a reflex condition (the rule lists distance, time window, motion,
 # headshot, several hits, tracking, reaction). This reading is disclosed. Rows built on a respawn latch (DEATH > RESPAWN > x) were
 # dropped after the blind label audit: x does not depend on the respawn.
 dict(id="ETM-P-01", kind="P", tier="simple", ev="RLD", pre=["SR0"], cond={}, steps="GAIN (reserve empty at spawn) > RLD"),
 dict(id="ETM-P-02", kind="P", tier="complex", ev="HIT", pre=["S30"], cond={}, steps="GAIN > RLD > hit with a reloaded round (shot 31 or later)"),
 dict(id="ETM-P-03", kind="P", tier="complex", ev="KILL", pre=["S30"], cond={}, steps="GAIN > RLD > kill with a reloaded round"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-04", kind="P", tier="simple", ev="GAIN", pre=["SR0"], cond={"res_min": 60}, steps="GAIN > GAIN (reserve reaches 60)"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-05", kind="P", tier="complex", ev="GAIN", pre=["SR0"], cond={"res_min": 90}, steps="GAIN > GAIN > GAIN (reserve reaches 90, the cap)"),
 # DROPPED (second blind label audit 2026-12-07, A: a medic spawns below its own max health, g_client.c:3393-3396 against 1442-1445, so a cabinet heal needs no earlier step): dict(id="ETM-P-06", kind="P", tier="simple", ev="HEAL", pre=[], cond={"hurt_life": True}, steps="HURT (health below max) > cabinet HEAL"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-07", kind="P", tier="complex", ev="HEAL", pre=["RSP"], cond={}, steps="DEATH > RESPAWN > HURT > cabinet HEAL"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-08", kind="P", tier="complex", ev="GAIN", pre=["RSP"], cond={}, steps="DEATH > RESPAWN > GAIN"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-09", kind="P", tier="complex", ev="RLD", pre=["RSP", "SR0"], cond={}, steps="DEATH > RESPAWN > GAIN > RLD"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-10", kind="P", tier="complex", ev="HIT", pre=["RSP"], cond={}, steps="DEATH > RESPAWN > hit"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-11", kind="P", tier="complex", ev="KILL", pre=["RSP"], cond={}, steps="DEATH > RESPAWN > kill"),
 dict(id="ETM-P-12", kind="P", tier="complex", ev="FIRE", pre=["S30"], cond={}, steps="GAIN > RLD > fire a reloaded round (shot 31 or later)"),
 dict(id="ETM-P-13", kind="P", tier="simple", ev="RLD", pre=["SR0"], cond={"res_after": 0}, steps="GAIN > RLD that empties the reserve"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain: the final GAIN does not depend on the emptying reload): dict(id="ETM-P-14", kind="P", ev="GAIN", pre=["SR0", "R0G"], steps="GAIN > RLD that empties the reserve > GAIN"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-15", kind="P", tier="complex", ev="GAIN", pre=["RSP", "SR0"], cond={"res_min": 60}, steps="DEATH > RESPAWN > GAIN > GAIN (reserve 60)"),
 dict(id="ETM-P-17", kind="P", tier="complex", ev="HIT", pre=["S60"], cond={}, steps="GAIN > RLD > RLD > hit with round 61 or later (two reloads forced by the 30 round clip)"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-18", kind="P", tier="complex", ev="HIT", pre=["RSP2"], cond={}, steps="DEATH > RESPAWN > DEATH > RESPAWN > hit"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-19", kind="P", tier="complex", ev="KILL", pre=["RSP2"], cond={}, steps="DEATH > RESPAWN > DEATH > RESPAWN > kill"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-P-20", kind="P", tier="complex", ev="GAIN", pre=["RSP2"], cond={}, steps="DEATH > RESPAWN > DEATH > RESPAWN > GAIN"),
 dict(id="ETM-P-21", kind="P", tier="complex", ev="FIRE", pre=["S60"], cond={}, steps="GAIN > RLD > RLD > fire round 61 or later (two reloads forced by the 30 round clip)"),
 dict(id="ETM-P-22", kind="P", tier="complex", ev="KILL", pre=["S60"], cond={}, steps="GAIN > RLD > RLD > kill with round 61 or later"),
 # ---------------- RP: a strict chain whose last step is a reflex condition ----------------
 dict(id="ETM-RP-01", kind="RP", tier="complex", ev="HIT", pre=["S30"], cond={"dist_min": 800}, steps="GAIN > RLD / far hit with a reloaded round"),
 dict(id="ETM-RP-02", kind="RP", tier="complex", ev="HIT", pre=["S30"], cond={"head": True}, steps="GAIN > RLD / headshot with a reloaded round"),
 dict(id="ETM-RP-03", kind="RP", tier="complex", ev="HIT", pre=["S30"], cond={"speed_min": 300}, steps="GAIN > RLD / hit while moving 300+ with a reloaded round"),
 dict(id="ETM-RP-04", kind="RP", tier="complex", ev="HIT", pre=["S30"], cond={"air": True}, steps="GAIN > RLD / airborne hit with a reloaded round"),
 dict(id="ETM-RP-05", kind="RP", tier="complex", ev="KILL", pre=["S30"], cond={"prevkill_s": 3.0}, steps="GAIN > RLD / kill within 3 s of the previous kill"),
 dict(id="ETM-RP-06", kind="RP", tier="complex", ev="HIT", pre=["S30"], cond={"hurt_s": 1.0}, steps="GAIN > RLD / reaction hit within 1 s of enemy damage"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-07", kind="RP", tier="complex", ev="HIT", pre=["RSP"], cond={"head": True}, steps="DEATH > RESPAWN / headshot"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-08", kind="RP", tier="complex", ev="HIT", pre=["RSP"], cond={"dist_min": 800}, steps="DEATH > RESPAWN / far hit"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-09", kind="RP", tier="complex", ev="HIT", pre=["RSP"], cond={"speed_min": 280}, steps="DEATH > RESPAWN / moving hit"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-10", kind="RP", tier="complex", ev="HIT", pre=["RSP"], cond={"air": True}, steps="DEATH > RESPAWN / airborne hit"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-11", kind="RP", tier="complex", ev="KILL", pre=["RSP"], cond={"dist_max": 200}, steps="DEATH > RESPAWN / close kill"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-12", kind="RP", tier="complex", ev="HIT", pre=["RSP"], cond={"hurt_s": 1.0}, steps="DEATH > RESPAWN / reaction hit"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-13", kind="RP", tier="complex", ev="KILL", pre=["RSP"], cond={"prevkill_s": 3.0}, steps="DEATH > RESPAWN / kill within 3 s of the previous kill"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-14", kind="RP", tier="complex", ev="HIT", pre=["RSP", "S30"], cond={"head": True}, steps="DEATH > RESPAWN > GAIN > RLD / headshot"),
 dict(id="ETM-RP-15", kind="RP", tier="complex", ev="KILL", pre=["S30"], cond={"dist_min": 700}, steps="GAIN > RLD / kill 700+ away"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-16", kind="RP", tier="complex", ev="KILL", pre=["RSP"], cond={"dist_min": 700}, steps="DEATH > RESPAWN / kill 700+ away"),
 # DROPPED (blind label audit 2026-12-07, not a game enforced chain): dict(id="ETM-RP-17", kind="RP", tier="complex", ev="HIT", pre=["RSP"], cond={"dist_max": 150}, steps="DEATH > RESPAWN / point blank hit"),
 dict(id="ETM-RP-18", kind="RP", tier="complex", ev="KILL", pre=["S30"], cond={"dist_max": 200}, steps="GAIN > RLD / close kill (200 or less) with a reloaded round"),
 dict(id="ETM-RP-19", kind="RP", tier="complex", ev="HIT", pre=["S30"], cond={"hits": [4, 0.8]}, steps="GAIN > RLD / fourth hit within 0.8 s with reloaded rounds"),
 dict(id="ETM-RP-20", kind="RP", tier="complex", ev="HIT", pre=["S30"], cond={"dist_max": 150}, steps="GAIN > RLD / point blank hit with a reloaded round"),
 dict(id="ETM-RP-21", kind="RP", tier="complex", ev="KILL", pre=["S30"], cond={"head": True}, steps="GAIN > RLD / headshot kill with a reloaded round"),
 dict(id="ETM-RP-22", kind="RP", tier="complex", ev="HIT", pre=["S30"], cond={"dist_min": 600, "speed_min": 200}, steps="GAIN > RLD / hit 600+ away while moving 200+ with a reloaded round"),
 dict(id="ETM-RP-23", kind="RP", tier="complex", ev="HIT", pre=["S60"], cond={"dist_min": 800}, steps="GAIN > RLD > RLD / far hit with round 61 or later"),
 dict(id="ETM-RP-24", kind="RP", tier="complex", ev="HIT", pre=["S60"], cond={"hits": [4, 0.8]}, steps="GAIN > RLD > RLD / fourth hit within 0.8 s with round 61 or later"),
 dict(id="ETM-RP-25", kind="RP", tier="complex", ev="HIT", pre=["S30"], cond={"hurt_s": 1.0, "dist_min": 400}, steps="GAIN > RLD / reaction hit 400+ away within 1 s of enemy damage, reloaded round"),
]

# effect channel assignment: D bits 1..30 first (R rows, the most frequent events, then P), then K bits 2..23 (rarer chain events).
# K stays at 2^23 or below so the signed kill counter cannot wrap inside an episode (a wrap would make the hook clamp d_kills to 0).
def _assign():
    d, k = list(range(1, 31)), list(range(2, 24))
    for r in ROWS:
        if d:
            r["ch"], r["bit"] = D, d.pop(0)
        else:
            r["ch"], r["bit"] = K, k.pop(0)
_assign()
BY_ID = {r["id"]: r for r in ROWS}

# server side margins (gate inside patch): the patch condition is evaluated at the call, the gate at control step boundaries
MARGIN = {"dist": 100.0, "speed": 30.0, "window_ms": 150}
