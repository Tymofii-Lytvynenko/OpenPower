import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.client.ui.layouts.base_layout import BaseLayout


class TestBaseLayout(unittest.TestCase):
    def setUp(self):
        self.net_client = MagicMock()
        self.viewport_ctrl = MagicMock()
        self.viewport_ctrl.map_modes = {
            "political": SimpleNamespace(name="Political"),
            "economy": SimpleNamespace(name="Economy"),
        }
        self.viewport_ctrl.current_mode_key = "political"

        with (
            patch("src.client.ui.layouts.base_layout.UIComposer") as composer_cls,
            patch("src.client.ui.layouts.base_layout.RegionInspectorPanel") as reg_cls,
            patch("src.client.ui.layouts.base_layout.DataInspectorPanel") as data_cls,
        ):
            self.composer = composer_cls.return_value
            self.reg_panel = reg_cls.return_value
            self.data_panel = data_cls.return_value
            self.layout = BaseLayout(self.net_client, self.viewport_ctrl)

    def test_initial_state_and_panel_helpers(self):
        self.assertFalse(self.layout.is_panel_visible("INSPECTOR"))
        self.assertFalse(self.layout.is_panel_visible("DATA_INSPECTOR"))
        self.assertFalse(self.layout.is_panel_visible("MISSING"))
        self.assertIsNone(self.layout._menu_target_id)
        self.assertFalse(self.layout._queued_popup_open)

        custom_panel = MagicMock()
        self.layout.register_panel("CUSTOM", custom_panel, visible=True, group="hud")
        self.assertTrue(self.layout.is_panel_visible("CUSTOM"))
        self.assertEqual(self.layout.panels["CUSTOM"]["group"], "hud")

        self.layout.toggle_panel("CUSTOM")
        self.assertFalse(self.layout.is_panel_visible("CUSTOM"))
        self.layout.toggle_panel("MISSING")

    def test_render_panels_dispatch_and_auto_close(self):
        stay_open = MagicMock()
        stay_open.render.return_value = True
        auto_close = MagicMock()
        auto_close.render.return_value = False
        hidden = MagicMock()

        self.layout.register_panel("STAY", stay_open, visible=True)
        self.layout.register_panel("CLOSE", auto_close, visible=True)
        self.layout.register_panel("HIDDEN", hidden, visible=False)

        self.layout._render_panels("STATE", zoom=2.0)

        stay_open.render.assert_called_once_with("STATE", zoom=2.0)
        auto_close.render.assert_called_once_with("STATE", zoom=2.0)
        hidden.render.assert_not_called()
        self.assertTrue(self.layout.is_panel_visible("STAY"))
        self.assertFalse(self.layout.is_panel_visible("CLOSE"))

    def test_deferred_popup_lifecycle(self):
        self.layout.show_context_menu(42)
        self.assertEqual(self.layout._menu_target_id, 42)
        self.assertTrue(self.layout._queued_popup_open)
        self.composer.open_popup.assert_not_called()

        self.composer.begin_popup.return_value = False
        self.layout._render_context_menu()

        self.composer.open_popup.assert_called_once_with("global_map_context")
        self.assertFalse(self.layout._queued_popup_open)
        self.composer.end_popup.assert_not_called()

    def test_context_menu_target_and_close_all_actions(self):
        self.layout.show_context_menu(7)
        self.composer.begin_popup.return_value = True
        self.composer.begin_menu.return_value = False
        self.composer.draw_menu_item.side_effect = lambda label, *_args: (
            label in {"View Details", "Center Camera", "Close All Panels"}
        )

        with patch("src.client.ui.layouts.base_layout.imgui") as mock_imgui:
            self.layout._render_context_menu()

        mock_imgui.text_disabled.assert_called_once_with("Target: Region #7")
        self.viewport_ctrl.select_region_by_id.assert_called_once_with(7)
        self.viewport_ctrl.focus_on_region.assert_called_once_with(7)
        self.assertFalse(self.layout.is_panel_visible("INSPECTOR"))
        self.composer.end_popup.assert_called_once()

    def test_context_menu_map_modes_and_tools_without_target(self):
        self.layout.map_mode = "political"
        self.composer.begin_popup.return_value = True
        self.composer.begin_menu.return_value = True
        self.composer.draw_menu_item.side_effect = lambda label, *_args: (
            label == "Physical (Terrain)"
        )

        with patch("src.client.ui.layouts.base_layout.imgui") as mock_imgui:
            mock_imgui.menu_item.return_value = (True, False)
            self.layout._render_context_menu()

        mock_imgui.text_disabled.assert_not_called()
        self.viewport_ctrl.set_map_mode.assert_any_call("political")
        self.viewport_ctrl.set_map_mode.assert_any_call("economy")
        self.assertEqual(self.layout.map_mode, "political")
        self.assertTrue(self.layout.is_panel_visible("DATA_INSPECTOR"))
        self.assertEqual(self.composer.end_menu.call_count, 2)

    def test_focus_and_fps_counter(self):
        self.layout._on_focus_region(99, 12.5, 34.5)
        self.viewport_ctrl.focus_on_region.assert_called_once_with(99)

        with patch("src.client.ui.layouts.base_layout.imgui") as mock_imgui:
            mock_imgui.WindowFlags_.no_decoration = 1
            mock_imgui.WindowFlags_.no_inputs = 2
            mock_imgui.WindowFlags_.no_move = 4
            mock_imgui.WindowFlags_.no_background = 8
            mock_imgui.WindowFlags_.always_auto_resize = 16
            mock_imgui.begin.return_value = True

            self.layout._render_fps_counter(59.6)

            mock_imgui.set_next_window_pos.assert_called_once_with((10, 10))
            mock_imgui.begin.assert_called_once_with("##FPS_Overlay", True, 31)
            mock_imgui.text_colored.assert_called_once_with((1.0, 1.0, 1.0, 1.0), "60")
            mock_imgui.end.assert_called_once()
