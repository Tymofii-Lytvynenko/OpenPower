"""Regression for exact replay of the event-aware Polars demand calculation."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import polars as pl
from src.shared.state import GameState

from modules.base.systems.economy.internal_economy_system import InternalEconomySystem


def _assert_same_demand_across_replays() -> None:
    # A broad range of positive demand magnitudes exposes rounding differences
    # when resource totals are combined in a scheduler-dependent order.
    count = 192
    ids = [f"C{index:03}" for index in range(count)]
    countries = pl.DataFrame(
        {
            "id": ids,
            "gdp": [2_079_000.3 * (index + 1) ** 2 for index in range(count)],
            "gdp_per_capita": [91.7 + 173.43 * index for index in range(count)],
            "poverty_rate": [(index % 13) / 21 for index in range(count)],
            "human_dev": [0.23 + (index % 19) / 27 for index in range(count)],
            "real_income_index": [0.78 + (index % 9) / 29 for index in range(count)],
            "economic_trade_modifier": [
                0.7 + (index % 7) / 36 for index in range(count)
            ],
        }
    )
    population = pl.DataFrame(
        {
            "country_id": ids,
            "population": [12_643 + 3_719 * index**2 for index in range(count)],
        }
    )
    # A nonempty active demand effect deliberately selects the general Polars
    # implementation, not the ordinary aligned NumPy fast path.
    effects = pl.DataFrame(
        {
            "id": ["event:demand"],
            "event_id": ["event"],
            "status": ["active"],
            "category": ["demand"],
            "subject_type": ["country"],
            "subject_id": [ids[7]],
            "magnitude": [0.13],
            "starts_at_minute": [0],
            "expires_at_minute": [10_000],
        }
    )

    def calculate(
        country_rows: pl.DataFrame, population_rows: pl.DataFrame
    ) -> pl.DataFrame:
        state = GameState(
            tables={"countries": country_rows, "random_event_effects": effects}
        )
        return (
            InternalEconomySystem()
            ._calculate_formulaic_consumption(state, population_rows)
            .sort("country_id", "game_resource_id")
        )

    expected = calculate(countries, population)
    assert expected.height > count
    # This is intentionally exact, not isclose/approx: the persisted state hash
    # contains the float values and must be repeatable on the same build.
    for seed in range(32):
        actual = calculate(
            countries.sample(fraction=1.0, shuffle=True, seed=seed),
            population.sample(fraction=1.0, shuffle=True, seed=seed + 101),
        )
        assert actual.equals(expected), f"Replay {seed} changed demand values."


def test_event_aware_consumption_replays_bit_identically() -> None:
    # Polars reads its thread limit before initialization, so exercise parallel
    # execution in a fresh worker even on CI hosts with a one-thread pool.
    root = Path(__file__).resolve().parents[1]
    environment = {
        **os.environ,
        "POLARS_MAX_THREADS": "2",
        "PYTHONPATH": os.pathsep.join(
            str(path) for path in (root, root.parent / "OpenPower-Core")
        ),
    }
    result = subprocess.run(
        [sys.executable, "-m", "tests.test_event_consumption_determinism"],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    assert pl.thread_pool_size() == 2
    _assert_same_demand_across_replays()
