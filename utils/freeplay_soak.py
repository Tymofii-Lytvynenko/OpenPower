"""Opt-in local server integration soak runner via FreeplayStartTask."""

from __future__ import annotations

import argparse
import math
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from main import create_local_session
from src.client.client_session import ClientSessionProxy
from src.client.tasks.freeplay_start_task import FreeplayServices, FreeplayStartTask
from src.shared.actions import ActionSetGameSpeed, ActionSetPaused
from src.shared.config import GameConfig

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROGRESS_INTERVAL_SECONDS = 15.0
COMMAND_TIMEOUT_SECONDS = 60.0


def _wait_for_client_state(
    session: ClientSessionProxy,
    predicate: Callable[[Any], bool],
    description: str,
    timeout: float = COMMAND_TIMEOUT_SECONDS,
) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not session.process.is_alive():
            raise RuntimeError(
                f"Server process exited while waiting for {description}."
            )
        session.tick(0.0)
        state = session.get_state_snapshot()
        if session.system_errors:
            raise RuntimeError(str(session.system_errors[-1]))
        if state is not None and predicate(state):
            return state
        time.sleep(0.01)
    raise TimeoutError(f"Timed out waiting for {description}.")


def _has_command_result(state: Any, command_id: str) -> bool:
    return any(
        result.get("command_id") == command_id
        for result in state.journal.command_results
    )


def _shutdown_session(session: ClientSessionProxy | None) -> None:
    if session is None:
        return
    process = session.process
    session.shutdown()
    if process.is_alive():
        process.terminate()
    process.join(timeout=5.0)
    if process.is_alive():
        raise RuntimeError("Server process failed to shut down cleanly.")


def _validate_soak_args(seconds: float, country: str, speed: int) -> str:
    player_tag = country.strip().upper()
    if not player_tag:
        raise ValueError("--country must not be empty.")
    if speed < 1 or speed > 5:
        raise ValueError("--speed must be between 1 and 5.")
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("--seconds must be positive.")
    return player_tag


def _start_freeplay_session(
    task: FreeplayStartTask, player_tag: str
) -> ClientSessionProxy:
    context = task.run()
    session = context.session
    if not isinstance(session, ClientSessionProxy):
        raise RuntimeError("Expected ClientSessionProxy from FreeplayStartTask.")
    if session.process.pid is None:
        raise RuntimeError("Server process has no PID.")

    initial_state = session.get_state_snapshot()
    if initial_state is None:
        raise RuntimeError("Initial state snapshot is None.")
    if initial_state.globals.get("player_tag") != player_tag:
        raise RuntimeError(
            f"Expected player_tag={player_tag}, got {initial_state.globals.get('player_tag')!r}."
        )
    if not initial_state.tables["campaigns"].is_empty():
        raise RuntimeError("Expected empty campaigns table in freeplay.")
    if not initial_state.tables["objectives"].is_empty():
        raise RuntimeError("Expected empty objectives table in freeplay.")
    return session


def _configure_soak_speed(session: ClientSessionProxy, speed: int) -> Any:
    pause_cmd = session.receive_action(ActionSetPaused("local_admin", True))
    _wait_for_client_state(
        session,
        lambda s: s.time.is_paused and _has_command_result(s, pause_cmd),
        "pause command",
    )

    speed_cmd = session.receive_action(ActionSetGameSpeed("local_admin", speed))
    _wait_for_client_state(
        session,
        lambda s: s.time.speed_level == speed and _has_command_result(s, speed_cmd),
        "speed command",
    )

    resume_cmd = session.receive_action(ActionSetPaused("local_admin", False))
    return _wait_for_client_state(
        session,
        lambda s: (not s.time.is_paused) and _has_command_result(s, resume_cmd),
        "resume command",
    )


def _run_soak_loop(
    session: ClientSessionProxy,
    resumed_state: Any,
    seconds: float,
    player_tag: str,
    speed: int,
) -> None:
    start_days = resumed_state.time.total_minutes / 1440
    soak_start = time.monotonic()
    soak_end = soak_start + seconds
    next_report = soak_start + PROGRESS_INTERVAL_SECONDS
    start_tick = int(resumed_state.globals["tick"])
    last_advance = soak_start
    ticks = 0
    latest_state = resumed_state

    print(
        f"[freeplay_soak] started country={player_tag} speed={speed} "
        f"seconds={seconds:.1f} start_days={start_days:.2f}",
        flush=True,
    )

    while True:
        now = time.monotonic()
        if now >= soak_end:
            break
        if not session.process.is_alive():
            raise RuntimeError("Server process died during soak.")
        session.tick(0.0)
        if session.system_errors:
            raise RuntimeError(str(session.system_errors[-1]))
        snapshot = session.get_state_snapshot()
        if snapshot is not None:
            if snapshot.time.total_minutes > latest_state.time.total_minutes:
                last_advance = now
            latest_state = snapshot
            # Client polling can run much faster than the authoritative simulation.
            ticks = int(snapshot.globals["tick"]) - start_tick
        if now - last_advance > COMMAND_TIMEOUT_SECONDS:
            raise TimeoutError("Simulation clock stalled.")

        if now >= next_report:
            elapsed = now - soak_start
            days_advanced = latest_state.time.total_minutes / 1440 - start_days
            print(
                f"[freeplay_soak] elapsed={elapsed:.1f}s/{seconds:.1f}s "
                f"days_advanced={days_advanced:.2f} ticks={ticks}",
                flush=True,
            )
            next_report = now + PROGRESS_INTERVAL_SECONDS

        time.sleep(0.01)

    elapsed_total = time.monotonic() - soak_start
    end_days = latest_state.time.total_minutes / 1440
    days_advanced = end_days - start_days
    if days_advanced <= 0:
        raise RuntimeError(
            f"Simulation time did not advance (start_days={start_days}, end_days={end_days})."
        )

    days_per_sec = days_advanced / elapsed_total if elapsed_total > 0 else 0.0
    ticks_per_sec = ticks / elapsed_total if elapsed_total > 0 else 0.0
    print(
        f"[freeplay_soak] COMPLETE country={player_tag} speed={speed} "
        f"elapsed={elapsed_total:.2f}s days_advanced={days_advanced:.2f} "
        f"days_per_sec={days_per_sec:.3f} ticks={ticks} ticks_per_sec={ticks_per_sec:.1f}",
        flush=True,
    )


def run_soak(seconds: float, country: str, speed: int) -> None:
    player_tag = _validate_soak_args(seconds, country, speed)
    config = GameConfig(PROJECT_ROOT)
    # Run headlessly without GUI autosave timers; FreeplayStartTask drives local server IPC.
    task = FreeplayStartTask(
        FreeplayServices(session_factory=create_local_session),
        config,
        player_tag=player_tag,
    )
    session: ClientSessionProxy | None = None

    try:
        session = _start_freeplay_session(task, player_tag)
        resumed_state = _configure_soak_speed(session, speed)
        _run_soak_loop(session, resumed_state, seconds, player_tag, speed)
    finally:
        if session is None:
            session = getattr(task, "_session", None)
        _shutdown_session(session)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Opt-in local server freeplay soak runner via FreeplayStartTask."
    )
    parser.add_argument(
        "--seconds",
        type=float,
        default=3600.0,
        help="Soak duration in wall-clock seconds (default: 3600).",
    )
    parser.add_argument(
        "--country",
        type=str,
        default="USA",
        help="Player country tag (default: USA).",
    )
    parser.add_argument(
        "--speed",
        type=int,
        default=5,
        help="Simulation speed level 1..5 (default: 5).",
    )
    args = parser.parse_args(argv)
    run_soak(seconds=args.seconds, country=args.country, speed=args.speed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
