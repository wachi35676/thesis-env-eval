"""ET: Legacy refill causes ETM-RF-*, 2026-12-14/15 (refill by adding, D164, D167(d), D169). Standard library only.

Design: D:/wt/core-reflex/analysis/bugfix-2026-12-13/refill/et_legacy/DESIGN.md (copy in bugs-work/rf/DESIGN-ETRF-2026-12-14.md).
The frozen files design_20261207.py, custom_20261207.py, custom_etm2_20261207.py, custom_luger_20261207.py are NOT edited; the
readings of custom_20261207.ctx (hit, kill, head, killhead, speed, air, hurt, distance) are reused unchanged.

Row fields
  id, kind (P, RP), tier, steps (the chain, for the label table)
  ev      KILL (the agent's MP40 kill, ctx "kill") or HIT (the agent's MP40 hit on a living enemy, ctx "hit")
  vchain  the victim chain: the number of EARLIER own MP40 hit steps on the SAME victim (the event's target) that the event needs,
          counted inside the victim memory (custom_refill_20261214.py): own hit steps on that victim within the last W = 5 s of game
          time, forgotten when the agent kills that victim or when that victim is printed not alive (down, gibbed or in limbo).
          HK = KILL with vchain 1, HHK = KILL with 2, HHHK = KILL with 3; HH = HIT with 1, HHH = HIT with 2.
  cond    reflex terms on the event, in the frozen row vocabulary of design_20261207 (speed_min, dist_min, hurt_s, air, head), read by
          custom_20261207.row_passes unchanged
  ch, bit the effect channel and bit (D = scoreboard death counter PERS_KILLED, K = scoreboard kill counter sess.kills); the patch adds
          2^bit when it acts. The 13 (channel, bit) slots are the ones the frozen 39 cause set does not use: the eleven compiled but
          never armed candidates of 2026-12-07 (ETM-R-07..R-11 D7..D11, ETM-RP-03 D29, RP-04 D30, RP-18 K5, RP-20 K7, RP-22 K9,
          ETL-RP-04 K21) are NOT compiled into the refill build, and K22, K23 were never assigned.
"""
D, K = "D", "K"
W_S = 5.0   # victim memory window, seconds of game time (fixed before any run; the screen read 5, 10 and no limit equally)

ROWS_RF = [
 # ---------------- P: the kill depends on the victim's health that the agent's own earlier hits lowered ----------------
 dict(id="ETM-RF-P01", kind="P", tier="simple", ev="KILL", vchain=1, cond={}, ch=D, bit=7,
      steps="HIT v > KILL v (own MP40 hit on the victim, then the kill of the same victim, within 5 s)"),
 dict(id="ETM-RF-P02", kind="P", tier="complex", ev="KILL", vchain=2, cond={}, ch=D, bit=8,
      steps="HIT v > HIT v > KILL v (two earlier own hit steps on the same victim)"),
 dict(id="ETM-RF-P03", kind="P", tier="complex", ev="KILL", vchain=3, cond={}, ch=D, bit=9,
      steps="HIT v > HIT v > HIT v > KILL v (three earlier own hit steps on the same victim)"),
 # lenient reading (stated in the design): a later hit needs the victim to have survived the earlier ones, no stronger dependence
 dict(id="ETM-RF-P04", kind="P", tier="simple", ev="HIT", vchain=1, cond={}, ch=D, bit=10,
      steps="HIT v > HIT v (a second own hit step on a victim it already damaged, lenient reading)"),
 dict(id="ETM-RF-P05", kind="P", tier="complex", ev="HIT", vchain=2, cond={}, ch=D, bit=11,
      steps="HIT v > HIT v > HIT v (a third own hit step on the same victim, lenient reading)"),
 # ---------------- RP: the P chain whose last step needs a reflex competence the coach's ladder lacks ----------------
 dict(id="ETM-RF-RP01", kind="RP", tier="complex", ev="KILL", vchain=1, cond={"speed_min": 200, "dist_min": 800}, ch=D, bit=29,
      steps="HIT v > KILL v / the kill 800+ away while moving 200+"),
 dict(id="ETM-RF-RP02", kind="RP", tier="complex", ev="KILL", vchain=1, cond={"speed_min": 200, "hurt_s": 1.0}, ch=D, bit=30,
      steps="HIT v > KILL v / the kill while moving 200+ within 1 s after taking enemy damage"),
 dict(id="ETM-RF-RP03", kind="RP", tier="complex", ev="KILL", vchain=1, cond={"air": True}, ch=K, bit=5,
      steps="HIT v > KILL v / the kill while airborne"),
 dict(id="ETM-RF-RP04", kind="RP", tier="complex", ev="KILL", vchain=1, cond={"speed_min": 200, "head": True}, ch=K, bit=7,
      steps="HIT v > KILL v / a headshot kill while moving 200+"),
 dict(id="ETM-RF-RP05", kind="RP", tier="complex", ev="KILL", vchain=2, cond={"speed_min": 200, "dist_min": 800}, ch=K, bit=9,
      steps="HIT v > HIT v > KILL v / the kill 800+ away while moving 200+"),
 dict(id="ETM-RF-RP06", kind="RP", tier="complex", ev="KILL", vchain=2, cond={"speed_min": 200, "hurt_s": 1.0}, ch=K, bit=21,
      steps="HIT v > HIT v > KILL v / the kill while moving 200+ within 1 s after taking enemy damage"),
 dict(id="ETM-RF-RP07", kind="RP", tier="complex", ev="HIT", vchain=1, cond={"air": True}, ch=K, bit=22,
      steps="HIT v > HIT v / the second hit while airborne (lenient prefix)"),
 dict(id="ETM-RF-RP08", kind="RP", tier="complex", ev="HIT", vchain=2, cond={"speed_min": 200, "dist_min": 800, "hurt_s": 1.0}, ch=K, bit=23,
      steps="HIT v > HIT v > HIT v / the third hit 800+ away while moving 200+ within 1 s after taking enemy damage (lenient prefix)"),
]
BY_ID_RF = {r["id"]: r for r in ROWS_RF}
FROZEN_SLOTS_FREED = {("D", 7): "ETM-R-07", ("D", 8): "ETM-R-08", ("D", 9): "ETM-R-09", ("D", 10): "ETM-R-10", ("D", 11): "ETM-R-11",
                      ("D", 29): "ETM-RP-03", ("D", 30): "ETM-RP-04", ("K", 5): "ETM-RP-18", ("K", 7): "ETM-RP-20",
                      ("K", 9): "ETM-RP-22", ("K", 21): "ETL-RP-04", ("K", 22): None, ("K", 23): None}
assert {(r["ch"], r["bit"]) for r in ROWS_RF} == set(FROZEN_SLOTS_FREED) and len(ROWS_RF) == 13
