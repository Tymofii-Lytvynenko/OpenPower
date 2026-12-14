from __future__ import annotations

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from src.client.ui.components.shared.freeplay_setup_window import FreeplaySetupWindow


class _FakeImgui:
    def __init__(
        self,
        *,
        combo_result: tuple[bool, int] = (False, 0),
        clicked_buttons: set[str] | None = None,
    ) -> None:
        self._combo_result = combo_result
        self._clicked_buttons = clicked_buttons or set()
        self.disabled_stack: list[bool] = []
        self.texts: list[str] = []
        self.combo_calls: list[tuple[str, int, list[str], str | None]] = []

    def text_wrapped(self, text: str) -> None:
        self.texts.append(text)

    def text(self, text: str) -> None:
        self.texts.append(text)

    def set_next_item_width(self, _width: float) -> None:
        return None

    def combo(
        self,
        label: str,
        current_index: int,
        items: list[str],
        *,
        test_id: str | None = None,
    ) -> tuple[bool, int]:
        self.combo_calls.append((label, current_index, list(items), test_id))
        return self._combo_result

    def same_line(self) -> None:
        return None

    def separator(self) -> None:
        return None

    def begin_disabled(self, disabled: bool) -> None:
        self.disabled_stack.append(bool(disabled))

    def end_disabled(self) -> None:
        self.disabled_stack.pop()

    def button(self, label: str, *, test_id: str | None = None) -> bool:
        if any(self.disabled_stack):
            return False
        return label in self._clicked_buttons or (
            test_id is not None and test_id in self._clicked_buttons
        )


class TestFreeplaySetupWindow(unittest.TestCase):
    def _render_window(
        self,
        fake_imgui: _FakeImgui,
        *,
        opened: bool = True,
        selected_country_id: str | None = None,
        selected_party_name: str = "",
        party_available: bool = True,
    ) -> dict[str, list[object]]:
        calls: dict[str, list[object]] = {
            "select_country": [],
            "open_profile": [],
            "open_party": [],
            "start": [],
            "open_scenarios": [],
            "cancel": [],
        }

        @contextmanager
        def _fake_window(*_args: object, **_kwargs: object):
            yield opened

        window = FreeplaySetupWindow()
        with (
            patch(
                "src.client.ui.components.shared.freeplay_setup_window.imgui",
                fake_imgui,
            ),
            patch(
                "src.client.ui.components.shared.freeplay_setup_window.WindowManager.window",
                side_effect=_fake_window,
            ),
        ):
            window.render(
                screen_width=1280.0,
                screen_height=720.0,
                country_options=[("USA", "United States"), ("DEU", "Germany")],
                selected_country_id=selected_country_id,
                selected_party_name=selected_party_name,
                party_available=party_available,
                on_select_country=lambda country_id: calls["select_country"].append(
                    country_id
                ),
                on_open_profile=lambda: calls["open_profile"].append(True),
                on_open_party=lambda: calls["open_party"].append(True),
                on_start=lambda: calls["start"].append(True),
                on_open_scenarios=lambda: calls["open_scenarios"].append(True),
                on_cancel=lambda: calls["cancel"].append(True),
            )
        return calls

    def test_closed_window_calls_cancel_only(self) -> None:
        fake_imgui = _FakeImgui()
        calls = self._render_window(fake_imgui, opened=False)

        self.assertEqual(calls["cancel"], [True])
        self.assertEqual(fake_imgui.combo_calls, [])
        self.assertEqual(fake_imgui.disabled_stack, [])

    def test_country_normalization_and_party_fallback(self) -> None:
        fake_imgui = _FakeImgui(combo_result=(True, 2))
        calls = self._render_window(
            fake_imgui,
            selected_country_id=" usa ",
            selected_party_name="",
        )

        self.assertEqual(fake_imgui.combo_calls[0][1], 1)
        self.assertEqual(calls["select_country"], ["DEU"])
        self.assertIn("PARTY: Use the current government", fake_imgui.texts)
        self.assertEqual(fake_imgui.disabled_stack, [])

    def test_country_selection_reset_and_invalid_index(self) -> None:
        for invalid_index in (0, -1, 5):
            fake_imgui = _FakeImgui(combo_result=(True, invalid_index))
            calls = self._render_window(fake_imgui, selected_country_id="USA")
            self.assertEqual(calls["select_country"], [""])

    def test_disabled_start_and_party_respect_disabled_state(self) -> None:
        fake_imgui = _FakeImgui(clicked_buttons={"SELECT PARTY", "START FREEPLAY"})
        calls = self._render_window(
            fake_imgui,
            selected_country_id=None,
            party_available=False,
        )
        self.assertEqual(calls["open_party"], [])
        self.assertEqual(calls["start"], [])
        self.assertEqual(fake_imgui.disabled_stack, [])

        fake_imgui_no_party = _FakeImgui(
            clicked_buttons={"SELECT PARTY", "START FREEPLAY"}
        )
        calls_no_party = self._render_window(
            fake_imgui_no_party,
            selected_country_id="USA",
            selected_party_name="Democratic Party",
            party_available=False,
        )
        self.assertEqual(calls_no_party["open_party"], [])
        self.assertEqual(calls_no_party["start"], [True])
        self.assertIn("PARTY: Democratic Party", fake_imgui_no_party.texts)
        self.assertEqual(fake_imgui_no_party.disabled_stack, [])

    def test_all_buttons_callback_isolation(self) -> None:
        button_to_key = {
            "PROFILE": "open_profile",
            "SELECT PARTY": "open_party",
            "START FREEPLAY": "start",
            "SCENARIOS...": "open_scenarios",
            "CANCEL": "cancel",
        }
        for button_label, expected_key in button_to_key.items():
            fake_imgui = _FakeImgui(clicked_buttons={button_label})
            calls = self._render_window(
                fake_imgui,
                selected_country_id="USA",
                selected_party_name="Democratic Party",
                party_available=True,
            )
            for key, recorded in calls.items():
                if key == expected_key:
                    self.assertEqual(recorded, [True], msg=button_label)
                else:
                    self.assertEqual(recorded, [], msg=f"{button_label} -> {key}")
            self.assertEqual(fake_imgui.disabled_stack, [])
