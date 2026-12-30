from pathlib import Path

import pytest

from src.server.session import GameSession
from src.shared.actions import ActionSetGameSpeed, ActionSetPaused
from src.shared.config import GameConfig
from src.shared.events import EventNewDay, EventRandomEventTriggered

PLAYER_ID = "local_admin"
FIXED_SEED = 5
# 2001-01-31 00:00 in minutes since GAME_EPOCH (2001-01-01 00:00).
JUST_BEFORE_MONTH_BOUNDARY_MINUTES = 30 * 24 * 60


def _population_totals(state) -> tuple[int, int, int]:
    regions = state.tables["regions"]
    return tuple(int(regions[column].sum() or 0) for column in ("pop_14", "pop_15_64", "pop_65"))


@pytest.mark.parametrize("player_tag", ["USA", "ALB"])
def test_freeplay_month_boundary_processes_ai_random_events_and_demographics(player_tag: str) -> None:
    """Verify freeplay AI, random events, and demographics across a month boundary."""
    session = GameSession.create_headless(
        GameConfig(Path(__file__).resolve().parents[1]),
        player_tag=player_tag,
        random_seed=FIXED_SEED,
    )
    session.tick(0.1)
    state = session.state

    assert state.globals["player_tag"] == player_tag
    assert state.tables["campaigns"].is_empty()

    # Jump to 2001-01-31 00:00 so the test crosses into February in a couple of ticks.
    state.time.total_minutes = JUST_BEFORE_MONTH_BOUNDARY_MINUTES
    state.time.year = 2001
    state.time.month = 1
    state.time.day = 31
    state.time.hour = 0
    state.time.minute = 0
    state.time.date_str = "2001-01-31 00:00"

    starting_population = _population_totals(state)

    session.receive_action(ActionSetPaused(PLAYER_ID, False))
    session.receive_action(ActionSetGameSpeed(PLAYER_ID, 5))

    events_seen = []
    for _ in range(2):
        session.tick(1.0)
        events_seen.extend(state.events)

    assert state.time.year == 2001
    assert state.time.month == 2
    assert any(
        isinstance(event, EventNewDay) and event.year == 2001 and event.month == 2 and event.day == 1
        for event in events_seen
    )
    assert session.engine.systems_map["base.ai"].last_decisions.height > 0
    assert any(isinstance(event, EventRandomEventTriggered) for event in events_seen)
    assert _population_totals(state) != starting_population
    assert state.tables["campaigns"].is_empty()
