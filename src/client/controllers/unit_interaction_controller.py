from __future__ import annotations

from collections.abc import Callable
from time import perf_counter
from typing import Optional

import arcade

from src.client.renderers.map_renderer import MapRenderer
from src.client.renderers.unit_projection import ProjectedUnit
from src.client.renderers.unit_renderer import UnitDragPreview, UnitRenderer
from src.client.services.network_client_service import NetworkClient
from src.shared.actions import ActionAttackUnit, ActionMoveUnit, ActionSetUnitReadiness


class UnitInteractionController:
    """Handles unit hover, selection, and drag-to-move input."""

    def __init__(
        self,
        unit_renderer: UnitRenderer,
        map_renderer: MapRenderer,
        net_client: NetworkClient,
        on_unit_double_click: Callable[[str], None] | None = None,
        on_move_requested: Callable | None = None,
        can_box_select_unit: Callable[[ProjectedUnit], bool] | None = None,
    ):
        self._unit_renderer = unit_renderer
        self._map_renderer = map_renderer
        self._net = net_client
        self._on_unit_double_click = on_unit_double_click
        self._on_move_requested = on_move_requested
        self._can_box_select_unit = can_box_select_unit or (lambda _unit: True)

        self.selected_unit_id: Optional[str] = None
        self.selected_unit_ids: set[str] = set()
        self.hovered_unit_id: Optional[str] = None

        self._dragging_unit: Optional[ProjectedUnit] = None
        self._press_x = 0.0
        self._press_y = 0.0
        self._mouse_x = 0.0
        self._mouse_y = 0.0
        self._drag_threshold = 6.0
        self._double_click_interval_seconds = 0.35
        self._double_click_distance = 9.0
        self._last_click_unit_id: Optional[str] = None
        self._last_click_time = 0.0
        self._last_click_x = 0.0
        self._last_click_y = 0.0
        self._order_target_mode: str | None = None
        self._deselect_on_release_id: str | None = None

    @property
    def pending_order_mode(self) -> str | None:
        return self._order_target_mode

    def begin_move_order_targeting(self) -> bool:
        return self._begin_order_targeting("move")

    def begin_attack_move_targeting(self) -> bool:
        return self._begin_order_targeting("attack_move")

    def _begin_order_targeting(self, mode: str) -> bool:
        self.reconcile_selection()
        if not self.selected_unit_ids:
            return False
        self._order_target_mode = mode
        return True

    def cancel_order_targeting(self) -> bool:
        if self._order_target_mode is None:
            return False
        self._order_target_mode = None
        return True

    def resolve_order_target_click(self, x: float, y: float) -> bool:
        """Consume a map click while a source-style unit order is waiting for a target."""
        self.reconcile_selection()
        mode = self._order_target_mode
        if mode is None:
            return False

        # OpenPower resolves hostile contact along a movement route. REFERENCE's
        # attack-move mode chooses a map destination, not a specific unit.
        accepted = self.move_selected_units_to_screen_pos(x, y)

        if accepted:
            self._order_target_mode = None
        return True

    @property
    def drag_preview(self) -> Optional[UnitDragPreview]:
        if self._dragging_unit is None:
            return None

        return UnitDragPreview(
            unit_id=self._dragging_unit.unit_id,
            owner=self._dragging_unit.owner,
            origin_x=self._dragging_unit.screen_x,
            origin_y=self._dragging_unit.screen_y,
            mouse_x=self._mouse_x,
            mouse_y=self._mouse_y,
        )

    def on_mouse_motion(self, x: float, y: float) -> None:
        self._mouse_x = x
        self._mouse_y = y
        if self._dragging_unit is not None:
            return

        unit = self._unit_renderer.get_unit_at(x, y)
        self.hovered_unit_id = unit.unit_id if unit else None

    def on_mouse_press(self, x: float, y: float, button: int, modifiers: int = 0) -> bool:
        if button != arcade.MOUSE_BUTTON_LEFT:
            return False

        unit = self._unit_renderer.get_unit_at(x, y)
        if unit is None:
            self.hovered_unit_id = None
            return False

        control = bool(modifiers & arcade.key.MOD_CTRL)
        shift = bool(modifiers & arcade.key.MOD_SHIFT)
        self._deselect_on_release_id = None
        if control and unit.unit_id in self.selected_unit_ids:
            self.selected_unit_id = unit.unit_id
            self._deselect_on_release_id = unit.unit_id
        elif control or shift:
            self.selected_unit_ids.add(unit.unit_id)
            self.selected_unit_id = unit.unit_id
        elif unit.unit_id in self.selected_unit_ids and len(self.selected_unit_ids) > 1:
            self.selected_unit_id = unit.unit_id
        else:
            self.selected_unit_id = unit.unit_id
            self.selected_unit_ids = {unit.unit_id}
        self.hovered_unit_id = unit.unit_id
        self._dragging_unit = unit
        self._press_x = x
        self._press_y = y
        self._mouse_x = x
        self._mouse_y = y
        return True

    def on_mouse_drag(self, x: float, y: float, button_mask: int) -> bool:
        if self._dragging_unit is None or not (button_mask & arcade.MOUSE_BUTTON_LEFT):
            return False

        self._mouse_x = x
        self._mouse_y = y
        if self._deselect_on_release_id is not None:
            drag_distance_sq = (x - self._press_x) ** 2 + (y - self._press_y) ** 2
            if drag_distance_sq >= self._drag_threshold * self._drag_threshold:
                self._deselect_on_release_id = None
        return True

    def on_mouse_release(self, x: float, y: float, button: int, modifiers: int = 0) -> bool:
        if button != arcade.MOUSE_BUTTON_LEFT or self._dragging_unit is None:
            return False

        drag_distance_sq = (x - self._press_x) ** 2 + (y - self._press_y) ** 2
        dragged_far_enough = drag_distance_sq >= self._drag_threshold * self._drag_threshold
        unit = self._dragging_unit
        self._dragging_unit = None
        self._mouse_x = x
        self._mouse_y = y

        if not dragged_far_enough:
            if self._deselect_on_release_id is not None:
                self._deselect_selected_unit(self._deselect_on_release_id)
                self._deselect_on_release_id = None
                self._last_click_unit_id = None
                self._last_click_time = 0.0
                return True
            self._handle_click(unit, x, y)
            return True

        self._deselect_on_release_id = None
        self._last_click_unit_id = None
        self._last_click_time = 0.0

        target_region_id = self._map_renderer.get_region_id_at_screen_pos(x, y)
        if target_region_id <= 0:
            return True

        target_geo = self._map_renderer.get_geo_at_screen_pos(x, y)
        if target_geo is None:
            return True

        unit_ids = (
            set(self.selected_unit_ids)
            if unit.unit_id in self.selected_unit_ids and self.selected_unit_ids
            else {unit.unit_id}
        )
        self.move_units_to_target(unit_ids, target_region_id, target_geo.latitude, target_geo.longitude)
        return True

    def _handle_click(self, unit: ProjectedUnit, x: float, y: float) -> None:
        now = perf_counter()
        distance_sq = (x - self._last_click_x) ** 2 + (y - self._last_click_y) ** 2
        same_spot = distance_sq <= self._double_click_distance * self._double_click_distance
        same_unit = self._last_click_unit_id == unit.unit_id
        within_interval = (now - self._last_click_time) <= self._double_click_interval_seconds

        if same_unit and same_spot and within_interval:
            self._last_click_unit_id = None
            self._last_click_time = 0.0
            if self._on_unit_double_click is not None:
                self._on_unit_double_click(unit.unit_id)
            return

        self._last_click_unit_id = unit.unit_id
        self._last_click_time = now
        self._last_click_x = x
        self._last_click_y = y

    def clear_selection(self) -> None:
        self.selected_unit_id = None
        self.selected_unit_ids.clear()
        self._deselect_on_release_id = None

    def reconcile_selection(self) -> bool:
        """Prune selection and transient interaction state against currently indexed units."""
        changed = False
        if self.hovered_unit_id is not None and self._unit_renderer.get_unit(self.hovered_unit_id) is None:
            self.hovered_unit_id = None
            changed = True

        if self._dragging_unit is not None and self._unit_renderer.get_unit(self._dragging_unit.unit_id) is None:
            self._dragging_unit = None
            changed = True

        if not self.selected_unit_ids:
            if self.selected_unit_id is not None:
                self.selected_unit_id = None
                changed = True
            if self._order_target_mode is not None:
                self._order_target_mode = None
                changed = True
            if self._deselect_on_release_id is not None:
                self._deselect_on_release_id = None
                changed = True
            return changed

        valid_ids = {
            unit_id
            for unit_id in self.selected_unit_ids
            if self._unit_renderer.get_unit(unit_id) is not None
        }
        if not valid_ids:
            self.clear_selection()
            if self._order_target_mode is not None:
                self._order_target_mode = None
            return True

        if valid_ids != self.selected_unit_ids:
            self.selected_unit_ids = valid_ids
            changed = True

        if self.selected_unit_id not in valid_ids:
            self.selected_unit_id = min(valid_ids)
            changed = True

        if self._deselect_on_release_id is not None and self._deselect_on_release_id not in valid_ids:
            self._deselect_on_release_id = None
            changed = True

        return changed

    def _deselect_selected_unit(self, unit_id: str) -> None:
        self.selected_unit_ids.discard(unit_id)
        if self.selected_unit_id == unit_id:
            self.selected_unit_id = min(self.selected_unit_ids, default=None)

    def select_unit_by_id(self, unit_id: str) -> bool:
        unit = self._unit_renderer.get_unit(unit_id)
        if unit is None:
            return False

        self.selected_unit_id = unit.unit_id
        self.selected_unit_ids = {unit.unit_id}
        self.hovered_unit_id = unit.unit_id
        self._deselect_on_release_id = None
        return True

    def focus_context_unit(self, unit_id: str) -> bool:
        """Preserve a multi-selection when its selected unit opens the order menu."""
        if unit_id in self.selected_unit_ids:
            unit = self._unit_renderer.get_unit(unit_id)
            if unit is None:
                return False
            self.selected_unit_id = unit_id
            self.hovered_unit_id = unit_id
            return True
        return self.select_unit_by_id(unit_id)

    def get_unit_at(self, x: float, y: float) -> Optional[ProjectedUnit]:
        return self._unit_renderer.get_unit_at(x, y)

    def get_unit_by_id(self, unit_id: str) -> Optional[ProjectedUnit]:
        return self._unit_renderer.get_unit(unit_id)

    def select_units_in_rect(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        modifiers: int = 0,
    ) -> bool:
        left, right = sorted((x1, x2))
        bottom, top = sorted((y1, y2))
        selected = [
            unit
            for unit in self._unit_renderer.billboards
            if self._can_box_select_unit(unit)
            and self._unit_intersects_rect(unit, left, right, bottom, top)
        ]

        selected_ids = {unit.unit_id for unit in selected}
        if modifiers & arcade.key.MOD_CTRL:
            toggled = self.selected_unit_ids.symmetric_difference(selected_ids)
        elif modifiers & arcade.key.MOD_SHIFT:
            toggled = self.selected_unit_ids.union(selected_ids)
        else:
            toggled = selected_ids

        if not toggled:
            self.clear_selection()
            return False

        previous_primary = self.selected_unit_id
        self.selected_unit_ids = toggled
        if previous_primary in toggled:
            self.selected_unit_id = previous_primary
        else:
            self.selected_unit_id = min(toggled)
        self._deselect_on_release_id = None
        return True

    def has_selection(self) -> bool:
        return bool(self.selected_unit_ids)

    def move_selected_units_to_screen_pos(self, x: float, y: float) -> bool:
        self.reconcile_selection()
        if not self.selected_unit_ids:
            return False

        target_region_id = self._map_renderer.get_region_id_at_screen_pos(x, y)
        if target_region_id <= 0:
            return False

        target_geo = self._map_renderer.get_geo_at_screen_pos(x, y)
        if target_geo is None:
            return False

        return self.move_units_to_target(
            self.selected_unit_ids,
            target_region_id,
            target_geo.latitude,
            target_geo.longitude,
        )

    def move_units_to_target(
        self,
        unit_ids: set[str],
        target_region_id: int,
        target_latitude: float,
        target_longitude: float,
    ) -> bool:
        if self._on_move_requested is not None:
            result = self._on_move_requested(unit_ids, target_region_id, target_latitude, target_longitude)
            return result is not False
        for unit_id in sorted(unit_ids):
            self._net.send_action(
                ActionMoveUnit(
                    player_id=self._net.player_id,
                    unit_id=unit_id,
                    target_region_id=target_region_id,
                    target_latitude=target_latitude,
                    target_longitude=target_longitude,
                )
            )
        return bool(unit_ids)

    def attack_selected_units(self, defender_unit_id: str) -> bool:
        self.reconcile_selection()
        defender = self._unit_renderer.get_unit(defender_unit_id)
        if defender is None or not self.selected_unit_ids:
            return False

        attackers = [
            self._unit_renderer.get_unit(unit_id)
            for unit_id in sorted(self.selected_unit_ids)
        ]
        valid_attackers = [
            unit for unit in attackers
            if unit is not None and unit.unit_id != defender.unit_id and unit.owner != defender.owner
        ]
        if not valid_attackers:
            return False

        for attacker in valid_attackers:
            self._net.send_action(ActionAttackUnit(
                player_id=self._net.player_id,
                attacker_unit_id=attacker.unit_id,
                defender_unit_id=defender.unit_id,
            ))
        return True

    def set_selected_units_readiness(self, target_status: str) -> bool:
        """Queue a posture command for each selected unit."""
        self.reconcile_selection()
        if not self.selected_unit_ids:
            return False
        for unit_id in sorted(self.selected_unit_ids):
            self._net.send_action(ActionSetUnitReadiness(
                player_id=self._net.player_id,
                unit_id=unit_id,
                target_status=target_status,
            ))
        return True

    def _unit_intersects_rect(
        self,
        unit: ProjectedUnit,
        left: float,
        right: float,
        bottom: float,
        top: float,
    ) -> bool:
        half_w = unit.width * 0.5
        half_h = unit.height * 0.5
        unit_left = unit.screen_x - half_w
        unit_right = unit.screen_x + half_w
        unit_bottom = unit.screen_y - half_h
        unit_top = unit.screen_y + half_h
        return not (
            unit_right < left
            or unit_left > right
            or unit_top < bottom
            or unit_bottom > top
        )
