"""Play scripts for xo_beta (more-bugs round, 2026-12-08). Contract actions only: no debug op, no teleport, no give, no
state write. Each script is the contract 1.4 random body (ufa.random_body_1_4.RandomBody14, seeded from the episode seed)
with a few fixed overrides, so it plays like the random body plus simple habits a person has.

looter_v1
  * while the body holds no gun (fists or nothing): the random action, but use is pressed on every step (pick up the
    nearest floor item or open the nearest chest in reach, match.ts tryInteract) and next_weapon is not pressed;
  * while it holds a gun: the aim macro (action aim, resolved by the shared aim helper 1.0, the same helper the coach uses)
    with the trigger pressed on alternate steps (a fresh press edge every other step, so semi automatic guns fire too),
    next_weapon not pressed, reload pressed only when the magazine shows 0; move and the other keys stay random.
"""
from __future__ import annotations

from typing import Any, Mapping

NOT_GUNS = (None, "fists", "melee")


class LooterV1:
    name = "looter_v1"

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0) -> None:
        from ufa.random_body_1_4 import RandomBody14
        self.body = RandomBody14(caps, seed)
        self.t = 0

    def reset(self, seed: int) -> None:
        self.body.reset(int(seed))
        self.t = 0

    def __call__(self, obs: Mapping[str, Any] | None):
        self.t += 1
        a = self.body(obs)
        me = (obs or {}).get("self") or {}
        w = me.get("weapon")
        if w in NOT_GUNS:
            return a.replace(use=1, next_weapon=0)
        mag = me.get("ammo_mag")
        return a.replace(aim=1, fire=1 if self.t % 2 == 0 else 0, next_weapon=0, use=0,
                         reload=1 if mag == 0 else 0)


class LooterV2:
    """looter_v2 (named 2026-12-08 07:46 before its first run). Contract actions only.
      * fists held and no gun in the slots: the random action with use pressed every step (pick up, open chests);
      * fists held while a gun or heal is in the slots (a heal stack ran out): next_weapon pressed to take it up;
      * nothing in hand (weapon None: a heal stack is selected, ufa_bridge.ts 295): press fire once (the heal start
        edge, match.ts 1231), then hold still with no fire, jump or use for 45 steps (heal use time 3 or 5 s,
        balance.ts 236-237, interrupted by fire or jump, match.ts 1211), then next_weapon;
      * a gun held: the aim macro with the trigger pressed on alternate steps, use every 5th step (more loot),
        reload when the magazine is empty or at half or less on every 20th step, next_weapon every 45th step when
        two or more slots are occupied; move and the other keys stay random."""
    name = "looter_v2"

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0) -> None:
        from ufa.random_body_1_4 import RandomBody14
        self.body = RandomBody14(caps, seed)
        self.t = 0
        self.heal_t = 0

    def reset(self, seed: int) -> None:
        self.body.reset(int(seed))
        self.t = 0
        self.heal_t = 0

    def __call__(self, obs: Mapping[str, Any] | None):
        self.t += 1
        a = self.body(obs)
        o = obs or {}
        me = o.get("self") or {}
        x = o.get("extra") or {}
        slots = [s for s in (x.get("slots") or []) if s]
        w = me.get("weapon")
        if w == "fists":
            self.heal_t = 0
            if slots:
                return a.replace(next_weapon=1 if self.t % 2 == 0 else 0, use=1, fire=0)
            return a.replace(use=1, next_weapon=0)
        if w is None:
            if not slots:
                return a.replace(use=1, next_weapon=0)
            self.heal_t += 1
            if self.heal_t == 1:
                return a.replace(move=0, fire=0, jump=0, use=0, reload=0, next_weapon=0, crouch=0)
            if self.heal_t == 2:
                return a.replace(move=0, fire=1, jump=0, use=0, reload=0, next_weapon=0, crouch=0)
            if self.heal_t < 48:
                return a.replace(move=0, fire=0, jump=0, use=0, reload=0, next_weapon=0, crouch=0)
            self.heal_t = 0
            return a.replace(fire=0, jump=0, use=0, reload=0, next_weapon=1)
        self.heal_t = 0
        mag = me.get("ammo_mag")
        size = x.get("mag_size") or 0
        rl = 1 if (mag == 0 or (mag is not None and size and 0 < mag <= size // 2 and self.t % 20 == 0)) else 0
        nw = 1 if (self.t % 45 == 0 and len(slots) >= 2) else 0
        return a.replace(aim=1, fire=1 if self.t % 2 == 0 else 0, next_weapon=nw, use=1 if self.t % 5 == 0 else 0,
                         reload=rl)


def _heal_usable(me: Mapping[str, Any], slots: list) -> bool:
    """A held heal stack can start now: medkit needs health below 100, shield cell needs shield below 100
    (match.ts 1236). The observation gives hp = health + shield and armor = shield (adapter.py _to_canonical)."""
    hp, sh = me.get("hp") or 0.0, me.get("armor") or 0.0
    return ("medkit" in slots and hp - sh < 99.5) or ("shieldpot" in slots and sh < 99.5)


class _LootThen:
    """Shared play habit for the delegate scripts (named 2026-12-08 08:02 before their first run). Contract actions only.
      * fists held and no item in the slots: the delegate's action with use pressed every step (pick up the nearest item or
        open the nearest chest in reach, match.ts tryInteract), so the body loots while it plays;
      * fists held while a gun is in the slots (a heal ran out): next_weapon on alternate steps;
      * a heal stack selected (weapon None with items held, ufa_bridge.ts 295): if it can start, stand still, press fire
        once and hold still for 45 steps (use time 3 or 5 s, balance.ts 236-237; fire or jump would cancel it,
        match.ts 1211); otherwise next_weapon;
      * a gun held: the delegate's action, with use pressed every 7th step (more loot), reload when the magazine is 0,
        next_weapon every 60th step when two or more slots are occupied; when a heal can start, next_weapon every 15th."""
    DELEGATE = "random"

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0) -> None:
        self.t = 0
        self.heal_t = 0

    def reset(self, seed: int) -> None:
        self.t = 0
        self.heal_t = 0

    def __call__(self, obs: Mapping[str, Any] | None, a):
        self.t += 1
        o = obs or {}
        me = o.get("self") or {}
        x = o.get("extra") or {}
        slots = [s for s in (x.get("slots") or []) if s]
        guns = [s for s in slots if s not in ("medkit", "shieldpot")]
        w = me.get("weapon")
        if w == "fists" or (w is None and not slots):
            self.heal_t = 0
            if guns:
                return a.replace(next_weapon=1 if self.t % 2 == 0 else 0, use=1)
            return a.replace(use=1, next_weapon=0)
        if w is None:
            if self.heal_t == 0 and not _heal_usable(me, slots):
                return a.replace(fire=0, jump=0, use=0, next_weapon=1 if self.t % 2 == 0 else 0)
            self.heal_t += 1
            still = dict(move=0, fire=0, jump=0, use=0, reload=0, next_weapon=0, crouch=0, aim=0)
            if self.heal_t == 2:
                still["fire"] = 1
            if self.heal_t >= 48:
                self.heal_t = 0
                still["next_weapon"] = 1
            return a.replace(**still)
        self.heal_t = 0
        mag = me.get("ammo_mag")
        nw = 1 if ((self.t % 60 == 0 and len(slots) >= 2)
                   or (self.t % 15 == 0 and _heal_usable(me, slots))) else 0
        return a.replace(use=1 if self.t % 7 == 0 else 0, reload=1 if mag == 0 else a.reload, next_weapon=nw)


class LootReflex(_LootThen):
    name = "loot_reflex"
    DELEGATE = "reflex_v3"


class LootCoach(_LootThen):
    name = "loot_coach"
    DELEGATE = "coach"


class LootRandom(_LootThen):
    name = "loot_random"
    DELEGATE = "random"


SCRIPTS = {"looter_v1": LooterV1, "looter_v2": LooterV2, "loot_reflex": LootReflex, "loot_coach": LootCoach,
           "loot_random": LootRandom}
