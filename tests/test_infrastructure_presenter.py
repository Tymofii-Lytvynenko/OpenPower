from __future__ import annotations

import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import polars as pl
from modules.base.client_presentation import contribute_client_presentation
from modules.base.infrastructure_presenter import InfrastructurePresenter
from modules.base.region_infrastructure_panel import RegionInfrastructurePanel
from modules.base.schema import ensure_base_tables
from modules.base.systems.world.infrastructure_system import InfrastructureSystem

from src.client.client_state import ClientGameStateView, ClientPresentationState
from src.client.services.network_client_service import NetworkClient
from src.client.ui.components.hud.panel_manager import PanelManager
from src.client.ui.core.panel_context import PanelRenderContext
from src.client.ui.module_ui import ModuleUI
from src.modding.client_extensions import load_client_presentation
from src.shared.actions import ActionInvestRegionalInfrastructure
from src.shared.config import GameConfig
from src.shared.ui_sdk import UI_PLAN, Resources, UIPlan
from tests.test_regional_infrastructure_fixtures import build_infrastructure_state


class InfrastructurePresenterTest(unittest.TestCase):
    def test_region_summary_cache_hits_and_evicts_oldest_entry(self):
        presenter = InfrastructurePresenter()
        state = SimpleNamespace(tables={})

        first = presenter.build_region_summary(state, 1)
        self.assertIs(presenter.build_region_summary(state, 1), first)

        for region_id in range(2, 66):
            presenter.build_region_summary(state, region_id)

        self.assertEqual(len(presenter._region_cache), 64)

    def test_lookup_helpers_and_ratio_handle_missing_or_non_finite_data(self):
        self.assertEqual(InfrastructurePresenter._find_row(None, "id", 1), {})
        self.assertEqual(
            InfrastructurePresenter._find_row(pl.DataFrame({"name": ["AAA"]}), "id", 1),
            {},
        )
        self.assertEqual(InfrastructurePresenter._rows_for_region(None, 1), [])
        self.assertEqual(
            InfrastructurePresenter._rows_for_region(pl.DataFrame({"region": [1]}), 1),
            [],
        )
        self.assertEqual(InfrastructurePresenter._ratio(float("nan"), 0.4), 0.4)

    def test_selected_region_panel_is_registered_in_the_existing_hud(self):
        extension = contribute_client_presentation().ui
        plan = UIPlan((("base", Resources(Path.cwd()), extension),))
        manager = PanelManager()
        ModuleUI(plan, manager, Mock())
        specs = manager.get_entries()

        panel_spec = next(spec for spec in specs if spec.id == "REGIONAL_INFRASTRUCTURE")

        self.assertEqual(panel_spec.title, "Regional Infrastructure")
        self.assertIsInstance(panel_spec.instance.panel, RegionInfrastructurePanel)

    def test_region_and_country_summaries_are_read_only_and_explain_current_state(self):
        state = build_infrastructure_state()
        ensure_base_tables(state)
        InfrastructureSystem().update(state, 0.0)
        before_revisions = dict(state.table_revisions)
        before_tables = {name: frame.clone() for name, frame in state.tables.items()}

        presenter = InfrastructurePresenter()
        region = presenter.build_region_summary(state, 101)
        country = presenter.build_country_summary(state, "USA")

        self.assertEqual(region.region_id, 101)
        self.assertEqual(region.owner, "USA")
        self.assertEqual({row.category for row in region.categories}, {"transport", "utilities", "industrial", "telecom"})
        self.assertTrue(all(row.maintenance_need >= 0.0 for row in region.categories))
        self.assertAlmostEqual(dict(region.downstream_effects)["transport_access"], 0.36)
        self.assertGreaterEqual(country.transport_access, 0.0)
        self.assertIsNotNone(country.weakest_region_id)
        self.assertEqual(dict(state.table_revisions), before_revisions)
        for name, frame in before_tables.items():
            self.assertEqual(state.get_table(name).to_dicts(), frame.to_dicts())

    def test_loaded_panel_sends_one_intent_from_a_read_only_snapshot(self):
        root = Path(__file__).resolve().parents[1]
        config = GameConfig(root, requested_mods=["base"])
        presentation = load_client_presentation(config)
        state = build_infrastructure_state()
        ensure_base_tables(state)
        InfrastructureSystem().update(state, 0.0)
        view = ClientGameStateView(state, presentation, ClientPresentationState())
        session = Mock()
        net = NetworkClient(session)
        widgets = Mock()
        widgets.window.return_value = nullcontext(True)
        widgets.small_button.side_effect = lambda label: label.endswith("##transport")
        manager = PanelManager()
        ModuleUI(presentation[UI_PLAN], manager, net, widgets)
        manager.set_visible("REGIONAL_INFRASTRUCTURE", True)
        before = dict(state.table_revisions)
        manager.render_all(view, PanelRenderContext("USA", True, 101))
        session.receive_action.assert_called_once()
        action = session.receive_action.call_args.args[0]
        self.assertIsInstance(action, ActionInvestRegionalInfrastructure)
        self.assertEqual((action.player_id, action.country_tag, action.region_id, action.category),
                         (net.player_id, "USA", 101, "transport"))
        self.assertEqual(before, state.table_revisions)
        self.assertFalse(state.current_actions)

    def test_summary_reports_active_investment_progress_and_reason(self):
        state = build_infrastructure_state()
        ensure_base_tables(state)
        system = InfrastructureSystem()
        system.update(state, 0.0)
        state.current_actions = [
            ActionInvestRegionalInfrastructure("player-1", "USA", 101, "transport", 0.6)
        ]
        system.update(state, 0.0)

        summary = InfrastructurePresenter().build_region_summary(state, 101)
        transport = next(row for row in summary.categories if row.category == "transport")

        self.assertEqual(transport.project_status, "in_progress")
        self.assertEqual(transport.project_progress, 0.0)
        self.assertGreater(transport.maintenance_need, 0.0)
        self.assertEqual(transport.last_source_type, "legacy")


if __name__ == "__main__":
    unittest.main()
