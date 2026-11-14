"""Human-like layer version 1.1 (coach review 2026-11-14, fix 1, the held trigger).

Version 1.0 is ``ufa/humanlike.py``. It is pinned (sha256 2fd97117...96c5 in every census
plan and census.json of 2026-11-10) and is NOT edited, so every result measured with it
stays reproducible from the file as it is.

The fault in 1.0. ``HumanLikeLayer._configure`` copies the eye height, the target height,
look support and the turn sizes into its aim macro, but never ``caps["fire_release"]``.
Only ``AimMacro.configure`` copies that flag, and only ``ufa.aim.ActionResolver`` (the bare
adapter path used by smoke and replay) calls it. Under the layer the macro therefore keeps
``fire_release = False`` and holds the trigger on consecutive steps, so a game whose
adapter declares ``fire_release`` (one shot per press) fires once per held run. The per
step ``extra.fire_needs_release`` flag is read inside ``AimMacro.resolve`` from the
observation and was never affected.

Version 1.1 changes exactly one thing. After the 1.0 configuration it sets
``self.macro.fire_release = bool(caps.get("fire_release"))``, the same expression
``AimMacro.configure`` uses. Everything else is inherited unchanged. It also labels itself
(``capabilities()["humanlike_layer"]["version"]``) so a stream says which layer made it.

Selection is explicit. A round names the version in its configuration, for example
``{"humanlike_layer": "1.1"}``, and builds its layer through ``make_layer`` or
``layer_class``. A configuration that names no version gets 1.0, so every existing caller
and every existing configuration behaves byte for byte as before. The 1.0 class is
returned as the very object ``ufa.humanlike.HumanLikeLayer``, never a copy.
"""
from __future__ import annotations

from typing import Any, Mapping

from .base import Adapter
from .humanlike import HumanLikeLayer

#: The configuration key a round uses to choose the layer version.
CONFIG_KEY: str = "humanlike_layer"
#: The version a configuration gets when it names none (the pinned 1.0 file).
DEFAULT_VERSION: str = "1.0"


class HumanLikeLayerV1_1(HumanLikeLayer):
    """Version 1.0 plus the one missing wiring line: the macro clicks when the adapter
    declares ``caps["fire_release"]``."""

    layer_version: str = "1.1"

    def _configure(self, caps: Mapping[str, Any]) -> None:
        super()._configure(caps)
        # the one fix: the same expression AimMacro.configure uses (ufa/aim.py)
        self.macro.fire_release = bool(caps.get("fire_release"))

    def capabilities(self) -> dict[str, Any]:
        caps = super().capabilities()
        caps["humanlike_layer"]["version"] = self.layer_version
        caps["humanlike_layer"]["aim_macro"]["fire_release"] = bool(self.macro.fire_release)
        return caps


#: Every layer version a round may name. "1.0" is the pinned class itself.
LAYERS: dict[str, type[HumanLikeLayer]] = {"1.0": HumanLikeLayer, "1.1": HumanLikeLayerV1_1}


def version_from_config(config: Mapping[str, Any] | None) -> str:
    """The layer version a round configuration names, else 1.0."""
    return _checked((config or {}).get(CONFIG_KEY, DEFAULT_VERSION))


def _checked(v: Any) -> str:
    """A version must be one of the exact strings in LAYERS. A number such as 1.1 is refused,
    so a configuration cannot select a layer by an accident of float formatting."""
    if not isinstance(v, str) or v not in LAYERS:
        raise ValueError(f"unknown human-like layer version {v!r}, known {sorted(LAYERS)}")
    return v


def layer_class(version: str = DEFAULT_VERSION) -> type[HumanLikeLayer]:
    """The layer class for a version string. Unknown versions are refused, never guessed."""
    return LAYERS[_checked(version)]


def make_layer(adapter: Adapter, config: Mapping[str, Any] | None = None,
               **layer_kw: Any) -> HumanLikeLayer:
    """Wrap ``adapter`` in the layer version ``config`` names (1.0 when it names none)."""
    return layer_class(version_from_config(config))(adapter, **layer_kw)
