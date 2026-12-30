from unittest.mock import MagicMock, Mock, patch

import polars as pl

from src.client.ui.components.hud.sphere_metrics import main_bar_sphere_metrics
from src.client.ui.core.template_widgets import TemplateWidgets
from src.client.ui.layouts.template_layout import (
    TemplateLayoutSession,
    TemplateWindowLayout,
    use_template_layout,
)
from tests.test_support.client_presentation import client_state
from tests.test_support.template_layout import component


def test_main_bar_sphere_metrics_use_selected_country_and_native_openpower_state():
    state = client_state(
        tables={
            "countries": pl.DataFrame(
                {
                    "id": ["AAA", "BBB"],
                    "gvt_approval": [73.5, 20.0],
                    "economic_health": [0.62, 0.95],
                }
            ),
            "units": pl.DataFrame(
                {
                    "owner": ["AAA", "AAA", "AAA", "BBB"],
                    "readiness_status": ["ready", "parked", "fortified", "parked"],
                }
            ),
        }
    )

    metrics = main_bar_sphere_metrics(state, "AAA")

    assert metrics["frmMeterPolitic"].value == 73.5
    assert metrics["frmMeterMilitary"].value == 200.0 / 3.0
    assert metrics["frmMeterEconomic"].value == 62.0
    assert metrics["frmMeterPolitic"].label == "Government approval"
    assert metrics["frmMeterMilitary"].label == "Ready or fortified military units"
    assert metrics["frmMeterEconomic"].label == "Economic health"


def test_main_bar_sphere_metrics_clamp_country_values_and_report_empty_force():
    state = client_state(
        tables={
            "countries": pl.DataFrame(
                {"id": ["AAA"], "gvt_approval": [120.0], "economic_health": [-0.5]}
            ),
            "units": pl.DataFrame(
                {"owner": ["BBB"], "readiness_status": ["ready"]}
            ),
        }
    )

    metrics = main_bar_sphere_metrics(state, "AAA")

    assert metrics["frmMeterPolitic"].value == 100.0
    assert metrics["frmMeterMilitary"].value == 0.0
    assert metrics["frmMeterEconomic"].value == 0.0


def test_main_bar_sphere_metrics_handle_missing_country_and_unit_columns():
    state = client_state(
        tables={
            "countries": pl.DataFrame({"country": ["AAA"]}),
            "units": pl.DataFrame({"owner": ["AAA"]}),
        }
    )

    metrics = main_bar_sphere_metrics(state, "AAA")

    assert metrics["frmMeterPolitic"].value is None
    assert metrics["frmMeterMilitary"].value is None
    assert metrics["frmMeterEconomic"].value is None


def test_main_bar_sphere_metrics_hide_non_finite_country_values():
    state = client_state(
        tables={
            "countries": pl.DataFrame(
                {"id": ["AAA"], "gvt_approval": [float("nan")], "economic_health": [float("inf")]}
            ),
            "units": pl.DataFrame(
                {"owner": ["AAA"], "readiness_status": ["ready"]}
            ),
        }
    )

    metrics = main_bar_sphere_metrics(state, "AAA")

    assert metrics["frmMeterPolitic"].value is None
    assert metrics["frmMeterEconomic"].value is None


def test_segmented_meter_draws_nine_child_frames_in_geometry_order():
    # The public Base/Core split does not ship imported legacy layout assets.
    # Exercise the real widget against a small authored fixture, deliberately
    # declaring segments in reverse order to verify spatial ordering.
    root = "Main_Bar"
    meter = f"{root}/frmMeterPolitic"
    layout = TemplateWindowLayout(
        template=root,
        width=140,
        height=60,
        sections=(),
        components=(
            component(root, rect=(0, 0, 140, 60)),
            component(meter, parent=root, kind="meter", rect=(10, 12, 100, 12)),
            *(
                component(
                    f"{meter}/segment{index}",
                    parent=meter,
                    rect=(index * 10, 1, 8, 8),
                )
                for index in reversed(range(9))
            ),
        ),
    )
    session = TemplateLayoutSession(layout, (100.0, 200.0), (140.0, 60.0))
    native = MagicMock()
    native.get_scroll_x.return_value = 0.0
    native.get_scroll_y.return_value = 0.0
    ui = TemplateWidgets(root)
    ui.hitbox = Mock(return_value=False)

    with patch("src.client.ui.core.template_widgets.imgui", native), use_template_layout(session):
        ui.segmented_meter("frmMeterPolitic", 0.5, (1.0, 0.5, 0.2, 1.0), "hud.politic")

    draw = native.get_window_draw_list.return_value
    # Nine backgrounds/borders, four complete fills and one partial fill.
    assert draw.add_rect.call_count == 9
    assert draw.add_rect_filled.call_count == 14
    assert [call.args[0] for call in draw.add_rect.call_args_list] == [
        (110.0 + index * 10.0, 213.0) for index in range(9)
    ]
    assert draw.add_rect.call_args_list[0].args[:2] == ((110.0, 213.0), (118.0, 221.0))
    # Fifth inner segment: half of its 6-pixel interior.
    assert draw.add_rect_filled.call_args_list[9].args[:2] == (
        (151.0, 214.0),
        (154.0, 220.0),
    )
    ui.hitbox.assert_called_once_with("frmMeterPolitic", "hud.politic", tooltip=None)
