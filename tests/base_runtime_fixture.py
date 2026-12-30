"""Build the same split-Checkout Base session as production, with isolated test storage."""

from __future__ import annotations

import multiprocessing as mp
from pathlib import Path

import pytest

from src.client.client_session import ClientSessionProxy
from src.shared.config import GameConfig

BASE_REPO = Path(__file__).resolve().parents[1]
ENGINE_REPO = BASE_REPO.parent / "OpenPower-Core"


def base_config(storage_root: Path) -> GameConfig:
    # Keep module code at its canonical checkout. Copying registration.py into
    # a temporary project makes its manifest disagree with Python's cached
    # modules.base package and can poison the next spawned server's sys.path.
    return GameConfig(
        ENGINE_REPO,
        module_dirs=[BASE_REPO / "modules"],
        requested_mods=["base"],
        user_data_dir=storage_root / "user_data",
        cache_dir=storage_root / "cache",
    )


def shutdown_proxy(session: ClientSessionProxy) -> None:
    process = session.process
    try:
        pid = process.pid
    except ValueError:
        # An already-closed process handle means the owner has released it.
        pid = None
    session.shutdown()
    # The client owns reaping and closing its process. Querying is_alive()
    # afterwards raises; a test must not perform a second terminate/join.
    with pytest.raises(ValueError, match="process object is closed"):
        process.is_alive()
    if pid is not None:
        assert pid not in {child.pid for child in mp.active_children()}
