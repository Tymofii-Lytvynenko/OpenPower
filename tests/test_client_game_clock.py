import unittest

from src.client.services.client_game_clock import ClientGameClock
from src.shared.state import TimeData


class ClientGameClockTest(unittest.TestCase):
    def test_hard_reset_discards_pending_clock_correction(self) -> None:
        clock = ClientGameClock()
        clock.sync(TimeData(total_minutes=100, speed_level=1, is_paused=True))
        clock.sync(TimeData(total_minutes=102, speed_level=1, is_paused=True))
        clock.sync(TimeData(total_minutes=1000, speed_level=1, is_paused=True))

        clock.advance(0.25)

        self.assertEqual(clock.display_minutes, 1000.0)

    def test_date_text_is_absent_before_sync_and_formatted_after_sync(self) -> None:
        clock = ClientGameClock()
        self.assertIsNone(clock.date_text())

        clock.sync(TimeData(total_minutes=90, speed_level=1, is_paused=True))

        self.assertRegex(clock.date_text(), r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

    def test_clock_advances_every_render_frame_between_snapshots(self) -> None:
        clock = ClientGameClock()
        clock.sync(TimeData(total_minutes=100, speed_level=1, is_paused=False))

        clock.advance(1.0 / 60.0)

        self.assertAlmostEqual(clock.display_minutes, 100.5)

    def test_paused_clock_remains_stationary(self) -> None:
        clock = ClientGameClock()
        clock.sync(TimeData(total_minutes=100, speed_level=3, is_paused=True))

        clock.advance(0.5)

        self.assertEqual(clock.display_minutes, 100.0)

    def test_small_reconciliation_never_reverses_running_clock(self) -> None:
        clock = ClientGameClock()
        clock.sync(TimeData(total_minutes=100, speed_level=1, is_paused=False))
        clock.advance(0.1)
        before_sync = clock.display_minutes
        clock.sync(TimeData(total_minutes=102, speed_level=1, is_paused=False))

        clock.advance(1.0 / 60.0)

        self.assertGreater(clock.display_minutes, before_sync)

    def test_speed_change_reanchors_to_authoritative_time(self) -> None:
        clock = ClientGameClock()
        clock.sync(TimeData(total_minutes=100, speed_level=1, is_paused=False))
        clock.advance(0.1)

        clock.sync(TimeData(total_minutes=104, speed_level=4, is_paused=False))

        self.assertEqual(clock.display_minutes, 104.0)

    def test_loaded_clock_updates_date_text_after_unpause_and_advance(self) -> None:
        # Simulate loading a save at 2001-01-01 17:09 (1029 minutes), paused at speed 2,
        # then unpausing and advancing to 2001-01-02 00:45 (1485 minutes).
        clock = ClientGameClock()
        clock.sync(TimeData(total_minutes=1029, speed_level=2, is_paused=True))
        self.assertEqual(clock.date_text(), "2001-01-01 17:09")

        clock.sync(TimeData(total_minutes=1029, speed_level=2, is_paused=False))
        clock.sync(TimeData(total_minutes=1485, speed_level=2, is_paused=False))
        self.assertEqual(clock.date_text(), "2001-01-02 00:45")


if __name__ == "__main__":
    unittest.main()
