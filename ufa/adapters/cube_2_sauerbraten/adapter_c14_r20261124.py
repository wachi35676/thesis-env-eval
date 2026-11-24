"""Cube 2: Sauerbraten with contract 1.4 attached, dated revision of 2026-11-24.

``adapter.py`` of this folder is named in the pin of the reflex trial R-1d (``ufa/r1d/driver.py``
EXTERNAL_PIN, with ``__init__.py`` and the three hook files), so it is not edited. This module holds a
subclass that adds only the contract 1.4 attachment of ``c14.py``, and its own ``ADAPTER_CLASS``. The
trial imports ``ufa.adapters.cube_2_sauerbraten.adapter`` and never this module.

Load it by its dotted name, ``ufa.adapters.cube_2_sauerbraten.adapter_c14_r20261124``, through
``ufa.registry.load_adapter_class``. The plain slug ``cube_2_sauerbraten`` still loads the unchanged
``adapter.py``, which has no contract 1.4 attachment, so with the group on it would run as plain
contract 1.3 with no validator. That is never a contract 1.4 run.

With the fix group ``contract_1_4`` off, every method below returns exactly what the parent returns and
keeps nothing. The live fix off leg proves it against the base commit's ``adapter.py``.
"""
from __future__ import annotations

from typing import Any

from ufa.adapters.cube_2_sauerbraten import c14 as _c14
from ufa.adapters.cube_2_sauerbraten.adapter import SauerbratenAdapter
from ufa.contract import Action


class SauerbratenAdapter14(SauerbratenAdapter):
    """``SauerbratenAdapter`` plus the fix group ``contract_1_4`` (off by default)."""

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        obs = super()._to_canonical(raw)
        if _c14.on(self):          # keep the hook's reply for post_obs, read only
            self._c14_raw = raw
        return obs

    def reset(self, seed: int) -> dict[str, Any]:
        obs = super().reset(seed)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self._c14_raw, obs, self.config)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        obs, events = super().step(action)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self._c14_raw, obs, self.config)
        return obs, events

    def capabilities(self) -> dict[str, Any]:
        caps = super().capabilities()
        return _c14.caps(caps, self.config) if _c14.on(self) else caps


ADAPTER_CLASS = SauerbratenAdapter14
