"""LibreQuake PLAN BUG ROUND gate LQ8PB, 2026-12-16 (D193o, branch planbugs-librequake-2026-12-16). Written by bugs-work/planbugs/make_module.py.
A COPY of the round 2 module custom_refill2_2026_12_15.py (tagged, not edited, still loaded for its own causes) with exactly these changes:
  (1) the gate is registered as "LQ8PB"; the oracle LQ8_COUNTER stays registered by the frozen module;
  (2) two added event links, judged once per frame at the agent's weapon_fired event of tick k, all exact on frame ticks:
        {"ev": "blast", "weapon": w, "amount": a, "run": n, "hurt_n": h, "hurt_s": s}
            a weapon_fired event with the detail of weapon w (shotgun or super_shotgun) and at least one agent hit event at k, and
            amount a            the largest hit amount at k is >= a (optional)
            run n               the last n shell fires up to k (weapon_fired with detail weapon_1 or weapon_2) each have an agent hit
                                event at their own tick (optional)
            hurt_n h, hurt_s s  the h-th latest HURT tick before k lies at most round(s*60) frames before k (optional; HURT is a
                                damage_taken event with a source; one tick counts once)
        {"ev": "blastkill", "weapon": w, "amount": a, "revenge_s": r, "victim": c}
            as blast (the hurt and run options included), and one victim has at k a hit of amount >= a AND the agent's kill event;
            with revenge_s it was also the source of a damage_taken event of the agent at a tick < k at most round(r*60) frames
            before k (the latest such tick); with victim its classname is c
  (3) two added links read from the step's ammunition and the step's frame events:
        {"ev": "gunup", "bit": b}    the switchup event narrowed to a weapon: a pickup frame that gains the items bit b while the axe
            was held and 0 shells were left at the end of the frame before. Pass when the step starts with the axe and 0 shells (or
            the game's forced switch off the empty shotgun lies certainly before, as for switchup) and no pickup lies before it in
            the step; else maybe. The tick is the pickup's own.
        {"ev": "dry", "weapon": w}   the weapon_fired event (detail of weapon w) at whose frame end the agent has 0 shells.
            shells after the shot = shells at the step start minus the shot's cost (super shotgun 2, or 1 with one shell left,
            weapons.qc 343-360) when no pickup of the step lies before the shot; = shells at the step end when none lies after it;
            with pickups on both sides it is a maybe at that tick. One shell shot per step at most (refire 0.5 s = 30 frames).
Patch side: support blocks SUPPB-DEFS, SUPPB-TRK (before every cause of the frame) and SUPPB-END (after them, so stamps read by a
cause are strictly earlier). Round 2 docstring follows.

LibreQuake REFILL ROUND 2 gate LQ8RF2, 2026-12-15 (refill engineer, branch refill2-librequake-2026-12-15, briefs
BRIEF-NEWCAUSES-2026-12-14.md, BRIEF-ADDENDUM-LEAD3-2026-12-15.md, ROUND2-NOTES-2026-12-15.md). A COPY of the round 1 module
custom_refill_2026_12_14.py (tagged, not edited and still loaded for the round 1 causes) with exactly these changes:
  (1) the gate is registered as "LQ8RF2"; the oracle LQ8_COUNTER stays registered by the frozen module;
  (2) added run conditions, all on frame ticks inside one life. Two words are used throughout. A KILL FRAME is a tick with at
      least one agent kill event (two kills of one blast are one kill frame). An AMMO FIRE is a weapon_fired event whose
      detail is not weapon_4096 (the axe spends no ammo). HURT is a damage_taken event with a T_Damage source (frozen _hurt).
        kill  calm_n n                 the n-th kill frame since the life's latest hurt tick (that tick included; no hurt in
                                       the life: since the life start)
        kill  eff_n n, eff_fires m     each of the last n kill frames up to k has at most m ammo fires after the kill frame
                                       before it (the life start for the first) up to and including its own tick
        kill  kf_count n, kf_window_s w   the kill frame n-1 kill frames earlier lies at most round(w*60) frames before k
        kill  nohurt_n n               the life's n-th or a later kill frame with no hurt at a tick <= k in the life
      and one added event link:
        {"ev": "fullrun", "n": n, "amount": a}   an ammo fire with the shotgun (detail weapon_1) that is the n-th or a later
                                       in a row of shotgun ammo fires whose largest agent hit amount at that tick is >= a
      Every frozen and round 1 option keeps its meaning byte for byte. The patch replicates each of them with running counters
      in support block SUPRF2-TRK (order inside a frame: hurt, then fire, then kill).
Round 1 docstring follows.

LibreQuake REFILL gate LQ8RF, 2026-12-14 (refill engineer, branch refill-librequake-2026-12-14, brief
BRIEF-NEWCAUSES-2026-12-14.md). A COPY of custom_2026_12_08.py (the frozen freeze3 module, not edited and still loaded for
the frozen causes) with exactly these changes, nothing else:
  (1) the gate is registered as "LQ8RF" (the frozen module keeps "LQ8"); the oracle LQ8_COUNTER is NOT registered here (the
      frozen module registers it, the refill causes use it unchanged);
  (2) three added event link options, each exact on frame ticks and each replicated by the refill tracker stamps
      (ufa_lhit, ufa_lpick in support block SUPRF-END):
        pick  after_hit_s h    the latest hit event of the agent at a tick < p in this life lies at most round(h*60)
                               frames before p (a pickup while firing on a monster)
        kill  after_pick_s a   the latest pickup event of the agent at a tick < k in this life lies at most round(a*60)
                               frames before k
        kill  after_kill_s w   the latest agent kill event at a tick < k (an EARLIER frame) in this life lies at most
                               round(w*60) frames before k
      Every frozen option keeps its frozen meaning byte for byte.
Frozen docstring follows.

LibreQuake gates and oracle of the repair round, 2026-12-08 (bug worker, bugs-librequake, freeze3 candidate).

Why a new module: the freeze2 mix check found gate and patch disagreeing because the gates read the weapon, the ammo and
the agent's aliveness at control step ends while the patches read them inside the 1/60 s server frame. This module reads the
hook's own frame events (ufa_hook.c 228-298, every event carries its frame tick) and the patches replicate the same events
in QuakeC from the same end of frame quantities (the tracker block at the top of StartFrame). Gate and patch then apply the
same rule to the same event list.

One gate type, LQ8, a chain of links in one life of the agent (a life starts at the episode start or at a respawn event; the
single player map restarts at a respawn, so every QuakeC global and field restarts with it):
  cfg = {"type": "LQ8", "links": [link, ...]}
  link i completes at its first qualifying event (or step) strictly after the tick at which link i-1 completed (the
  patch advances at most one link per server frame). The cause fires once per life, at the first qualifying event of the
  LAST link, and only if the agent is alive at the end of that event's frame (no death event at a tick <= it in the life).
  The patch writes its counter at the start of the next server frame (StartFrame of tick F+1), so the expected firing step
  is the control step containing tick F+1. A link may carry within_s: its event lies at most round(within_s*60) frames
  after the completion of the link before (only the life's first completion of that link opens the window).

Event links (exact on frame ticks):
  {"ev": "kill"}   an agent kill event (source self) at tick k, optional conditions:
      count n, window_s w   the agent kill n-1 kills earlier in the life lies at most round(w*60) frames before k
      after_hurt_s h        the latest damage_taken event of the agent at a tick < k with a T_Damage source lies at most
                            round(h*60) frames before k
      weapon_fired [w...]   a weapon_fired event of the agent at tick k whose detail is weapon_<w> (hitscan weapons deal
                            their damage in the frame they spend ammo)
      after_axe_s a         the latest weapon_fired event at a tick <= k has detail weapon_4096 (the axe) and lies at most
                            round(a*60) frames before k
      revenge_s r           a damage_taken event of the agent whose source is the victim lies at most round(r*60) frames
                            before k (tick < k)
      untouched true        no hit event on the victim at a tick < k in this life (killed in the frame it was first hit)
  {"ev": "pick"}   a pickup event at tick p, optional after_hurt_s, after_kill_s (latest agent kill at a tick < p within the
                   window), bits (the event's gained items bits AND bits is not 0)
  {"ev": "gain", "bit": b}   a pickup event whose gained bits contain b
  {"ev": "fired", "weapon": [w...]}   a weapon_fired event with detail weapon_<w>
  {"ev": "multihit", "n": n}  n or more hit events on distinct victims at one tick, optional weapon_fired as for kill
  {"ev": "track", "n": n, "window_s": w}   a hit event on victim X at tick f such that X has hit events at n or more distinct
                   ticks inside [f - round(w*60), f] in this life
  {"ev": "kill_class", "victim": [cls...]}   an agent kill event of one of these classes
  {"ev": "secret"}  an objective event secret_found

Step links (anywhere in a chain). The patch reads them on the frame snapshot; the gate sees only step ends and the step's
frame events, so each step is pass (certain, at a frame tick in [lo, hi]), maybe (possible) or nothing. Every step link
needs the agent alive at the start of the step; a pass also needs it alive at the end (else maybe).
  {"ev": "dryleave"}   patch: the super shotgun held at the end of frame F-1, not at the end of F, 0 shells at the end of F.
                       pass: the super shotgun at the start of the step, another weapon at the end, 0 shells at the end, no
                       pickup event and no shotgun (weapon_1) fired event in the step; interval the whole step.
                       maybe: the super shotgun at the start and a pickup event in the step with 0 shells at the start or a
                       shell weapon fired in the step.
  {"ev": "switchup"}   patch: a pickup frame with the axe held and 0 shells at the end of F-1 and shells > 0 at the end of F.
                       pass: the axe and 0 shells at the start of the step, pickup events, shells > 0 at the end; interval the
                       first to the last pickup tick.  maybe: the same from a shotgun or super shotgun held at 0 shells.
  {"ev": "single"}     patch: a weapon_fired frame with the super shotgun held at its end, shells 1 at the end of F-1 and 0
                       at the end of F.  pass: the step's first super shotgun fired event has no pickup at or before it and
                       no fired event before it, and shells are 1 at the start; interval that tick.  maybe: otherwise.
  {"ev": "rock2"}      patch: a pickup frame with no items bit gained and rockets + 2 (an ogre's backpack, the only source of
                       a 2 rocket rise on lq_e0m6: ogre_die3 monsters/ogre.qc 435-441, DropBackpack items.qc 1822-1870;
                       rocket boxes give 5).  pass: exactly one pickup event in the step, detail items_0, rockets + 2 over
                       the step, no grenade (weapon_16) or rocket (weapon_32) fired event.  maybe: a rise >= 2 with two or
                       more pickups, or with a grenade or rocket fired.

Oracle LQ8_COUNTER: the per step rise of a game global counter (total_monsters, total_secrets or killed_monsters), field k
  = bit k of the rise above low_bits. Death steps are read (counters persist until the map restart); a step with a respawn,
  a level change or an intermission compares against the value at step 0 (the map load value) instead of the previous step.
Standard library only.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate
from ufa.bugs.stream import Stream

FPS = 60
W_AXE, W_SG, W_SSG = 4096, 1, 2
WNAME = {"axe": 4096, "shotgun": 1, "super_shotgun": 2, "nailgun": 4, "super_nailgun": 8, "grenade_launcher": 16,
         "rocket_launcher": 32, "lightning": 64}
STEP_LINKS = ("dryleave", "switchup", "single", "rock2", "dry", "gunup")


def _fr(sec) -> int:
    return round(float(sec) * FPS)


def _wnum(detail) -> int | None:
    if isinstance(detail, str) and detail.startswith("weapon_"):
        try:
            return int(detail[7:])
        except ValueError:
            return None
    return None


def _bits(detail) -> int:
    if isinstance(detail, str) and detail.startswith("items_"):
        try:
            return int(detail[6:])
        except ValueError:
            return 0
    return 0


class Timeline:
    """Frame events of one episode, split into lives, with the step of every tick."""

    def __init__(self, s: Stream) -> None:
        self.s = s
        self.ticks = [s.tick(t) for t in range(len(s))]
        self.ev = []            # (tick, step, life, event)
        life = 0
        for t in range(1, len(s)):
            for e in s.events(t):
                if not isinstance(e, dict) or e.get("tick") is None:
                    continue
                if e.get("type") == "respawn":
                    life += 1
                self.ev.append((int(e["tick"]), t, life, e))
        self.nlives = life + 1
        self.death = {}         # life -> first death tick
        for (k, t, lf, e) in self.ev:
            if e.get("type") == "death" and lf not in self.death:
                self.death[lf] = k
        self.life_start_step = {0: 0}
        for (k, t, lf, e) in self.ev:
            if e.get("type") == "respawn" and lf not in self.life_start_step:
                self.life_start_step[lf] = t

    def step_of_tick(self, k: int) -> int | None:
        for t in range(1, len(self.ticks)):
            a, b = self.ticks[t - 1], self.ticks[t]
            if a is not None and b is not None and a < k <= b:
                return t
        return None

    def alive_end(self, life: int, k: int) -> bool:
        d = self.death.get(life)
        return d is None or d > k

    def life_events(self, life: int):
        return [(k, t, e) for (k, t, lf, e) in self.ev if lf == life]


# ---------------------------------------------------------------- event link qualification (frame exact)
def _is(e, typ, src=AGENT):
    return e.get("type") == typ and (src is None or e.get("source") == src)


def _hurt(e):
    return e.get("type") == "damage_taken" and e.get("target") == AGENT and e.get("source") is not None


def _ammo_fire(e):
    return _is(e, "weapon_fired") and _wnum(e.get("detail")) != W_AXE


def _hurt_ok(link, strictly, k) -> bool:
    if link.get("after_hurt_s") is None:
        return True
    hs = [x[0] for x in strictly if _hurt(x[2])]
    return bool(hs) and k - hs[-1] <= _fr(link["after_hurt_s"])


def _qualify_event(link: dict, evs: list, i: int) -> bool:
    """evs: the life's (tick, step, event) list in delivery order; i: index of the candidate event."""
    k, _t, e = evs[i]
    ev = link["ev"]
    before = evs[:i]                    # events delivered before this one (same tick events earlier in the list included)
    strictly = [x for x in before if x[0] < k]
    if ev == "kill":
        if not _is(e, "kill"):
            return False
        if link.get("count", 1) > 1:
            n = int(link["count"]); w = _fr(link["window_s"])
            prev = [x[0] for x in before if _is(x[2], "kill")]
            if len(prev) < n - 1 or k - prev[-(n - 1)] > w:
                return False
        if link.get("after_hurt_s") is not None:
            hs = [x[0] for x in strictly if _hurt(x[2])]
            if not hs or k - hs[-1] > _fr(link["after_hurt_s"]):
                return False
        if link.get("weapon_fired"):
            ws = {WNAME[w] if isinstance(w, str) else int(w) for w in link["weapon_fired"]}
            if not any(x[0] == k and _is(x[2], "weapon_fired") and _wnum(x[2].get("detail")) in ws
                       for x in evs):
                return False
        if link.get("after_axe_s") is not None:
            fs = [x for x in evs if x[0] <= k and _is(x[2], "weapon_fired")]
            if not fs or _wnum(fs[-1][2].get("detail")) != W_AXE or k - fs[-1][0] > _fr(link["after_axe_s"]):
                return False
        if link.get("revenge_s") is not None:
            v = e.get("target")
            hs = [x[0] for x in strictly if _hurt(x[2]) and x[2].get("source") == v]
            if not hs or k - hs[-1] > _fr(link["revenge_s"]):
                return False
        if link.get("untouched"):
            v = e.get("target")
            if any(x[0] < k and _is(x[2], "hit") and x[2].get("target") == v for x in evs):
                return False
        if link.get("victim") and e.get("detail") not in link["victim"]:
            return False
        if link.get("after_pick_s") is not None:          # REFILL option (2)
            ps = [x[0] for x in strictly if _is(x[2], "pickup")]
            if not ps or k - ps[-1] > _fr(link["after_pick_s"]):
                return False
        if link.get("after_kill_s") is not None:          # REFILL option (2)
            ks = [x[0] for x in strictly if _is(x[2], "kill")]
            if not ks or k - ks[-1] > _fr(link["after_kill_s"]):
                return False
        if any(link.get(o) is not None for o in ("calm_n", "eff_n", "kf_count", "nohurt_n")):   # ROUND 2 options (2)
            kf = sorted({x[0] for x in evs if x[0] <= k and _is(x[2], "kill")})
            hurts = [x[0] for x in evs if x[0] <= k and _hurt(x[2])]
            if link.get("calm_n") is not None:
                since = max(hurts) if hurts else -10 ** 9
                if sum(t >= since for t in kf) < int(link["calm_n"]):
                    return False
            if link.get("nohurt_n") is not None and (hurts or len(kf) < int(link["nohurt_n"])):
                return False
            if link.get("kf_count") is not None:
                n = int(link["kf_count"])
                if len(kf) < n or k - kf[-n] > _fr(link["kf_window_s"]):
                    return False
            if link.get("eff_n") is not None:
                n = int(link["eff_n"])
                if len(kf) < n:
                    return False
                fires = [x[0] for x in evs if _ammo_fire(x[2])]
                for j in range(len(kf) - n, len(kf)):
                    a = kf[j - 1] if j > 0 else -10 ** 9
                    if sum(a < t <= kf[j] for t in fires) > int(link["eff_fires"]):
                        return False
        return True
    if ev == "kill_class":
        return _is(e, "kill") and e.get("detail") in link["victim"]
    if ev in ("pick", "gain"):
        if not _is(e, "pickup"):
            return False
        if ev == "gain":
            return bool(_bits(e.get("detail")) & int(link["bit"]))
        if link.get("bits") and not (_bits(e.get("detail")) & int(link["bits"])):
            return False
        if link.get("after_hurt_s") is not None:
            hs = [x[0] for x in strictly if _hurt(x[2])]
            if not hs or k - hs[-1] > _fr(link["after_hurt_s"]):
                return False
        if link.get("after_kill_s") is not None:
            ks = [x[0] for x in strictly if _is(x[2], "kill")]
            if not ks or k - ks[-1] > _fr(link["after_kill_s"]):
                return False
        if link.get("after_hit_s") is not None:           # REFILL option (2)
            hs = [x[0] for x in strictly if _is(x[2], "hit")]
            if not hs or k - hs[-1] > _fr(link["after_hit_s"]):
                return False
        return True
    if ev == "fired":
        ws = {WNAME[w] if isinstance(w, str) else int(w) for w in link["weapon"]}
        return _is(e, "weapon_fired") and _wnum(e.get("detail")) in ws
    if ev == "fullrun":                                   # ROUND 2 link (2)
        if not (_ammo_fire(e) and _wnum(e.get("detail")) == W_SG):
            return False
        ts = [x[0] for x in evs if x[0] <= k and _ammo_fire(x[2]) and _wnum(x[2].get("detail")) == W_SG]
        n = int(link["n"])
        if len(ts) < n:
            return False
        want = set(ts[-n:])
        top: dict[int, float] = {}
        for x in evs:
            if x[0] in want and _is(x[2], "hit"):
                top[x[0]] = max(top.get(x[0], 0.0), float(x[2].get("amount") or 0))
        return all(top.get(t, 0.0) >= float(link["amount"]) for t in want)
    if ev in ("blast", "blastkill"):                      # PLAN BUG ROUND links (2)
        if not (_is(e, "weapon_fired") and _wnum(e.get("detail")) == WNAME[link["weapon"]]):
            return False
        amt: dict = {}
        for x in evs:
            if x[0] == k and _is(x[2], "hit"):
                v = x[2].get("target")
                amt[v] = max(amt.get(v, 0.0), float(x[2].get("amount") or 0))
        a = float(link.get("amount", 0))
        if not amt or max(amt.values()) < a:
            return False
        if ev == "blastkill":
            def good(x):
                if not (x[0] == k and _is(x[2], "kill") and amt.get(x[2].get("target"), -1.0) >= a):
                    return False
                if link.get("victim") and x[2].get("detail") != link["victim"]:
                    return False
                if link.get("revenge_s") is None:
                    return True
                hs = [y[0] for y in evs if y[0] < k and _hurt(y[2]) and y[2].get("source") == x[2].get("target")]
                return bool(hs) and k - max(hs) <= _fr(link["revenge_s"])
            if not any(good(x) for x in evs):
                return False
        if link.get("run") is not None:
            n = int(link["run"])
            ts = sorted({x[0] for x in evs if x[0] <= k and _is(x[2], "weapon_fired") and _wnum(x[2].get("detail")) in (W_SG, W_SSG)})
            hit = {x[0] for x in evs if x[0] <= k and _is(x[2], "hit")}
            if len(ts) < n or any(q not in hit for q in ts[-n:]):
                return False
        if link.get("hurt_n") is not None:
            hs = sorted({x[0] for x in evs if x[0] < k and _hurt(x[2])})
            h = int(link["hurt_n"])
            if len(hs) < h or k - hs[-h] > _fr(link["hurt_s"]):
                return False
        return True
    if ev == "secret":
        return e.get("type") == "objective" and e.get("detail") == "secret_found"
    if ev == "multihit":
        # judged once per tick, at the tick's first hit event
        if not _is(e, "hit") or any(x[0] == k and _is(x[2], "hit") for x in before):
            return False
        tg = {x[2].get("target") for x in evs if x[0] == k and _is(x[2], "hit")}
        if len(tg) < int(link["n"]):
            return False
        if link.get("weapon_fired"):
            ws = {WNAME[w] if isinstance(w, str) else int(w) for w in link["weapon_fired"]}
            if not any(x[0] == k and _is(x[2], "weapon_fired") and _wnum(x[2].get("detail")) in ws for x in evs):
                return False
        if link.get("kill") and not any(x[0] == k and _is(x[2], "kill") for x in evs):
            return False
        return _hurt_ok(link, strictly, k)
    if ev == "track":
        if not _is(e, "hit"):
            return False
        v = e.get("target"); w = _fr(link["window_s"])
        if any(x[0] == k and _is(x[2], "hit") and x[2].get("target") == v for x in before):
            return False            # one judgement per victim and tick
        ts = {x[0] for x in evs if _is(x[2], "hit") and x[2].get("target") == v and k - w <= x[0] <= k}
        return len(ts) >= int(link["n"]) and _hurt_ok(link, strictly, k)
    raise ValueError(f"unknown link {ev}")


# ---------------------------------------------------------------- step link qualification (three valued)
def _wpn(s, t):
    return s.me(t).get("weapon")


def _ammo(s, t, i):
    a = s.extra(t, "ammo") or [0, 0, 0, 0]
    return a[i]


def _step_status(link: dict, s: Stream, t: int, tl: "Timeline") -> tuple[str, int, int] | None:
    """(status, lo, hi) for step link `link` at step t: status 'pass' (the patch's frame event certainly happened in
    step t, at a frame tick in [lo, hi]) or 'maybe' (it may have happened at a tick in [lo, hi]); None: it did not.
    Anchors: switchup and rock2 happen at a pickup event's frame, single at a weapon_fired frame; dryleave has no event of
    its own and spans the step."""
    ev = link["ev"]
    E = s.events(t)
    picks = [e for e in E if e.get("type") == "pickup" and e.get("source") == AGENT and e.get("tick") is not None]
    fired = [e for e in E if e.get("type") == "weapon_fired" and e.get("source") == AGENT and e.get("tick") is not None]
    w0, w1 = _wpn(s, t - 1), _wpn(s, t)
    a0, a1 = (s.extra(t - 1, "ammo") or [0, 0, 0, 0]), (s.extra(t, "ammo") or [0, 0, 0, 0])
    t0, t1 = _step_start(tl, t), tl.ticks[t]
    if t0 is None or t1 is None or not s.alive(t - 1):
        return None
    res = None
    nextw = bool((s.action(t) or {}).get("next_weapon"))
    if ev == "dryleave":
        wn = link.get("weapon", "super_shotgun")
        shellw = any(_wnum(e.get("detail")) in (W_SG, W_SSG) for e in fired)
        if w0 == wn and picks:
            nshots = sum(_wnum(e.get("detail")) in (W_SG, W_SSG) for e in fired)
            if (a0[0] == 0 or shellw) and a0[0] <= 2 * nshots:
                # shells can be 0 inside the step; the weapon leaves only by a next_weapon press, a weapon pickup's own
                # switch (an items bit gained), or the game's forced switch from an empty weapon, which comes 29 to 44
                # frames after the last shell shot (attack_finished + 0.5 or 0.7 s, client.qc 1192, weapons.qc 1069-1083)
                L = _last_shell_shot(tl, t, t1)
                forced = L is not None and L + FORCED_MIN <= t1 and L + FORCED_MAX >= t0
                if nextw or any(_bits(e.get("detail")) for e in picks) or forced:
                    res = ("maybe", t0, t1)
        elif w0 == wn and w1 != wn and a1[0] == 0 and not any(_wnum(e.get("detail")) == (W_SG if wn == "super_shotgun" else W_SSG) for e in fired):
            res = ("pass", t0, t1)
    elif ev == "switchup":
        if picks and a0[0] == 0 and a1[0] > 0:
            ks = sorted(int(e["tick"]) for e in picks)
            if w0 == "axe":
                res = ("pass", ks[0], ks[-1])
            elif w0 in ("shotgun", "super_shotgun"):
                # the game's forced switch from the empty shotgun comes 29 to 44 frames after the last shell shot (above); it
                # lands on the axe only if no other weapon has ammo (W_BestWeapon weapons.qc 990-1005)
                L = _last_shell_shot(tl, t, t1)
                it = int(s.extra(t - 1, "items") or 0)
                other = ((it & 12) and a0[1] > 0) or ((it & 48) and a0[2] > 0) or ((it & 64) and a0[3] > 0)
                if nextw or other or L is None:
                    res = ("maybe", ks[0], ks[-1])
                elif ks[0] > L + FORCED_MAX:
                    res = ("pass", ks[0], ks[-1])        # the axe was certainly held at every pickup of the step
                elif ks[-1] >= L + FORCED_MIN:
                    res = ("maybe", ks[0], ks[-1])
    elif ev == "dry":                                      # PLAN BUG ROUND link (3)
        f = [e for e in fired if _wnum(e.get("detail")) in (W_SG, W_SSG)]
        if f:
            k = int(f[0]["tick"])
            if len(f) > 1:
                return ("maybe", k, int(f[-1]["tick"]))
            if _wnum(f[0].get("detail")) != WNAME[link["weapon"]]:
                return None
            pb = [e for e in picks if int(e["tick"]) <= k]
            pa = [e for e in picks if int(e["tick"]) > k]
            cost = 2 if _wnum(f[0].get("detail")) == W_SSG and a0[0] != 1 else 1
            if not pb:
                after = a0[0] - cost
            elif not pa:
                after = a1[0]
            else:
                return ("maybe", k, k)
            return ("pass", k, k) if after == 0 else None   # the agent is alive at this frame: the event needs it
    elif ev == "gunup":                                    # PLAN BUG ROUND link (3)
        g = [int(e["tick"]) for e in picks if _bits(e.get("detail")) & int(link["bit"])]
        if g and a0[0] == 0 and w0 in ("axe", "shotgun", "super_shotgun"):
            k = min(g)
            first = not any(int(e["tick"]) < k for e in picks)
            if w0 == "axe":
                res = ("pass" if first else "maybe", k, k)
            else:
                L = _last_shell_shot(tl, t, t1)
                if not first or nextw or L is None or L + FORCED_MIN <= k <= L + FORCED_MAX:
                    res = ("maybe", k, k)
                elif k > L + FORCED_MAX:
                    res = ("pass", k, k)
        elif g and any(int(e["tick"]) < min(g) for e in fired if _wnum(e.get("detail")) in (W_SG, W_SSG)) and a0[0] <= 2:
            res = ("maybe", min(g), min(g))                # dry inside the step; the forced switch needs 29 frames, kept as maybe
        return res                                         # the pickup event needs the agent alive at its frame
    elif ev == "single":
        f2 = sorted(int(e["tick"]) for e in fired if _wnum(e.get("detail")) == W_SSG)
        if f2:
            f = f2[0]
            before = [e for e in picks if int(e["tick"]) <= f] + [e for e in fired if int(e["tick"]) < f]
            if not before:
                if a0[0] == 1:
                    res = ("pass", f, f)
            else:
                res = ("maybe", f, f)
    elif ev == "rock2":
        rf = any(_wnum(e.get("detail")) in (16, 32) for e in fired)
        z = sorted(int(e["tick"]) for e in picks if _bits(e.get("detail")) == 0)
        d = a1[2] - a0[2]
        if z and not rf:
            if len(picks) == 1:
                if d == 2:
                    res = ("pass", z[0], z[0])
            elif d >= 2:
                res = ("maybe", z[0], z[-1])
        elif z and rf:
            res = ("maybe", z[0], z[-1])
    else:
        raise ValueError(ev)
    if res and res[0] == "pass" and not s.alive(t):
        res = ("maybe", res[1], res[2])
    return res


FORCED_MIN, FORCED_MAX = 29, 44     # frames from a shell shot to the game's forced switch off an empty weapon (0.5 to 0.7 s, with margin)


def _last_shell_shot(tl, t, t1):
    """Tick of the agent's last shotgun or super shotgun weapon_fired event at or before t1 in the life of step t."""
    life = max(l for l, st in tl.life_start_step.items() if st <= t - 1) if t >= 1 else 0
    ks = [k for (k, st, lf, e) in tl.ev if lf == life and k <= t1 and e.get("type") == "weapon_fired"
          and e.get("source") == AGENT and _wnum(e.get("detail")) in (W_SG, W_SSG)]
    return max(ks) if ks else None


# ---------------------------------------------------------------- the chain
def _step_start(tl, t):
    a = tl.ticks[t - 1]
    return (a + 1) if a is not None else None


def evaluate(s: Stream, cfg: dict, tl: Timeline | None = None) -> list[dict]:
    """Per life, the candidate firings of the cause, in order: {"life", "status": "pass"|"maybe", "steps": [allowed firing
    steps], "tick", "event_step"}. The list of a life ends at its first pass candidate.

    Every link carries an interval of frame ticks: lo, the earliest tick at which the patch can have completed it, and hi,
    the tick by which the patch has certainly completed it (None: never certain). An event link is exact, so a chain of
    event links has lo == hi. A step link (and every link after one) can be uncertain inside a control step; a final event
    inside the uncertain interval is a maybe, after it a pass. A link may carry within_s: its event lies at most
    round(within_s*60) frames after the completion of the link before it (a reaction after a game event)."""
    tl = tl or Timeline(s)
    links = cfg["links"]
    for L in links[:-1]:
        if L.get("within_s") is not None and L["ev"] in STEP_LINKS:
            raise ValueError("within_s on a step link is not supported")
    out = []
    for life in range(tl.nlives):
        evs = tl.life_events(life)
        first = tl.life_start_step.get(life, 0)
        nxt = tl.life_start_step.get(life + 1, len(s))
        lo, hi = -10 ** 9, -10 ** 9        # completion interval of the link before (the life start: certain)
        dead = False
        for li, link in enumerate(links):
            last = li == len(links) - 1
            W = None if link.get("within_s") is None else _fr(link["within_s"])
            cands = []                     # (lo_tick, hi_tick, status, steps, tick, event_step)
            if link["ev"] in STEP_LINKS:
                for t in range(max(first + 1, 1), nxt):
                    r = _step_status(link, s, t, tl)
                    if r is None:
                        continue
                    st, a, b = r
                    if b <= lo:
                        continue            # strictly after the link before (the patch advances one link per frame)
                    sure = st == "pass" and hi is not None and a > hi
                    steps = sorted({x for x in (tl.step_of_tick(a + 1), tl.step_of_tick(b + 1)) if x is not None})
                    steps = list(range(steps[0], steps[-1] + 1)) if steps else []
                    if last and not steps:
                        if sure:
                            break
                        continue
                    cands.append((a, b, "pass" if sure else "maybe", steps, None, t))
                    if sure:
                        break
            else:
                for i in range(len(evs)):
                    k = evs[i][0]
                    if k <= lo:
                        continue            # strictly after the link before (one link per frame)
                    if not _qualify_event(link, evs, i):
                        continue
                    if W is not None:
                        if k - (min(hi, k - 1) if hi is not None else k - 1) > W:
                            continue        # impossible whatever the completion of the link before
                        sure_w = k - lo <= W
                    else:
                        sure_w = True
                    sure = hi is not None and k > hi and sure_w
                    if last:
                        if not tl.alive_end(life, k):
                            if sure:
                                break       # the patch's first event: no write, and the agent stays dead
                            continue
                        ft = tl.step_of_tick(k + 1)
                        if ft is None:
                            if sure:
                                break
                            continue
                        cands.append((k, k, "pass" if sure else "maybe", [ft], k, evs[i][1]))
                    else:
                        cands.append((k, k, "pass" if sure else "maybe", None, k, evs[i][1]))
                    if sure:
                        break
            if not cands:
                dead = True
                break
            if last:
                for (a, b, st, steps, k, es) in cands:
                    out.append({"life": life, "status": st, "steps": steps, "tick": k, "event_step": es})
                break
            lo = cands[0][0]
            hi = next((c[1] for c in cands if c[2] == "pass"), None)
        _ = dead
    return out


def judge(s: Stream, cfg: dict, firings: list[int], tl: Timeline | None = None) -> dict:
    """Compare the oracle's firing steps of one cause with its candidates, per life. Returns counts and the bad items:
    silent (a pass candidate with no firing), unexplained (a firing no candidate allows), late (a firing explained only by a
    candidate after a pass candidate), double (two firings in one life), maybe_fired, maybe_silent, pass_fired."""
    tl = tl or Timeline(s)
    C = evaluate(s, cfg, tl)
    starts = sorted(tl.life_start_step.items())
    def life_of(t):
        lf = 0
        for (l, st) in starts:
            if t >= st:
                lf = l
        return lf
    by = {}
    for f in firings:
        by.setdefault(life_of(f), []).append(f)
    res = {"silent": [], "unexplained": [], "late": [], "double": [], "pass_fired": 0, "maybe_fired": 0, "maybe_silent": 0}
    for life in range(tl.nlives):
        cs = [c for c in C if c["life"] == life]
        fs = by.get(life, [])
        if len(fs) > 1:
            res["double"].append((life, fs))
        if not fs:
            ps = [c for c in cs if c["status"] == "pass"]
            if ps:
                res["silent"].append((life, ps[0]["steps"], ps[0]["tick"]))
            res["maybe_silent"] += sum(c["status"] == "maybe" for c in cs)
            continue
        f = fs[0]
        hit = None
        for j, c in enumerate(cs):
            if f in c["steps"]:
                hit = j
                break
        if hit is None:
            res["unexplained"].append((life, f))
            continue
        if any(c["status"] == "pass" for c in cs[:hit]):
            res["late"].append((life, f))
            continue
        if cs[hit]["status"] == "pass":
            res["pass_fired"] += 1
        else:
            res["maybe_fired"] += 1
    return res


def gate_lq8(s: Stream, P, cfg: dict) -> list[int]:
    """The framework gate: the first allowed firing step of every pass candidate."""
    return [c["steps"][0] for c in evaluate(s, cfg) if c["status"] == "pass"]


def oracle_counter8(s: Stream, P, cfg: dict) -> list[Firing]:
    key = cfg["counter"]; k = int(cfg["field"]); low = int(cfg.get("low_bits", 0))
    base = s.extra(0, key)
    out = []
    for t in range(1, len(s)):
        c1 = s.extra(t, key)
        restart = bool(s.events(t, ("respawn", "round_end", "level_change")))
        c0 = base if restart else s.extra(t - 1, key)
        if c0 is None or c1 is None or c1 < c0:
            continue
        d = int(round(c1 - c0))
        if (d >> (low + k)) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="counter_bit",
                              detail={"counter": key, "rise": d, "bit": low + k}))
    return out


register_gate("LQ8PB", gate_lq8)   # PLAN BUG ROUND change (1); LQ8_COUNTER stays registered by the frozen module
