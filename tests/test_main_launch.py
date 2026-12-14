from __future__ import annotations

import builtins
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import main


class MainLaunchTest(unittest.TestCase):
    def _fake_gui_modules(
        self,
        *,
        run_side_effect: BaseException | None = None,
    ) -> tuple[dict[str, SimpleNamespace], MagicMock, MagicMock, list[str]]:
        events: list[str] = []

        def fake_run() -> None:
            events.append("arcade.run")
            if run_side_effect is not None:
                raise run_side_effect

        window_instance = MagicMock()
        window_instance.setup.side_effect = lambda: events.append("window.setup")
        main_window_cls = MagicMock(return_value=window_instance)

        config_instance = SimpleNamespace(
            project_root=main.ROOT_DIR,
            active_mods=["base"],
        )
        game_config_cls = MagicMock(return_value=config_instance)

        modules = {
            "arcade": SimpleNamespace(run=fake_run),
            "src.client.window": SimpleNamespace(MainWindow=main_window_cls),
            "src.shared.config": SimpleNamespace(GameConfig=game_config_cls),
        }
        return modules, main_window_cls, game_config_cls, events

    def _run_with_profiler(
        self,
        profiler: MagicMock,
        *,
        run_side_effect: BaseException | None = None,
        expect_error: bool = False,
    ) -> tuple[int | None, Path, str | None]:
        modules, _, _, _ = self._fake_gui_modules(run_side_effect=run_side_effect)
        modules["pyinstrument"] = SimpleNamespace(
            Profiler=MagicMock(return_value=profiler)
        )

        with tempfile.TemporaryDirectory() as directory:
            tmp_root = Path(directory)
            with (
                patch.dict(sys.modules, modules),
                patch.dict(os.environ, {"OPENPOWER_PROFILE": "1"}, clear=False),
                patch.object(main, "ROOT_DIR", tmp_root),
            ):
                if expect_error:
                    with self.assertRaisesRegex(RuntimeError, "boom"):
                        main.main([])
                    exit_code = None
                else:
                    exit_code = main.main([])

            exported = tmp_root / "profile_results.html"
            content = (
                exported.read_text(encoding="utf-8") if exported.exists() else None
            )
            return exit_code, exported, content

    def test_cli_explicit_args_forward_exit_code_without_gui(self) -> None:
        cli_main = MagicMock(return_value=3)
        with (
            patch.dict(sys.modules, {"src.cli": SimpleNamespace(main=cli_main)}),
            patch.dict(os.environ, {"OPENPOWER_PROFILE": "0"}, clear=False),
        ):
            exit_code = main.main(["--help", "--verbose"])

        self.assertEqual(exit_code, 3)
        cli_main.assert_called_once_with(["--help", "--verbose"])

    def test_cli_sys_argv_forwarding_without_gui(self) -> None:
        cli_main = MagicMock(return_value=5)
        with (
            patch.dict(sys.modules, {"src.cli": SimpleNamespace(main=cli_main)}),
            patch.object(sys, "argv", ["main.py", "status", "--json"]),
        ):
            exit_code = main.main()

        self.assertEqual(exit_code, 5)
        cli_main.assert_called_once_with(["status", "--json"])

    def test_no_args_configures_window_and_runs_setup_before_arcade_run(self) -> None:
        modules, main_window_cls, game_config_cls, events = self._fake_gui_modules()

        with (
            patch.dict(sys.modules, modules),
            patch.dict(os.environ, {"OPENPOWER_PROFILE": "0"}, clear=False),
        ):
            exit_code = main.main([])

        self.assertEqual(exit_code, 0)
        game_config_cls.assert_called_once_with(main.ROOT_DIR)
        main_window_cls.assert_called_once_with(
            game_config_cls.return_value,
            session_factory=main.create_local_session,
        )
        self.assertEqual(events, ["window.setup", "arcade.run"])

    def test_profiling_enabled_with_missing_pyinstrument_still_runs(self) -> None:
        modules, _, _, events = self._fake_gui_modules()
        real_import = builtins.__import__

        def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "pyinstrument":
                raise ImportError("pyinstrument not installed")
            return real_import(name, globals, locals, fromlist, level)

        with (
            patch.dict(sys.modules, modules),
            patch.dict(os.environ, {"OPENPOWER_PROFILE": "1"}, clear=False),
            patch("builtins.__import__", side_effect=fake_import),
        ):
            exit_code = main.main([])

        self.assertEqual(exit_code, 0)
        self.assertEqual(events, ["window.setup", "arcade.run"])

    def test_profiling_available_exports_html_on_success(self) -> None:
        profiler = MagicMock(last_session=object())
        profiler.output_html.return_value = "<html>ok</html>"

        exit_code, _, content = self._run_with_profiler(profiler)

        self.assertEqual(exit_code, 0)
        profiler.start.assert_called_once_with()
        profiler.stop.assert_called_once_with()
        self.assertEqual(content, "<html>ok</html>")

    def test_profiling_stops_and_exports_even_when_arcade_run_fails(self) -> None:
        profiler = MagicMock(last_session=object())
        profiler.output_html.return_value = "<html>crash</html>"

        _, _, content = self._run_with_profiler(
            profiler,
            run_side_effect=RuntimeError("boom"),
            expect_error=True,
        )

        profiler.start.assert_called_once_with()
        profiler.stop.assert_called_once_with()
        self.assertEqual(content, "<html>crash</html>")

    def test_profiling_no_output_when_last_session_is_none(self) -> None:
        profiler = MagicMock(last_session=None)

        exit_code, _, content = self._run_with_profiler(profiler)

        self.assertEqual(exit_code, 0)
        profiler.start.assert_called_once_with()
        profiler.stop.assert_called_once_with()
        self.assertIsNone(content)

    def test_dunder_main_guard_configures_multiprocessing_and_exits(self) -> None:
        cli_main = MagicMock(return_value=7)
        root_str = str(Path(main.__file__).resolve().parent)
        patched_path = [entry for entry in sys.path if entry != root_str]

        with (
            patch.dict(sys.modules, {"src.cli": SimpleNamespace(main=cli_main)}),
            patch.object(sys, "argv", ["main.py", "--version"]),
            patch.object(sys, "path", patched_path),
            patch("multiprocessing.freeze_support") as freeze_support,
            patch("multiprocessing.set_start_method") as set_start_method,
            self.assertRaises(SystemExit) as exc_info,
        ):
            runpy.run_path(str(Path(main.__file__)), run_name="__main__")

        self.assertEqual(exc_info.exception.code, 7)
        freeze_support.assert_called_once_with()
        set_start_method.assert_called_once_with("spawn", force=True)
        cli_main.assert_called_once_with(["--version"])

    def test_create_local_session_cleans_up_when_proxy_fails_with_dead_process(
        self,
    ) -> None:
        process = MagicMock()
        process.is_alive.return_value = False
        action_queue = MagicMock()
        state_queue = MagicMock()
        progress_queue = MagicMock()
        snapshot_ack_queue = MagicMock()
        bundle = SimpleNamespace(
            map_data=object(),
            action_queue=action_queue,
            state_queue=state_queue,
            progress_queue=progress_queue,
            snapshot_ack_queue=snapshot_ack_queue,
            process=process,
        )
        config = SimpleNamespace(user_data_dir=Path("user-data"))
        modules = {
            "src.client.client_session": SimpleNamespace(
                ClientSessionProxy=MagicMock(side_effect=RuntimeError("proxy failed"))
            ),
            "src.modding.client_extensions": SimpleNamespace(
                load_client_presentation=MagicMock(return_value=object())
            ),
            "src.server.launcher": SimpleNamespace(
                spawn_local_server=MagicMock(return_value=bundle)
            ),
        }

        with (
            patch.dict(sys.modules, modules),
            self.assertRaisesRegex(RuntimeError, "proxy failed"),
        ):
            main.create_local_session(config)

        process.is_alive.assert_called_once_with()
        process.terminate.assert_not_called()
        process.join.assert_called_once_with(timeout=5.0)
        action_queue.close.assert_called_once_with()
        state_queue.close.assert_called_once_with()
        progress_queue.close.assert_called_once_with()
        snapshot_ack_queue.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
