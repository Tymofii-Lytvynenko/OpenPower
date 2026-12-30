"""Pytest bootstrap for OpenPower-Base: resolve modules.* from OpenPower-Base and src.* from OpenPower."""

from __future__ import annotations

import sys
from pathlib import Path

BASE_REPO = Path(__file__).resolve().parents[1]
ENGINE_REPO = BASE_REPO.parent / "OpenPower-Core"

for path in (str(ENGINE_REPO), str(BASE_REPO)):
    if path in sys.path:
        sys.path.remove(path)
# OpenPower-Base first so modules.base / modules.energy_crisis resolve from this repo.
sys.path.insert(0, str(ENGINE_REPO))
sys.path.insert(0, str(BASE_REPO))
