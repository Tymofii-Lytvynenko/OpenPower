from contextlib import contextmanager
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import polars as pl

from src.client.ui.panels.politics import treaties_live
from src.client.ui.panels.politics.presenter import PoliticsPresenter


class TreatySnapshotProjectionTests(unittest.TestCase):
    def _build_snapshot(self) -> SimpleNamespace:
        return SimpleNamespace(
            tables={
                "countries_treaties": pl.DataFrame(
                    [
                        {
                            "id": "treaty-1",
                            "name": "North Trade",
                            "type": "economic_partnership",
                            "status": "active",
                            "members": ["USA", "CAN"],
                            "open_to_new_members": False,
                        },
                        {
                            "id": "treaty-2",
                            "name": "Old Pact",
                            "type": "alliance",
                            "status": "expired",
                            "members": ["USA", "CAN"],
                            "open_to_new_members": False,
                        },
                        {
                            "id": "treaty-3",
                            "name": "Euro Pact",
                            "type": "alliance",
                            "status": "active",
                            "members": ["FRA", "DEU"],
                            "open_to_new_members": False,
                        },
                    ]
                ),
                "pending_treaties": pl.DataFrame([]),
                "treaty_effects": pl.DataFrame(
                    [
                        {
                            "treaty_id": "treaty-1",
                            "detail": "Bilateral relation boost",
                            "value": 35.0,
                        }
                    ]
                ),
            }
        )

    def test_presenter_filters_active_treaties_for_country(self) -> None:
        presenter = PoliticsPresenter()
        state = self._build_snapshot()

        rows = presenter.active_treaties_for_country(state, "USA")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "treaty-1")
        self.assertEqual(rows[0]["name"], "North Trade")
        self.assertEqual(rows[0]["type"], "economic_partnership")
        self.assertEqual(rows[0]["members"], ("USA", "CAN"))
        self.assertEqual(rows[0]["members_count"], 2)

    def test_live_panel_renders_active_treaty_row_and_details_status_and_effects(
        self,
    ) -> None:
        state = self._build_snapshot()
        presenter = PoliticsPresenter()
        active_rows = presenter.active_treaties_for_country(state, "USA")
        panel = treaties_live.LiveTreatiesPanel()

        rendered_texts: list[tuple[str, str | None]] = []
        fake_imgui = MagicMock()
        fake_imgui.begin_table.return_value = True
        fake_imgui.get_io.return_value = SimpleNamespace(
            display_size=SimpleNamespace(x=1280.0, y=720.0)
        )
        fake_imgui.text.side_effect = lambda text, **kwargs: rendered_texts.append(
            (str(text), kwargs.get("test_id"))
        )
        fake_imgui.text_wrapped.side_effect = (
            lambda text, **kwargs: rendered_texts.append(
                (str(text), kwargs.get("test_id"))
            )
        )

        @contextmanager
        def fake_window(*_args, **_kwargs):
            yield True

        class FakeGMLWidgets:
            def __init__(self, _root: str) -> None:
                pass

            def frame(self, _path: str) -> None:
                pass

            def text(self, _path: str, text: str, **kwargs) -> None:
                rendered_texts.append((str(text), kwargs.get("test_id")))

            def text_at(self, _path: str, text: str, **kwargs) -> None:
                rendered_texts.append((str(text), kwargs.get("test_id")))

            def combo_at(self, *_args, **_kwargs) -> None:
                pass

            def button(self, *_args, **_kwargs) -> bool:
                return False

            def listbox_frame(self, *_args, **_kwargs) -> None:
                pass

            def path(self, rel_path: str) -> str:
                return rel_path

            def toggle(self, *_args, **_kwargs) -> bool:
                return False

        with (
            patch.object(treaties_live, "imgui", fake_imgui),
            patch.object(
                treaties_live,
                "_selectable_table_entry",
                side_effect=lambda _label, _selected, test_id, text: (
                    rendered_texts.append((str(text), test_id)) or False
                ),
            ),
            patch.object(treaties_live.WindowManager, "window", fake_window),
            patch.object(treaties_live, "gml_child_frame", fake_window),
            patch.object(treaties_live, "GMLWidgets", FakeGMLWidgets),
            patch.object(treaties_live, "draw_required_tables", return_value=True),
            patch.object(
                treaties_live, "main_pillar_position", return_value=(100.0, 100.0)
            ),
            patch.object(panel, "_render_conditions"),
            patch.object(panel, "_render_details_member_list"),
            patch.object(panel, "_render_eligibility_list"),
            patch.object(panel, "_render_pressure"),
        ):
            panel._render_active_table(active_rows)

            panel._show_details = True
            panel._selected_treaty_id = "treaty-1"
            panel._selected_pending_id = ""
            panel._detail_lifecycle = SimpleNamespace(
                message="",
                last_row=state.tables["countries_treaties"].to_dicts()[0],
            )
            context = SimpleNamespace(
                player_country="USA",
                send_action=MagicMock(),
                net_client=None,
                is_own_country=True,
            )
            panel._render_details_window(state, context)

        self.assertIn(("North Trade", "treaties.active.treaty-1"), rendered_texts)
        self.assertIn(
            ("Economic Partnership", "treaties.active.treaty-1.type"), rendered_texts
        )
        self.assertIn(("2", "treaties.active.treaty-1.members"), rendered_texts)
        self.assertIn(("Active", "treaties.details.status.value"), rendered_texts)
        detail_blobs = [
            text
            for text, test_id in rendered_texts
            if test_id == "treaties.details.description"
        ]
        self.assertEqual(len(detail_blobs), 1)
        self.assertIn("RECORDED EFFECTS", detail_blobs[0])
        self.assertIn("• Bilateral relation boost (35.0)", detail_blobs[0])
