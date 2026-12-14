from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from main import create_local_session


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _bundle(process):
    return SimpleNamespace(
        map_data=object(),
        action_queue=Mock(),
        state_queue=Mock(),
        progress_queue=Mock(),
        snapshot_ack_queue=Mock(),
        process=process,
    )


def test_composition_root_cleans_spawned_process_when_proxy_creation_fails(
    tmp_path: Path,
) -> None:
    process = Mock()
    process.is_alive.return_value = True
    bundle = _bundle(process)
    bundle.telemetry_queue = Mock()
    config = SimpleNamespace(user_data_dir=tmp_path / "user-data")

    with (
        patch(
            "src.modding.client_extensions.load_client_presentation", return_value={}
        ),
        patch("src.server.launcher.spawn_local_server", return_value=bundle) as spawn,
        patch(
            "src.client.client_session.ClientSessionProxy",
            side_effect=RuntimeError("proxy failed"),
        ),
        pytest.raises(RuntimeError, match="proxy failed"),
    ):
        create_local_session(config, save_name="save-a", player_tag="USA")

    spawn.assert_called_once()
    process.terminate.assert_called_once_with()
    process.join.assert_called_once_with(timeout=5.0)
    bundle.action_queue.close.assert_called_once_with()
    bundle.state_queue.close.assert_called_once_with()
    bundle.progress_queue.close.assert_called_once_with()
    bundle.snapshot_ack_queue.close.assert_called_once_with()
    bundle.telemetry_queue.close.assert_called_once_with()


def test_composition_root_passes_ipc_channels_into_proxy(tmp_path: Path) -> None:
    bundle = _bundle(Mock())
    proxy = object()
    config = SimpleNamespace(user_data_dir=tmp_path / "user-data")

    with (
        patch(
            "src.modding.client_extensions.load_client_presentation", return_value={}
        ),
        patch("src.server.launcher.spawn_local_server", return_value=bundle),
        patch(
            "src.client.client_session.ClientSessionProxy", return_value=proxy
        ) as client_proxy,
    ):
        result = create_local_session(config)

    _require(result is proxy, "expected create_local_session to return proxy")
    _require(
        client_proxy.call_args.kwargs["process"] is bundle.process,
        "expected process kwarg to match bundle.process",
    )
    _require(
        client_proxy.call_args.kwargs["progress_queue"] is bundle.progress_queue,
        "expected progress_queue kwarg to match bundle.progress_queue",
    )


@pytest.mark.parametrize("queue_mode", ["missing", "none", "present"])
def test_composition_root_always_injects_absolute_telemetry_output_dir(
    tmp_path: Path,
    queue_mode: str,
) -> None:
    bundle = _bundle(Mock())
    telemetry_queue = Mock()
    if queue_mode == "none":
        bundle.telemetry_queue = None
    elif queue_mode == "present":
        bundle.telemetry_queue = telemetry_queue

    custom_user_data_dir = (tmp_path / "custom-user-data").resolve()
    config = SimpleNamespace(user_data_dir=custom_user_data_dir)
    proxy = object()

    with (
        patch(
            "src.modding.client_extensions.load_client_presentation", return_value={}
        ),
        patch("src.server.launcher.spawn_local_server", return_value=bundle),
        patch(
            "src.client.client_session.ClientSessionProxy", return_value=proxy
        ) as client_proxy,
    ):
        result = create_local_session(config)

    _require(result is proxy, "expected create_local_session to return proxy")
    kwargs = client_proxy.call_args.kwargs
    expected_dir = custom_user_data_dir / "telemetry"
    _require(expected_dir.is_absolute(), "expected telemetry_output_dir to be absolute")
    _require(
        kwargs["telemetry_output_dir"] == expected_dir,
        "expected telemetry_output_dir to match user_data_dir/telemetry",
    )
    if queue_mode == "present":
        _require(
            kwargs["telemetry_queue"] is telemetry_queue,
            "expected telemetry_queue kwarg to match bundle.telemetry_queue",
        )
    else:
        _require(
            "telemetry_queue" not in kwargs,
            "expected telemetry_queue kwarg to be omitted",
        )
