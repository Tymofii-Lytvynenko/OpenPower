from datetime import timedelta
from typing import Any, Dict, List, Mapping

from src.shared.actions import ActionSetGameSpeed, ActionSetPaused
from src.shared.events import EventNewDay, EventNewHour, EventRealSecond
from src.shared.state import GAME_EPOCH, GameState
from src.shared.system_interfaces import (
    ICheckpointedSystem,
    ISystem,
    SystemAccess,
    SystemPhase,
)
from src.shared.system_state import (
    SYSTEM_STATE_CHECKPOINT,
    export_declared_checkpoint_state,
)


class TimeSystem(ISystem, ICheckpointedSystem):
    """
    Manages the flow of game time.
    Calculates date progression and fires temporal events.

    Responsibility:
    - Reads 'ActionSetGameSpeed' / 'ActionSetPaused'
    - Updates 'state.time' (Year, Month, Day)
    - Emits 'EventNewDay', 'EventNewHour', and 'EventRealSecond'
    """

    access = SystemAccess(
        reads=frozenset(),
        writes=frozenset(),
        handles=frozenset({ActionSetGameSpeed, ActionSetPaused}),
        phase=SystemPhase.CLOCK,
    )

    runtime_state_contract = {
        "real_sec_timer": SYSTEM_STATE_CHECKPOINT,
        "last_event_total_minutes": SYSTEM_STATE_CHECKPOINT,
    }

    # Pre-calculated "Game Minutes per Real Second" per speed level.
    # This lives on the class so save/load audits only track truly mutable runtime state.
    MINUTES_PER_SEC: Dict[int, float] = {
        1: 30.0,
        2: 60.0,
        3: 120.0,
        4: 600.0,
        5: 2400.0,
    }

    def __init__(self):
        # Trackers for the Real Second Heartbeat
        self.real_sec_timer = 0.0
        self.last_event_total_minutes = 0

    @property
    def id(self) -> str:
        return "base.time"

    @property
    def dependencies(self) -> List[str]:
        # Time has no dependencies on other gameplay systems.
        return []

    def export_persistent_state(self) -> dict[str, Any]:
        return export_declared_checkpoint_state(self)

    def import_persistent_state(self, data: Mapping[str, Any]) -> None:
        self.real_sec_timer = float(data.get("real_sec_timer", 0.0) or 0.0)
        self.last_event_total_minutes = int(data.get("last_event_total_minutes", 0) or 0)

    def update(self, state: GameState, delta_time: float) -> None:
        t = state.time

        # 1. Handle Control Actions
        # We iterate through actions to see if speed was changed this tick
        for action in state.current_actions:
            if isinstance(action, ActionSetGameSpeed):
                # Clamp speed between 1 and 5
                t.speed_level = max(1, min(5, action.speed_level))
                state.globals["game_speed"] = t.speed_level

            elif isinstance(action, ActionSetPaused):
                t.is_paused = action.is_paused

        # 2. Real Second Heartbeat
        # We process this BEFORE the pause check so the heartbeat continues
        # even if the game is paused (useful for UI updates).
        self.real_sec_timer += delta_time

        if self.real_sec_timer >= 1.0:
            # While paused, report 0 without advancing last_event_total_minutes
            # so accrued elapsed simulation time is conserved across pause/resume (issue #14).
            if t.is_paused:
                minutes_passed = 0
            else:
                minutes_passed = max(0, t.total_minutes - self.last_event_total_minutes)
                self.last_event_total_minutes = t.total_minutes
            game_seconds = minutes_passed * 60

            state.events.append(
                EventRealSecond(
                    game_seconds_passed=float(game_seconds),
                    is_paused=t.is_paused,
                )
            )

            # Maintain phase
            self.real_sec_timer -= 1.0

        # 3. Check Pause State
        if t.is_paused:
            return

        # 4. Calculate Time Progression
        # Get the rate based on current speed level (default to Normal/Level 3 if invalid)
        rate = self.MINUTES_PER_SEC.get(t.speed_level, 120.0)

        # Accumulate fractional minutes
        t._accumulator += delta_time * rate

        # 5. Integer Step Logic
        # We only update the simulation if at least 1 in-game minute has passed.
        if t._accumulator >= 1.0:
            prev_total_minutes = t.total_minutes
            minutes_delta = int(t._accumulator)
            t.total_minutes += minutes_delta
            t._accumulator -= minutes_delta  # Keep the remainder

            # --- Temporal Update & Signaling ---

            # Recalculate human-readable fields using Python's robust datetime logic
            current_dt = GAME_EPOCH + timedelta(minutes=t.total_minutes)

            # Update optimized integers
            t.year = current_dt.year
            t.month = current_dt.month
            t.day = current_dt.day
            t.hour = current_dt.hour
            t.minute = current_dt.minute

            # Update UI string
            t.date_str = current_dt.strftime("%Y-%m-%d %H:%M")

            # 6. Emit Temporal Events for every crossed hour/day boundary (issue #14)
            prev_hour_index = prev_total_minutes // 60
            curr_hour_index = t.total_minutes // 60
            for hour_index in range(prev_hour_index + 1, curr_hour_index + 1):
                boundary_minutes = hour_index * 60
                boundary_dt = GAME_EPOCH + timedelta(minutes=boundary_minutes)
                state.events.append(EventNewHour(boundary_dt.hour, boundary_minutes))

            prev_day_index = prev_total_minutes // 1440
            curr_day_index = t.total_minutes // 1440
            for day_index in range(prev_day_index + 1, curr_day_index + 1):
                boundary_dt = GAME_EPOCH + timedelta(days=day_index)
                state.events.append(
                    EventNewDay(boundary_dt.day, boundary_dt.month, boundary_dt.year)
                )
