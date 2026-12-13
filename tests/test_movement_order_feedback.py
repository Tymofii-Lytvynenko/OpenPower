import unittest

import polars as pl

from modules.base.systems.military.military_system import (
    UNIT_SCHEMA,
    MilitarySystem,
    UnitFactory,
)
from src.core.map.geo import GeoCoordinate
from src.shared.actions import ActionMoveUnit
from src.shared.state import GameState


class TestMovementOrderFeedback(unittest.TestCase):
    def test_process_persists_rejected_feedback_table_and_journal_result(self) -> None:
        unit = UnitFactory().create(
            "USA-infantry-001",
            "USA",
            "infantry",
            100,
            1,
            GeoCoordinate(0.0, 0.0),
            0,
        )
        unit["readiness_status"] = "ready"
        units = pl.DataFrame([unit], schema=UNIT_SCHEMA)
        state = GameState(
            tables={
                "units": units,
                "regions": pl.DataFrame(
                    {
                        "id": [1, 2],
                        "owner": ["USA", "USA"],
                        "latitude": [0.0, None],
                        "longitude": [0.0, None],
                    },
                    schema={
                        "id": pl.Int64,
                        "owner": pl.String,
                        "latitude": pl.Float64,
                        "longitude": pl.Float64,
                    },
                ),
                "countries": pl.DataFrame(
                    {"id": ["USA"], "military_count": [100], "money_reserves": [0.0]}
                ),
            }
        )
        state.time.total_minutes = 42
        state.current_actions = [ActionMoveUnit("USA", unit["id"], 2)]

        service = MilitarySystem()._movement_order_service
        service.process(state, units)

        feedback_rows = state.get_table("unit_order_feedback").to_dicts()
        self.assertEqual(len(feedback_rows), 1)
        row = feedback_rows[0]
        expected_reason = "The destination has no valid geographic location."
        self.assertEqual(row["status"], "rejected")
        self.assertEqual(row["order_type"], "move")
        self.assertEqual(row["owner_country_id"], "USA")
        self.assertEqual(row["unit_id"], "USA-infantry-001")
        self.assertEqual(row["reason"], expected_reason)
        self.assertEqual(row["created_at_minute"], 42)

        self.assertEqual(len(state.journal.command_results), 1)
        journal_entry = state.journal.command_results[0]
        self.assertEqual(journal_entry["status"], "rejected")
        self.assertEqual(journal_entry["player_id"], "USA")
        self.assertEqual(journal_entry["action_type"], "ActionMoveUnit")
        self.assertEqual(journal_entry["unit_id"], "USA-infantry-001")
        self.assertEqual(journal_entry["reason"], expected_reason)
