from __future__ import annotations

import multiprocessing as mp
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any


def _append_sys_path(path: Path) -> None:
    path_str = str(path)
    if path_str not in sys.path:
        sys.path.append(path_str)


# Add the script directory (which may be a frozen extraction directory) before importing src.* so safe-path (-P) and external-CWD launches can resolve src.core.paths.
_append_sys_path(Path(__file__).resolve().parent)

from src.core.paths import ProjectPaths  # noqa: E402


def resolve_root_dir() -> Path:
    """Return the canonical project root from ProjectPaths."""
    return ProjectPaths.root()


ROOT_DIR = resolve_root_dir()
_append_sys_path(ROOT_DIR)


def profiling_enabled(environment: dict[str, str] | None = None) -> bool:
    values = os.environ if environment is None else environment
    return str(values.get("OPENPOWER_PROFILE", "")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def configure_multiprocessing() -> None:
    """Prepare the process model required by frozen Windows application builds."""
    mp.freeze_support()
    mp.set_start_method("spawn", force=True)


def export_profile_html(profiler: Any, output_path: Path) -> Path | None:
    if profiler is None or not profiler.last_session:
        return None
    output_path.write_text(profiler.output_html(), encoding="utf-8")
    return output_path


def create_local_session(
    config, *, save_name=None, player_tag=None, player_party_id=None
):
    """Compose server process and client proxy at the application boundary."""
    from src.client.client_session import ClientSessionProxy
    from src.modding.client_extensions import load_client_presentation
    from src.server.launcher import spawn_local_server

    client_presentation = load_client_presentation(config)
    bundle = spawn_local_server(
        config,
        save_name=save_name,
        player_tag=player_tag,
        player_party_id=player_party_id,
    )
    try:
        return ClientSessionProxy(
            map_data=bundle.map_data,
            action_queue=bundle.action_queue,
            state_queue=bundle.state_queue,
            progress_queue=bundle.progress_queue,
            snapshot_ack_queue=bundle.snapshot_ack_queue,
            process=bundle.process,
            client_presentation=client_presentation,
            # Always inject the configured telemetry directory so ClientSessionProxy
            # does not fall back to a CWD-relative path when telemetry_queue is absent.
            telemetry_output_dir=config.user_data_dir / "telemetry",
            **(
                {"telemetry_queue": bundle.telemetry_queue}
                if getattr(bundle, "telemetry_queue", None) is not None
                else {}
            ),
        )
    except BaseException:
        process = bundle.process
        if process.is_alive():
            process.terminate()
        process.join(timeout=5.0)
        for channel in (
            bundle.action_queue,
            bundle.state_queue,
            bundle.progress_queue,
            bundle.snapshot_ack_queue,
            getattr(bundle, "telemetry_queue", None),
        ):
            if channel is not None:
                channel.close()
        raise


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments:
        from src.cli import main as cli_main

        return cli_main(arguments)

    import arcade

    from src.client.window import MainWindow
    from src.shared.config import GameConfig

    profiler = None
    if profiling_enabled():
        try:
            from pyinstrument import Profiler
        except ImportError:
            pass
        else:
            profiler = Profiler()
            profiler.start()

    print("--- OpenPower Engine Initializing ---")
    print(f"Process ID (PID): {os.getpid()}")

    # 3. Initialize Configuration
    config = GameConfig(ROOT_DIR)
    print(f"[Main] Project Root: {config.project_root}")
    print(f"[Main] Active Mods: {config.active_mods}")

    # 4. Start the Window
    # The Window now owns the NavigationService
    window = MainWindow(config, session_factory=create_local_session)

    # 5. Kickoff
    # window.setup() uses NavigationService to show the LoadingView
    window.setup()

    print("--- Window Created. Handing off to Application Loop. ---")
    try:
        arcade.run()
    finally:
        if profiler is not None:
            profiler.stop()
            output_path = export_profile_html(
                profiler, ROOT_DIR / "profile_results.html"
            )
            if output_path is not None:
                print(f"Saved {output_path}")
    return 0


if __name__ == "__main__":
    configure_multiprocessing()
    raise SystemExit(main())
