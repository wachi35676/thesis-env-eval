"""Red Eclipse custom gates and oracle for freeze 5 (strict plan chain rework, 2026-12-07). Written from the game source and the
CORE DEV streams (dev iterations it0 and it1) before any fresh block of 2026-12-07 was run.

Game facts (hook only tree, src/game): a shot takes ammo from the magazine (server.cpp 4817 takeammo, the clip is clamped at 0 at
line 760), so the magazine only empties by firing; a reload is refused unless the magazine is below its capacity (game.h 867,
checked at server.cpp 4934); the server records the reload of an empty magazine with oldammo == 0 (server.cpp 4940 to 4947).

* ``RE_AMMT`` (tight AMM link): the agent empties its smg by its own fire (``ammo_mag`` from above 0 to 0 on a step with its own
  ``weapon_fired``, weapon unchanged), and later in the same life a reload starts (``extra.reload_active`` rising) while the smg is
  in hand at that step and the step before, the magazine is 0 at the step before and the reserve is above 0. It is the shared AMM
  gate narrowed to what the server patch sees (weapon W_SMG, oldammo == 0, ammoadd > 0). cfg ``weapons`` names the weapon.
* ``RE_AMM2``: two such tight empty reloads of the smg in one life. A second emptying needs a refilled magazine, and a reload of
  a magazine needs it below capacity, so the order (empty, reload, empty, reload) is the game's own. Passes at the second reload.
* ``RE_PTSW`` (oracle): a score ledger fault seen in the agent's own points counter (``extra.score.self``, the game's points,
  never read by any other oracle here). On a step t the points change d = points(t) - points(t-1). Clean play moves points by a
  few units per step (fragbonus 3 and the other bonuses in vars.h), so k = round(d / 65536) is 0 in clean play. The oracle fires
  with body self when k has the cause's ``bit`` set. It adds a detection of its own and reads authoritative state only.
"""
from __future__ import annotations
from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.gates import _fired, _passes_filters, _reload_starts
from ufa.bugs.stream import num

UNIT = 65536


def _empties(s, cfg) -> list[int]:
    out = []
    for t in range(1, len(s)):
        m0, m1 = s.me(t - 1).get("ammo_mag"), s.me(t).get("ammo_mag")
        if (isinstance(m0, int) and isinstance(m1, int) and m0 > 0 and m1 == 0
                and _fired(s, t) > 0 and s.me(t - 1).get("weapon") == s.me(t).get("weapon")):
            if _passes_filters(s, t, None, {k: v for k, v in cfg.items() if k == "weapons"}):
                out.append(t)
    return out


def tight_reloads(s, cfg: dict) -> list[int]:
    """Reload starts that follow an emptying by own fire in the same life, with the named weapon in hand at r-1 and r,
    magazine 0 at r-1 and reserve above 0 at r-1."""
    want = {str(w) for w in (cfg.get("weapons") or ["smg"])}
    empt = _empties(s, cfg)
    if not empt:
        return []
    out = []
    for r in _reload_starts(s):
        a, b = s.me(r - 1), s.me(r)
        if str(a.get("weapon")) not in want or str(b.get("weapon")) not in want:
            continue
        if a.get("ammo_mag") != 0:
            continue
        res = a.get("ammo_reserve")
        if res is None or res <= 0:
            continue
        if not any(e <= r and s.life_id(e) is not None and s.life_id(e) == s.life_id(r) for e in empt):
            continue
        out.append(r)
    return out


def gate_ammt(s, P, cfg: dict) -> list[int]:
    return tight_reloads(s, cfg)


def gate_amm2(s, P, cfg: dict) -> list[int]:
    n = int(cfg.get("n", 2))
    er = tight_reloads(s, cfg)
    out = []
    for i, r in enumerate(er):
        life = s.life_id(r)
        if len([x for x in er[:i] if s.life_id(x) == life]) >= n - 1:
            out.append(r)
    return out


def oracle_ptsw(s, P, cfg: dict) -> list[Firing]:
    bit = int(cfg["bit"])
    out = []
    for t in range(1, len(s)):
        sc0, sc1 = (s.extra(t - 1, "score") or {}), (s.extra(t, "score") or {})
        p0, p1 = num(sc0.get("self")), num(sc1.get("self"))
        if p0 is None or p1 is None:
            continue
        k = int(round((p1 - p0) / UNIT))
        if k > 0 and (k & bit):
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="points_credit",
                              detail={"before": p0, "after": p1, "unit": UNIT, "k": k, "bit": bit}))
    return out


register_gate("RE_AMMT", gate_ammt, replace=True)
register_gate("RE_AMM2", gate_amm2, replace=True)
register_oracle("RE_PTSW", oracle_ptsw, replace=True)
