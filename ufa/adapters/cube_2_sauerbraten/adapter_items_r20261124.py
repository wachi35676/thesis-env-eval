"""Cube 2: Sauerbraten with the per build items claim, dated erratum of 2026-11-24 (decision log H417, option C).

``adapter.py``, ``__init__.py``, ``c14.py``, ``adapter_c14_r20261124.py`` and the ``hook/`` files of this folder are
not edited. ``adapter.py`` and the hook files are pinned by the reflex trial R-1d (``ufa/r1d/driver.py``
EXTERNAL_PIN, H414 point 4), and ``adapter_c14_r20261124.py`` and ``c14.py`` are pinned by the hook only legs of
row H416. This module holds a subclass of ``adapter_c14_r20261124.SauerbratenAdapter14`` that adds only the
per build rule of ``ufa/items_claim_r20261124.py``, and its own ``ADAPTER_CLASS``.

Load it by its dotted name, ``ufa.adapters.cube_2_sauerbraten.adapter_items_r20261124``, through
``ufa.registry.load_adapter_class``. The plain slug ``cube_2_sauerbraten`` still loads the unchanged
``adapter.py``, which keeps the false claim (``extra.items`` claimed under the items group on the shared build
979b6f28, which sends no items). The plain slug is kept that way only so that R-1d and the earlier records stay
reproducible. It is not to be used for a new launch with the items group on.

What the subclass changes, and only in this cell: the items group is on, ``claim_items`` is not set, and the
binary of the launch hashes to a build in ``NO_ITEMS_BUILDS["cube_2_sauerbraten"]``. Then the
capabilities do not claim ``extra.items`` and carry ``items_claim_build`` with the hash and the reason. In every
other cell every method returns exactly what ``SauerbratenAdapter14`` returns. With ``contract_1_4`` on, ``c14.py``
has already removed the claim when ``claim_items`` is not set, so the drop here finds nothing to remove, adds
nothing, and the ``items_declaration`` fields stay as ``c14.py`` wrote them.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa import items_claim_r20261124 as _items
from ufa.adapters.cube_2_sauerbraten.adapter import BINARY, WORK_WSL
from ufa.adapters.cube_2_sauerbraten.adapter_c14_r20261124 import SauerbratenAdapter14


class SauerbratenAdapterItems(SauerbratenAdapter14):
    """``SauerbratenAdapter14`` plus the per build items claim of H417 option C."""

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        super().launch(seed, config)
        self._items_build = _items.decide(self.name, self.config, self._fix,
                                          self.config.get("binary") or BINARY, WORK_WSL)

    def capabilities(self) -> dict[str, Any]:
        return _items.drop(super().capabilities(), getattr(self, "_items_build", None))


ADAPTER_CLASS = SauerbratenAdapterItems
