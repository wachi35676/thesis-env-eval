"""Per-game armed-set spec: what each cause is, where it is patched, how it is gated,
detected and sabotaged. Format in ufa/bugs/API.md section 3. JSON or TOML.

Standard library only.
"""
from __future__ import annotations

import csv
import importlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .gates import GATES, chain_parts
from .oracles import ORACLES
from .params import Params, load_data

#: The 12 generic archetypes of INJECTION-PLAN.md 1.2: name, usual class, the Stage 3
#: catalogue rows they come from, and what the shared gate and oracle read.
ARCHETYPES: dict[str, dict[str, Any]] = {
    "DMG": {"name": "damage value wrong at the shared damage function", "usual": "R",
            "catalogue": "arcade 7, tactical 16 (Value)",
            "needs": ["events.damage_dealt", "self.weapon", "params.weapons.<w>.damage"]},
    "KIL": {"name": "kill credit or score ledger wrong", "usual": "R",
            "catalogue": "arcade 9, tactical 14 (Value)",
            "needs": ["events.kill", "extra.score", "params.score.per_kill"]},
    "FIR": {"name": "refire timer jammed or a fire command dropped", "usual": "R",
            "catalogue": "arcade 10, 43, tactical 97, BR 72, 109",
            "needs": ["events.weapon_fired", "action.fire", "params.weapons.<w>.refire_s"]},
    "AMM": {"name": "magazine or reload logic wrong", "usual": "R (P after a pickup)",
            "catalogue": "arcade 48, tactical 54", "needs": ["self.ammo_mag", "self.ammo_reserve",
                                                              "extra.reload_active (optional)",
                                                              "params.weapons.<w>.mag_size, reload_s"]},
    "WSW": {"name": "weapon switch latch", "usual": "R or RP", "catalogue": "tactical 112 family",
            "needs": ["action.next_weapon", "self.weapon", "events.weapon_fired.detail.weapon"]},
    "PKR": {"name": "item never respawns or vanishes", "usual": "P", "catalogue": "arcade 41, tactical 115",
            "needs": ["extra.items", "events.pickup naming the item", "params.items.<kind>.respawn_s"]},
    "LAT": {"name": "state latch after a chain (armour, powerup timer)", "usual": "P",
            "catalogue": "arcade 77, 82", "needs": ["self.armor or an effect path", "events.damage_taken",
                                                     "params.armor / items.<kind>.duration_s"]},
    "STK": {"name": "streak or multi kill credit in one life", "usual": "RP", "catalogue": "arcade 124 to 128",
            "needs": ["events.kill", "extra.score", "params.streak.k, award"]},
    "OBJ": {"name": "objective, round, wave or level transition wrong", "usual": "P or RP",
            "catalogue": "tactical 13, 113, 114, BR 140", "needs": ["extra.phase", "events.objective",
                                                                   "params.phases"]},
    "SPW": {"name": "spawn or respawn state wrong", "usual": "A, or P after a death and return",
            "catalogue": "arcade 42, 49", "needs": ["self fields at respawn", "params.spawn"]},
    "COL": {"name": "movement or collision geometry", "usual": "A", "catalogue": "arcade 1, 2, 51, tactical 19",
            "needs": ["self.pos", "params.bounds / max_speed"]},
    "HAZ": {"name": "hazard, regeneration or ambient timer", "usual": "A", "catalogue": "catalogue ambient rows",
            "needs": ["self.hp", "events.damage_taken, pickup", "params.regen"]},
}

CLASSES = ("R", "P", "RP", "A")
ID_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")
DEFAULT_CATALOGUE = Path(__file__).resolve().parents[3] / "thesis-bug-study" / "catalog" / "bugs-with-sources.csv"


class SpecError(ValueError):
    pass


@dataclass
class Cause:
    id: str
    archetype: str
    cls: str
    gate: dict[str, Any]
    oracle: dict[str, Any]
    catalogue: dict[str, Any]
    patch: list[dict[str, Any]]
    sabotage: dict[str, Any] | None
    title: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def sabotage_id(self) -> str | None:
        return None if not self.sabotage else self.sabotage.get("id")

    def gate_links(self) -> tuple[dict | None, dict | None]:
        """(P prefix, R link) for an RP cause whose gate is a chain, else (None, None)."""
        return chain_parts(self.gate)


@dataclass
class ArmedSet:
    path: Path | None
    data: dict[str, Any]
    causes: list[Cause]
    params: Params

    @property
    def game(self) -> str:
        return str(self.data.get("game", ""))

    def cause(self, cid: str) -> Cause:
        for c in self.causes:
            if c.id == cid:
                return c
        raise KeyError(f"no cause {cid!r} in the armed set")

    def ids(self, cls: str | None = None) -> list[str]:
        return [c.id for c in self.causes if cls is None or c.cls == cls]

    def resolve(self, rel: str | None) -> Path | None:
        if rel is None:
            return None
        p = Path(rel)
        if not p.is_absolute() and self.path is not None:
            p = self.path.parent / p
        return p

    # ----------------------------------------------------------- launch helpers
    @property
    def launch(self) -> dict[str, Any]:
        return dict(self.data.get("launch") or {})

    @property
    def bugs_key(self) -> str:
        return str(self.launch.get("bugs_key", "ufa_bugs"))

    def config(self, build: str, armed: list[str] | tuple[str, ...] = (), *,
               extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """The launch config for one build ("hook_only", "patched", "sabotage") with the
        given ids armed through the single guard list. Arming anything on the hook-only
        build is refused (it has no guarded code), and sabotage ids only arm on the
        sabotage build."""
        L = self.launch
        builds = L.get("builds") or {}
        if build not in builds:
            raise SpecError(f"launch.builds has no {build!r} entry")
        armed = [str(a) for a in armed]
        if build == "hook_only" and armed:
            raise SpecError("nothing can be armed on the hook-only build")
        sab = {c.sabotage_id for c in self.causes if c.sabotage_id}
        if build != "sabotage" and any(a in sab for a in armed):
            raise SpecError("sabotage ids may only be armed on the sabotage build")
        known = set(self.ids()) | sab
        bad = [a for a in armed if a not in known]
        if bad:
            raise SpecError(f"unknown ids to arm: {bad}")
        cfg = dict(L.get("config") or {})
        cfg.update(builds[build] or {})
        cfg[self.bugs_key] = list(armed)
        cfg.update(extra or {})
        return cfg


def load_plugins(mods: list[str] | None) -> None:
    for m in mods or []:
        importlib.import_module(m)


def load_armed_set(path: str | Path, *, catalogue: str | Path | None = None,
                   check_catalogue: bool = True) -> ArmedSet:
    path = Path(path)
    data = load_data(path)
    return armed_set_from_dict(data, path=path, catalogue=catalogue, check_catalogue=check_catalogue)


def armed_set_from_dict(data: Mapping[str, Any], *, path: Path | None = None,
                        catalogue: str | Path | None = None, check_catalogue: bool = True,
                        params: Params | None = None) -> ArmedSet:
    data = dict(data)
    load_plugins(data.get("plugins"))
    if params is None:
        pp = data.get("params")
        if isinstance(pp, Mapping):
            params = Params(pp)
        elif pp:
            p = Path(pp)
            if not p.is_absolute() and path is not None:
                p = path.parent / p
            params = Params.load(p)
        else:
            params = Params({})
    causes = []
    for raw in data.get("causes") or []:
        pat = raw.get("patch") or []
        if isinstance(pat, Mapping):
            pat = [pat]
        causes.append(Cause(id=str(raw.get("id")), archetype=str(raw.get("archetype")),
                            cls=str(raw.get("class")), gate=dict(raw.get("gate") or {}),
                            oracle=dict(raw.get("oracle") or {}), catalogue=dict(raw.get("catalogue") or {}),
                            patch=[dict(x) for x in pat], sabotage=raw.get("sabotage"),
                            title=str(raw.get("title", "")), raw=dict(raw)))
    aset = ArmedSet(path=path, data=data, causes=causes, params=params)
    probs = validate_armed_set(aset, catalogue=catalogue, check_catalogue=check_catalogue)
    errors = [p for p in probs if not p.startswith("warning:")]
    if errors:
        raise SpecError("armed-set spec problems:\n  " + "\n  ".join(errors))
    return aset


def load_catalogue(path: str | Path | None = None) -> list[dict[str, str]]:
    p = Path(path) if path else DEFAULT_CATALOGUE
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def find_catalogue_row(rows: list[dict[str, str]], game: str, bug_id: Any) -> dict[str, str] | None:
    for r in rows:
        if r.get("game") == game and str(r.get("bug_id")) == str(bug_id):
            return r
    return None


def validate_armed_set(aset: ArmedSet, *, catalogue: str | Path | None = None,
                       check_catalogue: bool = True) -> list[str]:
    """Problems with a spec; entries starting with "warning:" do not block loading."""
    p: list[str] = []
    seen: set[str] = set()
    rows = None
    if check_catalogue:
        try:
            rows = load_catalogue(catalogue)
        except OSError as e:
            p.append(f"cannot read the catalogue: {e}")
    for c in aset.causes:
        tag = f"cause {c.id}"
        if not ID_RE.match(c.id):
            p.append(f"{tag}: id must match {ID_RE.pattern}")
        if c.id in seen:
            p.append(f"{tag}: duplicate id")
        seen.add(c.id)
        if c.cls not in CLASSES:
            p.append(f"{tag}: class {c.cls!r} not in {CLASSES}")
        if c.archetype not in ARCHETYPES and not c.raw.get("custom_archetype"):
            p.append(f"{tag}: archetype {c.archetype!r} is not one of the 12; set "
                     f"custom_archetype (e.g. 'AI') for a per-game catalogue archetype")
        for role, spec, reg in (("gate", c.gate, GATES), ("oracle", c.oracle, ORACLES)):
            if not spec.get("type"):
                p.append(f"{tag}: {role} has no type")
            elif spec["type"] not in reg:
                p.append(f"{tag}: {role} type {spec['type']!r} is not registered (plugins?)")
        g = c.gate
        if g.get("type") == "chain":
            for i, l in enumerate(g.get("links") or []):
                if l.get("type") not in GATES:
                    p.append(f"{tag}: gate link {i} type {l.get('type')!r} not registered")
        if c.cls == "RP" and g.get("type") != "chain":
            p.append(f"{tag}: an RP gate must be a chain so its R link and P prefix can be "
                     f"measured standalone (Addendum M)")
        if c.cls == "P" and g.get("type") not in ("chain", "PKR", "LAT", "OBJ", "SPW", "AMM") \
                and g.get("type") in ARCHETYPES:
            p.append(f"warning: {tag}: class P asserted on a single-step {g.get('type')} gate "
                     f"(PROTOCOL 1.1: single-step gates are never P)")
        if c.cls == "A" and g.get("type") not in ("none", "alive", "COL", "HAZ") \
                and not (g.get("type") == "SPW" and g.get("include_initial")):
            p.append(f"warning: {tag}: class A asserted on a non-empty gate {g.get('type')!r}")
        cat = c.catalogue
        for k in ("game", "bug_id", "source"):
            if not cat.get(k):
                p.append(f"{tag}: catalogue.{k} is required (every cause maps to a catalogue row)")
        if rows is not None and cat.get("game") and cat.get("bug_id") is not None:
            row = find_catalogue_row(rows, str(cat["game"]), cat["bug_id"])
            if row is None:
                p.append(f"{tag}: catalogue row game={cat['game']!r} bug_id={cat['bug_id']!r} not found")
            elif cat.get("truelove_type") and row.get("truelove_type") != cat["truelove_type"]:
                p.append(f"{tag}: catalogue truelove_type {cat['truelove_type']!r} != row "
                         f"{row.get('truelove_type')!r}")
        if not c.patch:
            p.append(f"warning: {tag}: no patch edits (adapter-side cause?)")
        for i, e in enumerate(c.patch):
            for k in ("file", "anchor", "block"):
                if not e.get(k):
                    p.append(f"{tag}: patch[{i}].{k} is required")
            if e.get("where", "after") not in ("after", "before"):
                p.append(f"{tag}: patch[{i}].where must be 'after' or 'before'")
        sab = c.sabotage
        if not sab:
            p.append(f"warning: {tag}: no sabotage route (PROTOCOL 1.5 rule 2 needs one)")
        else:
            route = sab.get("route")
            if route not in ("patch", "config", "callable"):
                p.append(f"{tag}: sabotage.route must be patch, config or callable")
            if route == "patch":
                sid = sab.get("id")
                if not sid or not ID_RE.match(str(sid)):
                    p.append(f"{tag}: a patch sabotage needs an id")
                elif sid in seen or sid in aset.ids():
                    p.append(f"{tag}: sabotage id {sid!r} collides with a cause id")
                if not sab.get("patch"):
                    p.append(f"{tag}: a patch sabotage needs patch edits")
            if route == "callable" and not sab.get("fn"):
                p.append(f"{tag}: a callable sabotage needs fn 'module:function'")
            if route == "config" and not isinstance(sab.get("config"), Mapping):
                p.append(f"{tag}: a config sabotage needs a config dict")
    sids = [c.sabotage_id for c in aset.causes if c.sabotage_id]
    if len(sids) != len(set(sids)):
        p.append("sabotage ids are not unique")
    return p


def composition(aset: ArmedSet) -> dict[str, Any]:
    """Asserted class counts against the Stage 3 minima (PROTOCOL section 1.6)."""
    mins = {"R": 4, "P": 4, "RP": 3, "A": 4}
    n = {k: sum(1 for c in aset.causes if c.cls == k) for k in CLASSES}
    return {"asserted": n, "minimum": mins,
            "shortfall": {k: max(0, mins[k] - n[k]) for k in CLASSES},
            "archetypes": sorted({c.archetype for c in aset.causes})}


def resolve_callable(ref: str) -> Any:
    """'package.module:attr' -> the attribute."""
    if ":" not in ref:
        raise ValueError(f"expected 'module:attr', got {ref!r}")
    mod, attr = ref.split(":", 1)
    obj: Any = importlib.import_module(mod)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj
