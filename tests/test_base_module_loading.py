"""Cross-repository verification that OpenPower-Base loads as an external module stack."""

from __future__ import annotations

import sys
from pathlib import Path

BASE_REPO = Path(__file__).resolve().parents[1]
ENGINE_REPO = BASE_REPO.parent / "OpenPower-Core"
if str(ENGINE_REPO) not in sys.path:
    sys.path.insert(0, str(ENGINE_REPO))

from src.shared.mods import discover_mods_in_dirs, resolve_mod_load_order  # noqa: E402


def test_openpower_base_and_energy_crisis_discover_and_resolve() -> None:
    available = discover_mods_in_dirs([BASE_REPO / "modules"])
    assert "base" in available
    assert "energy_crisis" in available
    order = resolve_mod_load_order(["energy_crisis"], available)
    assert [m.id for m in order] == ["base", "energy_crisis"]
