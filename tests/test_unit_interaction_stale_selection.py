from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import MagicMock

from src.client.controllers.unit_interaction_controller import UnitInteractionController


@dataclass
class _DummyGeo:
    latitude: float = 10.0
    longitude: float = 20.0


def _make_projected_unit(unit_id: str, owner: str = "USA") -> SimpleNamespace:
    return SimpleNamespace(
        unit_id=unit_id,
        owner=owner,
        screen_x=100.0,
        screen_y=100.0,
        width=24.0,
        height=24.0,
    )


def _make_controller(units: dict[str, SimpleNamespace]) -> tuple[UnitInteractionController, MagicMock]:
    unit_renderer = MagicMock()
    unit_renderer.get_unit.side_effect = lambda unit_id: units.get(unit_id)
    unit_renderer.billboards = list(units.values())

    map_renderer = MagicMock()
    map_renderer.get_region_id_at_screen_pos.return_value = 42
    map_renderer.get_geo_at_screen_pos.return_value = _DummyGeo()

    net_client = MagicMock()
    net_client.player_id = "p1"

    controller = UnitInteractionController(
        unit_renderer=unit_renderer,
        map_renderer=map_renderer,
        net_client=net_client,
    )
    return controller, net_client


def test_reconcile_selection_updates_primary_when_primary_removed() -> None:
    units = {
        "u1": _make_projected_unit("u1"),
        "u2": _make_projected_unit("u2"),
    }
    controller, _ = _make_controller(units)
    controller.selected_unit_ids = {"u1", "u2"}
    controller.selected_unit_id = "u1"

    del units["u1"]
    changed = controller.reconcile_selection()

    assert changed is True
    assert controller.selected_unit_ids == {"u2"}
    assert controller.selected_unit_id == "u2"


def test_reconcile_selection_clears_all_and_pending_order_when_empty() -> None:
    units = {"u1": _make_projected_unit("u1")}
    controller, _ = _make_controller(units)
    controller.selected_unit_ids = {"u1"}
    controller.selected_unit_id = "u1"
    controller.hovered_unit_id = "u1"
    assert controller.begin_move_order_targeting() is True
    assert controller.pending_order_mode == "move"

    units.clear()
    changed = controller.reconcile_selection()

    assert changed is True
    assert controller.selected_unit_ids == set()
    assert controller.selected_unit_id is None
    assert controller.hovered_unit_id is None
    assert controller.pending_order_mode is None


def test_commands_do_not_send_for_disappeared_units() -> None:
    units = {"u1": _make_projected_unit("u1")}
    controller, net_client = _make_controller(units)
    controller.selected_unit_ids = {"u1"}
    controller.selected_unit_id = "u1"
    controller.begin_move_order_targeting()

    units.clear()

    assert controller.resolve_order_target_click(120.0, 120.0) is False
    assert controller.move_selected_units_to_screen_pos(120.0, 120.0) is False
    assert controller.set_selected_units_readiness("alert") is False
    assert net_client.send_action.call_count == 0
