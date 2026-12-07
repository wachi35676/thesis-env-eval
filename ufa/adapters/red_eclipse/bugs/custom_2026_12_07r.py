"""Red Eclipse gates for the REPAIR ROUND (freeze 7, 2026-12-07 night, rulings 3, 4 and 8 of RULINGS-2026-12-07-NIGHT.md).

Why a new module. Freeze 6 kept 30 bugs, and in live play most of them sometimes acted where their gate did not pass (ruling 8:
a bug must never act before its trigger is met). The causes were measured on the freeze 6 live episodes
(bugs-work/repair/ROOT-CAUSES-R17.md): a deliberate margin (patch 128 u against gate 96 u, 2500 ms against 2 s, 1500 ms against 1 s),
a sampling mismatch (the patch reads a distance or a speed at the server event, the gate reads it at the control step boundary), and a
same step order (a reload and a kill in one control step: the gate's strict chain refuses, the server tracker accepts).

The repair makes every gate and every patch test the SAME quantities at the SAME resolution:
* time is counted in control steps on both sides. The patch reads the hook's own step counter (ufa_step_index, the counter the
  stream's step number follows), the gate reads the stream step. Windows are numbers of steps, never milliseconds.
* order is strict on both sides: an earlier link must have happened at an EARLIER control step than the next one.
* scope is the EPOCH since the agent's last spawn on both sides: the server clears its trackers in spawnstate (the agent's spawn),
  the gate starts a new epoch at each respawn step of the stream (the step where the agent is alive again, inside which the spawn
  happened). Neither side asks whether the agent is alive at the event (a projectile can kill after its owner died; the server credits
  it, so the gate counts it too), so the epoch runs from one spawn to the next. A chain therefore never spans a death and a respawn,
  which keeps the reload connected to the weapon that kills (label reading Q4).
* only quantities the stream carries exactly are used: the kill and hit events (weapon, head flag, target, attacker), the agent's
  hostile damage events, the tight emptied reload (as RE_TRELOAD), and the weapon switch. No distance, no speed, no milliseconds.
* chains are written for the framework's own ``chain`` gate as two links, ``RQ_PRE`` (the prefix links, completed in the epoch of
  the step) and the last link, with ``strict`` false and ``within_s`` 0, so the chain passes exactly at the steps where the last link
  passes and the prefix of THAT epoch completed at an earlier step. The framework then still measures the P prefix and the R link
  standalone (Addendum M). The prefix test is the server's first completion tracker: in each epoch the prefix links complete in order,
  each at the FIRST step of its event strictly after the step the previous link completed at.

Gates (all return the sorted steps where they pass):
* ``RQ_KILL`` an agent kill (event ``kill``, source self, not self, not friendly) with ``weapons`` and optional conditions:
  ``head`` (flags & 1, HIT_HEAD weapons.h 98),
  ``react`` N (a hostile ``damage_taken`` event at a step u < t of the epoch with t - u <= N),
  ``revenge`` N (the same, by the very client killed at t),
  ``prev`` N (an earlier smg kill step u < t of the epoch, t - u <= N, the second kill in a window),
  ``third`` N (two earlier distinct smg kill steps u2 < u1 < t of the epoch with t - u2 <= N),
  ``burst`` [K, N] (at least K distinct smg hit steps of the epoch in (t - N, t]).
* ``RQ_HIT`` an agent hit (event ``damage_dealt``, source self, a target, not self, not friendly) with ``weapons`` and optional
  ``react`` N, ``reactby`` N (the target damaged the agent at u < t, t - u <= N), ``steps`` [K, N] (at least K distinct hit steps
  of that weapon in (t - N, t] of the epoch).
* ``RQ_HITN`` ``weapons`` [w], ``n``: the n-th distinct step of the epoch with an agent hit of w (one step per epoch at most).
* ``RQ_PRE`` ``links``: passes at every step v of an epoch after the step where the epoch's prefix completed (see above). Prefix
  links may be RQ_HITN (first link only), RQ_TREL, RQ_SW, RQ_KILL, RQ_HIT.
* ``RQ_TREL`` a tight emptied reload of one of ``weapons`` (the RE_TRELOAD reading).
* ``RQ_SW`` ``weapon`` w: the agent's weapon in hand becomes w (see gate_sw). From r18 (2026-12-07) the patch reads the same
  quantity at the hook's step boundary, so a switch command, an item use that selects the weapon and a drop all count on both sides.

Oracle (r18, 2026-12-07):
* ``RQ_PTSD`` the RE_PTSX points field (custom_2026_12_07m.py, unchanged) with the frozen KIL oracle's confound clause (oracles.py,
  oracle_kil): a step where the agent dies, is killed or completes an objective is skipped, because at such a step the stream cannot
  show the agent's own state, so an emptied reload followed by death inside one step acts where the gate cannot see the reload.
"""
from __future__ import annotations

from ufa.bugs import AGENT, register_gate, register_oracle
from ufa.adapters.red_eclipse.bugs.custom_2026_12_07m import tight_reloads_any, oracle_ptsx

_NOSRC = (None, AGENT, "self", "null")


def epochs(s):
    """epoch number of every step: 0 until the first respawn step, +1 at each respawn step (alive again after dead)."""
    starts = set(s.respawn_steps())
    out, e = [], 0
    for t in range(len(s)):
        if t in starts:
            e += 1
        out.append(e)
    return out


def _cache(s):
    c = getattr(s, "_rq_cache", None)
    if c is not None:
        return c
    kills, hits, dmg = [], [], []
    for t in range(1, len(s)):
        for e in s.events(t, "kill", source=AGENT):
            d = e.get("detail") or {}
            if d.get("self") or d.get("friendly"):
                continue
            fl = d.get("flags")
            kills.append((t, str(d.get("weapon")), bool(isinstance(fl, int) and fl & 1), e.get("target")))
        for e in s.events(t, "damage_dealt", source=AGENT):
            d = e.get("detail") or {}
            if d.get("self") or d.get("friendly") or e.get("target") in _NOSRC:
                continue
            hits.append((t, str(d.get("weapon")), e.get("target")))
        for e in s.events(t, "damage_taken", target=AGENT):
            if e.get("source") in _NOSRC:
                continue
            d = e.get("detail") or {}
            if d.get("self") or d.get("friendly"):
                continue
            dmg.append((t, e.get("source")))
    c = {"ep": epochs(s), "kills": kills, "hits": hits, "dmg": dmg}
    try:
        s._rq_cache = c
    except Exception:                                    # noqa: BLE001
        pass
    return c


def _hit_steps(c, w, ep, lo, hi):
    """distinct steps u with an agent hit of weapon w, lo < u <= hi, in epoch ep."""
    return {t for (t, ww, _tg) in c["hits"] if ww == w and lo < t <= hi and c["ep"][t] == ep}


def _react(c, t, n, who=None):
    ep = c["ep"][t]
    for (u, src) in c["dmg"]:
        if u < t and t - u <= n and c["ep"][u] == ep and (who is None or src == who):
            return True
    return False


def _kill_steps(c, ep, before, w="smg"):
    return sorted({u for (u, ww, _h, _tg) in c["kills"] if ww == w and u < before and c["ep"][u] == ep})


def gate_kill(s, P, cfg):
    c = _cache(s)
    ws = {str(x) for x in cfg.get("weapons", ["smg"])}
    out = set()
    for (t, w, head, tg) in c["kills"]:
        if w not in ws:
            continue
        if cfg.get("head") and not head:
            continue
        ep = c["ep"][t]
        if cfg.get("react") is not None and not _react(c, t, int(cfg["react"])):
            continue
        if cfg.get("revenge") is not None and not _react(c, t, int(cfg["revenge"]), tg):
            continue
        if cfg.get("prev") is not None:
            ks = _kill_steps(c, ep, t)
            if not ks or t - ks[-1] > int(cfg["prev"]):
                continue
        if cfg.get("third") is not None:
            ks = _kill_steps(c, ep, t)
            if len(ks) < 2 or t - ks[-2] > int(cfg["third"]):
                continue
        if cfg.get("burst") is not None:
            k, n = int(cfg["burst"][0]), int(cfg["burst"][1])
            if len(_hit_steps(c, "smg", ep, t - n, t)) < k:
                continue
        out.add(t)
    return sorted(out)


def gate_hit(s, P, cfg):
    c = _cache(s)
    ws = {str(x) for x in cfg.get("weapons", ["smg"])}
    out = set()
    for (t, w, tg) in c["hits"]:
        if w not in ws or t in out:
            continue
        ep = c["ep"][t]
        if cfg.get("react") is not None and not _react(c, t, int(cfg["react"])):
            continue
        if cfg.get("reactby") is not None and not _react(c, t, int(cfg["reactby"]), tg):
            continue
        if cfg.get("steps") is not None:
            k, n = int(cfg["steps"][0]), int(cfg["steps"][1])
            if len(_hit_steps(c, w, ep, t - n, t)) < k:
                continue
        out.add(t)
    return sorted(out)


def gate_hitn(s, P, cfg):
    c = _cache(s)
    w = str(cfg["weapons"][0])
    n = int(cfg["n"])
    seen, out = {}, []
    for t in sorted({t for (t, ww, _tg) in c["hits"] if ww == w}):
        ep = c["ep"][t]
        seen[ep] = seen.get(ep, 0) + 1
        if seen[ep] == n:
            out.append(t)
    return out


def gate_trel(s, P, cfg):
    ws = {str(x) for x in cfg["weapons"]}
    return sorted(set(tight_reloads_any(s, ws)))


def gate_sw(s, P, cfg):
    """the agent's weapon in hand becomes w (a switch command, an item use that selects it, or a drop): alive at t with w in hand,
    and either alive at t-1 with another weapon, or t is a respawn step and w is not the spawn weapon (every spawn hands the smg: 57 of 57 respawns and 36 of 36 episode starts on the
    freeze 6 live streams), so the switch happened after the spawn inside that step."""
    w = str(cfg["weapon"])
    rs = set(s.respawn_steps())
    out = []
    for t in range(1, len(s)):
        if not s.alive(t) or str(s.me(t).get("weapon")) != w:
            continue
        if s.alive(t - 1) and str(s.me(t - 1).get("weapon")) != w:
            out.append(t)
        elif t in rs and w != "smg":
            out.append(t)
    return out


_LINK = {"RQ_HITN": gate_hitn, "RQ_TREL": gate_trel, "RQ_SW": gate_sw, "RQ_KILL": gate_kill, "RQ_HIT": gate_hit}


def gate_pre(s, P, cfg):
    """every step v of an epoch strictly after the step where that epoch's prefix completed (first completion, strict order)."""
    links = cfg["links"]
    ep = _cache(s)["ep"]
    lists = [sorted(_LINK[l["type"]](s, P, l)) for l in links]
    done = {}
    for e in sorted(set(ep)):
        cur = None
        for i, steps in enumerate(lists):
            nxt = [u for u in steps if ep[u] == e and (cur is None or u > cur)]
            if not nxt:
                cur = None
                break
            cur = nxt[0]
        done[e] = cur
    return [v for v in range(len(s)) if done.get(ep[v]) is not None and v > done[ep[v]]]


def death_confound(s, t):
    """the frozen KIL oracle's confound clause at lag 0 (oracles.py oracle_kil)."""
    return bool(s.events(t, "death", target=AGENT) or s.events(t, "objective", source=AGENT)
                or any(e.get("target") == AGENT for e in s.events(t, "kill")))


def oracle_ptsd(s, P, cfg):
    return [f for f in oracle_ptsx(s, P, cfg) if not death_confound(s, f.step)]


register_oracle("RQ_PTSD", oracle_ptsd, replace=True)

for _n, _f in (("RQ_KILL", gate_kill), ("RQ_HIT", gate_hit), ("RQ_HITN", gate_hitn), ("RQ_TREL", gate_trel), ("RQ_SW", gate_sw),
               ("RQ_PRE", gate_pre)):
    register_gate(_n, _f, replace=True)
