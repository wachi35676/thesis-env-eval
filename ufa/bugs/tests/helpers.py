"""Test helpers: synthetic streams and the toy armed set."""
from __future__ import annotations

import copy
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ufa.contract import empty_obs, make_event

TOY = Path(__file__).resolve().parent / "toygame"
DT = 4.0 / 30.0


def ev(type: str, source: Any = None, target: Any = None, amount: Any = None, detail: Any = None) -> dict:
    return make_event(type, 0, source=source, target=target, amount=amount, detail=detail)


class SB:
    """Synthetic stream builder. ``step(...)`` appends one control step that starts from
    a copy of the previous observation; keyword arguments update ``self`` fields,
    ``actors`` replaces the actor list, ``extra`` updates extra, ``events`` sets events,
    ``action`` the delivered action dict."""

    def __init__(self, **me: Any) -> None:
        o = empty_obs()
        o["self"].update(pos=[0.0, 0.0, 0.0], hp=100.0, hp_max=100.0, armor=0.0, weapon="rifle", ammo_mag=5,
                         ammo_reserve=15, alive=True)
        o["self"].update(me)
        o["actors"] = [{"id": 1, "kind": "bot", "team": 2, "pos": [10.0, 0.0, 0.0], "hp": 30.0, "alive": True,
                        "hostile": True, "los": True}]
        o["extra"] = {"score": {"self": 0, "kills": 0, "teams": None}, "reload_active": False,
                      "phase": {"name": "live", "index": 1}, "items": []}
        self.recs = [{"i": 0, "obs": o, "action": None}]

    def step(self, *, events: list | None = None, action: dict | None = None, actors: list | None = None,
             extra: dict | None = None, n: int = 1, **me: Any) -> "SB":
        for _ in range(n):
            prev = self.recs[-1]["obs"]
            o = copy.deepcopy(prev)
            o["tick"] = prev["tick"] + 4
            o["game_time_s"] = round(prev["game_time_s"] + DT, 6)
            o["events"] = [dict(e) for e in (events or [])]
            o["self"].update(me)
            if actors is not None:
                o["actors"] = copy.deepcopy(actors)
            if extra:
                o["extra"].update(copy.deepcopy(extra))
            self.recs.append({"i": len(self.recs), "obs": o, "action": dict(action or {})})
            events = None              # only the first of n steps carries the events
        return self

    def stream(self):
        from ufa.bugs.stream import Stream
        return Stream(self.recs)


def bot(hp: float = 30.0, alive: bool = True, pos=(10.0, 0.0, 0.0), los: bool = True, id: Any = 1) -> dict:
    return {"id": id, "kind": "bot", "team": 2, "pos": list(pos), "hp": hp, "alive": alive, "hostile": True,
            "los": los}


GUARD_BLOCK = 'import os\nUFA_BUGS = set(x for x in os.environ.get("UFA_BUGS", "").split(",") if x)'


def toy_params() -> dict:
    return {
        "game": "toy",
        "weapons": {"_source": "rules.py WEAPONS",
                    "rifle": {"damage": {"value": 10, "source": "rules.py WEAPONS"}, "refire_s": 0.2,
                              "mag_size": 5, "reload_s": 0.4}},
        "score": {"per_kill": 1, "counter": "self"},
        "items": {"health": {"respawn_s": 3.0}, "armor": {"respawn_s": 4.0}},
        "spawn": {"hp": 100, "armor": 0, "weapon": "rifle", "ammo_mag": 5, "ammo_reserve": 15},
        "phases": {"max_index_step": 1, "completes": {"wave_cleared": 0.2}},
        "tolerances": {"damage_tol": 0.0, "event_lag_steps": 0},
    }


CATALOGUE_CSV = """status,game,bug_id,truelove_type,bug_family,description,rationale,evidence_note,capability_gate,source_paper,source_link,secondary_sources,secondary_source_links
INJECTED,arcade - arena (Xonotic),7,Value,damage,d,r,e,aim,"Truelove et al. 2021",https://arxiv.org/abs/2103.03997,,
INJECTED,arcade - arena (Xonotic),9,Value,score,d,r,e,aim,"Truelove et al. 2021",https://arxiv.org/abs/2103.03997,,
INJECTED,arcade - arena (Xonotic),41,Object Persistence,item,d,r,e,plan,"Truelove et al. 2021",https://arxiv.org/abs/2103.03997,,
INJECTED,arcade - arena (Xonotic),48,Action,ammo,d,r,e,plan,"Truelove et al. 2021",https://arxiv.org/abs/2103.03997,,
INJECTED,(all),200,Value,hazard,d,r,e,none,"Truelove et al. 2021",https://arxiv.org/abs/2103.03997,,
"""


def cat(game: str, bug_id: int, tt: str) -> dict:
    return {"game": game, "bug_id": bug_id, "truelove_type": tt, "source": "Truelove et al. 2021",
            "link": "https://arxiv.org/abs/2103.03997"}


def toy_spec(root: Path) -> dict:
    """The toy armed set: 5 causes, one per class plus a second R, over copies in root."""
    X = "arcade - arena (Xonotic)"
    return {
        "game": "toy",
        "adapter": "ufa.bugs.tests.toygame.adapter:ToyAdapter",
        "params": toy_params(),
        "launch": {"config": {}, "bugs_key": "ufa_bugs", "humanlike": False, "steps": 300,
                   "builds": {"hook_only": {"game_root": str(root / "hook")},
                              "patched": {"game_root": str(root / "patched")},
                              "sabotage": {"game_root": str(root / "sab")}}},
        "copies": {"hook_only": str(root / "hook"), "patched": str(root / "patched"), "sabotage": str(root / "sab")},
        "support": [{"id": "GUARD", "file": "rules.py", "anchor": "import random\n", "block": GUARD_BLOCK}],
        "causes": [
            {"id": "TOY-DMG-01", "archetype": "DMG", "class": "R", "catalogue": cat(X, 7, "Value"),
             "gate": {"type": "DMG"}, "oracle": {"type": "DMG"},
             "patch": {"file": "rules.py", "anchor": '        dmg = WEAPONS[weapon]["damage"]\n',
                       "block": '        if "TOY-DMG-01" in UFA_BUGS:\n            dmg = dmg * 2'},
             "sabotage": {"route": "patch", "id": "SAB-TOY-DMG-01",
                          "patch": {"file": "rules.py", "anchor": '        dealt = min(dmg, bot["hp"])\n',
                                    "where": "before",
                                    "block": '        if "SAB-TOY-DMG-01" in UFA_BUGS:\n            dmg = dmg + 3'}}},
            {"id": "TOY-KIL-01", "archetype": "KIL", "class": "R", "catalogue": cat(X, 9, "Value"),
             "gate": {"type": "KIL"}, "oracle": {"type": "KIL"},
             "patch": {"file": "rules.py", "anchor": "        self.score += 1\n",
                       "block": '        if "TOY-KIL-01" in UFA_BUGS and self.kills % 3 == 0:\n'
                                '            self.score -= 1'},
             "sabotage": {"route": "callable", "fn": "ufa.bugs.tests.toygame.sabotage:addscore_every_step"}},
            {"id": "TOY-PKR-01", "archetype": "PKR", "class": "P", "catalogue": cat(X, 41, "Object Persistence"),
             "gate": {"type": "PKR", "reach": 1.5, "kinds": ["health"]},
             "oracle": {"type": "PKR", "reach": 1.5},
             "patch": {"file": "rules.py", "anchor": '                it["respawn_at"] = self.time + it["respawn_s"]\n',
                       "block": '                if "TOY-PKR-01" in UFA_BUGS and it["kind"] == "health":\n'
                                '                    it["respawn_at"] = 1e9'},
             "sabotage": {"route": "config", "config": {"console": ["item_respawn h1 999"]},
                          "policy": "ufa.bugs.tests.toygame.adapter:ItemsCoach"}},
            {"id": "TOY-AMM-RP", "archetype": "AMM", "class": "RP", "catalogue": cat(X, 48, "Action"),
             "gate": {"type": "chain", "links": [{"type": "OBJ", "kinds": ["wave_cleared"]}, {"type": "AMM"}]},
             "oracle": {"type": "AMM", "checks": ["reload_stuck"]},
             "patch": {"file": "rules.py", "anchor": '            a["reload_left"] = WEAPONS[a["weapon"]]["reload_s"]\n',
                       "block": '            if "TOY-AMM-RP" in UFA_BUGS and self.wave >= 2 and a["mag"] == 0:\n'
                                '                a["reload_left"] = 1e9'},
             "sabotage": {"route": "patch", "id": "SAB-TOY-AMM",
                          "patch": {"file": "rules.py",
                                    "anchor": '            a["reload_left"] = WEAPONS[a["weapon"]]["reload_s"]\n',
                                    "block": '            if "SAB-TOY-AMM" in UFA_BUGS:\n'
                                             '                a["reload_left"] = 50.0'}}},
            {"id": "TOY-HAZ-01", "archetype": "HAZ", "class": "A", "catalogue": cat("(all)", 200, "Value"),
             "gate": {"type": "none"}, "oracle": {"type": "HAZ"},
             "patch": {"file": "rules.py", "anchor": "        self.time += DT\n",
                       "block": '        if "TOY-HAZ-01" in UFA_BUGS and self.tick % 60 == 59 and self.agent["alive"]:\n'
                                '            self.agent["hp"] -= 1'},
             "sabotage": {"route": "patch", "id": "SAB-TOY-HAZ",
                          "patch": {"file": "rules.py", "anchor": "        self.tick += 1\n",
                                    "block": '        if "SAB-TOY-HAZ" in UFA_BUGS and self.tick % 45 == 0 '
                                             'and self.agent["alive"]:\n'
                                             '            self.agent["hp"] -= 2'}}},
        ],
    }


def make_toy_tree() -> tuple[Path, Path]:
    """A temp dir with hook/, patched/, sab/ copies of the toy rules and a catalogue CSV."""
    root = Path(tempfile.mkdtemp(prefix="ufa_bugs_test_"))
    for d in ("hook", "patched", "sab"):
        (root / d).mkdir()
        shutil.copy2(TOY / "rules.py", root / d / "rules.py")
    (root / "catalogue.csv").write_text(CATALOGUE_CSV, encoding="utf-8")
    return root, root / "catalogue.csv"
