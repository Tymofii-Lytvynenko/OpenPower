from __future__ import annotations

from imgui_bundle import icons_fontawesome_6

from src.client.ui.components.hud.panel_manager import PanelManager, PanelSpec
from src.client.ui.core.theme import GAMETHEME
from src.client.ui.panels.budget_panel import BudgetPanel
from src.client.ui.panels.country_more_info import CountryMoreInfoPanel
from src.client.ui.panels.data_insp_panel import DataInspectorPanel
from src.client.ui.panels.demographics_panel import DemographicsPanel
from src.client.ui.panels.economic_health_panel import EconomicHealthPanel
from src.client.ui.panels.economy_panel import EconomyPanel
from src.client.ui.panels.migration_panel import MigrationPanel
from src.client.ui.panels.military.battle_overview_panel import BattleOverviewPanel
from src.client.ui.panels.military.covert_ops_panel import CovertOpsPanel
from src.client.ui.panels.military.design_selection import UnitDesignSelection
from src.client.ui.panels.military.strategic_warfare_panel import StrategicWarfarePanel
from src.client.ui.panels.military.unit_design_panel import UnitDesignPanel
from src.client.ui.panels.military.unit_list_panel import UnitListPanel
from src.client.ui.panels.military.unit_market_panel import UnitMarketPanel
from src.client.ui.panels.military.unit_production_panel import UnitProductionPanel
from src.client.ui.panels.military.unit_research_panel import UnitResearchPanel
from src.client.ui.panels.military.unit_reserves_panel import UnitReservesPanel
from src.client.ui.panels.military.war_list_panel import WarListPanel
from src.client.ui.panels.military_panel import MilitaryPanel
from src.client.ui.panels.politics.constitutional_form_panel import (
    ConstitutionalFormPanel,
)
from src.client.ui.panels.politics.internal_laws_panel import InternalLawsPanel
from src.client.ui.panels.politics.political_overview_panel import (
    PoliticalOverviewPanel,
)
from src.client.ui.panels.politics.relations_panel import RelationsPanel
from src.client.ui.panels.politics.treaties_panel import TreatiesPanel
from src.client.ui.panels.politics.treaty_editor_panel import TreatyEditorPanel
from src.client.ui.panels.politics_panel import PoliticsPanel
from src.client.ui.panels.region_infrastructure_panel import RegionInfrastructurePanel
from src.client.ui.panels.region_inspector import RegionInspectorPanel
from src.client.ui.panels.resources_panel import ResourcesPanel
from src.client.ui.panels.service.advisor_settings_panel import AdvisorSettingsPanel
from src.client.ui.panels.service.console_panel import ConsolePanel
from src.client.ui.panels.service.history_panel import HistoryPanel
from src.client.ui.panels.service.mail_inbox_state import MailInboxState
from src.client.ui.panels.service.mail_panel import MailPanel
from src.client.ui.panels.service.news_panel import NewsPanel
from src.client.ui.panels.service.objectives_panel import ObjectivesPanel
from src.client.ui.panels.service.settings_panel import SettingsPanel
from src.client.ui.panels.service.tooltip_help_panel import TooltipHelpPanel
from src.client.ui.panels.trade_panel import TradePanel


def build_game_panel_specs(panel_manager: PanelManager, settings_service=None, window=None,
                           open_dispatch_cb=None, open_unit_train_cb=None,
                           open_battle_cb=None, mail_inbox_state=None,
                           close_mail_cb=None, open_tutorial_cb=None) -> list[PanelSpec]:
    """Builds the declarative panel registry for the in-game HUD."""

    unit_design_selection = UnitDesignSelection()

    def open_panel(panel_id: str) -> None:
        panel_manager.set_visible(panel_id, True)

    def open_all_unit_designs() -> None:
        unit_design_selection.clear()
        open_panel("UNIT_DESIGN")

    def open_selected_unit_design(design_id: str) -> None:
        unit_design_selection.select(design_id)
        open_panel("UNIT_DESIGN")

    def open_treaty(treaty_id: str) -> None:
        for entry in panel_manager.get_entries():
            if entry.id == "TREATIES":
                entry.instance.request_treaty(treaty_id)
                open_panel("TREATIES")
                return

    return [
        PanelSpec(
            id="POL",
            title="Politics",
            category="politics",
            factory=lambda: PoliticsPanel(
                open_constitution_cb=lambda: open_panel("CONSTITUTIONAL_FORM"),
                open_laws_cb=lambda: open_panel("INTERNAL_LAWS"),
                open_treaties_cb=lambda: open_panel("TREATIES"),
            ),
            icon=icons_fontawesome_6.ICON_FA_BUILDING_COLUMNS,
            color=GAMETHEME.colors.politics,
        ),
        PanelSpec(
            id="MIL",
            title="Military",
            category="military",
            factory=lambda: MilitaryPanel(
                open_unit_list_cb=lambda: open_panel("UNIT_LIST"),
                open_reserves_cb=lambda: open_panel("UNIT_RESERVES"),
                open_production_cb=lambda: open_panel("UNIT_PRODUCTION"),
                open_research_cb=lambda: open_panel("UNIT_RESEARCH"),
                open_design_cb=open_all_unit_designs,
                open_market_cb=lambda: open_panel("UNIT_MARKET"),
                open_covert_cb=lambda: open_panel("COVERT_OPS"),
                open_wars_cb=lambda: open_panel("WAR_LIST"),
                open_battle_cb=lambda: open_panel("BATTLE_OVERVIEW"),
                open_strategic_cb=lambda: open_panel("STRATEGIC_WARFARE"),
            ),
            icon=icons_fontawesome_6.ICON_FA_PERSON_MILITARY_RIFLE,
            color=GAMETHEME.colors.military,
        ),
        PanelSpec(
            id="ECO",
            title="Economy",
            category="economy",
            factory=lambda: EconomyPanel(
                toggle_resources_cb=lambda: open_panel("RESOURCES"),
                toggle_budget_cb=lambda: open_panel("BUDGET"),
                toggle_health_cb=lambda: open_panel("ECONOMIC_HEALTH"),
                toggle_trade_cb=lambda: open_panel("TRADE"),
            ),
            icon=icons_fontawesome_6.ICON_FA_SACK_DOLLAR,
            color=GAMETHEME.colors.economy,
        ),
        PanelSpec(
            id="DEM",
            title="Demographics",
            category="society",
            # Keep navigation in the HUD manager while the panel remains presentation-only.
            factory=lambda: DemographicsPanel(
                open_migration_policy_cb=lambda: open_panel("MIGRATION"),
                open_social_programs_cb=lambda: open_panel("BUDGET"),
            ),
            icon=icons_fontawesome_6.ICON_FA_PEOPLE_GROUP,
            color=GAMETHEME.colors.demographics,
        ),
        PanelSpec(
            id="MIGRATION",
            title="Migration",
            category="society",
            factory=MigrationPanel,
            show_in_toggle_bar=False,
            icon=icons_fontawesome_6.ICON_FA_PEOPLE_GROUP,
            color=GAMETHEME.colors.demographics,
        ),
        PanelSpec(
            id="REGIONAL_INFRASTRUCTURE",
            title="Regional Infrastructure",
            category="economy",
            factory=RegionInfrastructurePanel,
            show_in_toggle_bar=False,
            icon=icons_fontawesome_6.ICON_FA_ROAD,
            color=GAMETHEME.colors.economy,
        ),
        PanelSpec(
            id="POLITICAL_OVERVIEW",
            title="Political Overview",
            category="politics",
            factory=PoliticalOverviewPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="CONSTITUTIONAL_FORM",
            title="Constitutional Form",
            category="politics",
            factory=ConstitutionalFormPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="INTERNAL_LAWS",
            title="Internal Laws",
            category="politics",
            factory=lambda: InternalLawsPanel(
                open_politics_cb=lambda: open_panel("POLITICAL_OVERVIEW"),
                open_migration_cb=lambda: open_panel("MIGRATION"),
            ),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="TREATIES",
            title="Treaties",
            category="politics",
            factory=lambda: TreatiesPanel(open_editor_cb=lambda: open_panel("NEW_TREATY")),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="RELATIONS",
            title="Relations",
            category="politics",
            factory=RelationsPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="NEW_TREATY",
            title="New Treaty",
            category="politics",
            factory=TreatyEditorPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="UNIT_LIST",
            title="Unit List",
            category="military",
            factory=lambda: UnitListPanel(open_design_cb=open_selected_unit_design,
                open_train_cb=open_unit_train_cb),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="UNIT_RESERVES",
            title="Undeployed Troops",
            category="military",
            factory=lambda: UnitReservesPanel(open_train_cb=open_unit_train_cb),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="UNIT_PRODUCTION",
            title="Unit Production",
            category="military",
            factory=lambda: UnitProductionPanel(open_design_cb=open_selected_unit_design),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="UNIT_RESEARCH",
            title="Unit Research",
            category="military",
            factory=UnitResearchPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="UNIT_DESIGN",
            title="Unit Design",
            category="military",
            factory=lambda: UnitDesignPanel(unit_design_selection),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="UNIT_MARKET",
            title="Unit Market",
            category="military",
            factory=UnitMarketPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="COVERT_OPS",
            title="Covert Ops",
            category="military",
            factory=CovertOpsPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="WAR_LIST",
            title="War List",
            category="military",
            factory=WarListPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="BATTLE_OVERVIEW",
            title="Battle Overview",
            category="military",
            factory=lambda: BattleOverviewPanel(open_battle_cb),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="STRATEGIC_WARFARE",
            title="Strategic Warfare",
            category="military",
            factory=StrategicWarfarePanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="INSPECTOR",
            title="Inspector",
            category="tools",
            factory=RegionInspectorPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="COUNTRY_MORE_INFO",
            title="Country More Info",
            category="tools",
            factory=lambda: CountryMoreInfoPanel(
                lambda: getattr(getattr(window, "session", None), "map_data", None)
            ),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="DATA_INSPECTOR",
            title="Data Inspector",
            category="tools",
            factory=DataInspectorPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="RESOURCES",
            title="Resources",
            category="economy",
            factory=ResourcesPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="BUDGET",
            title="Budget",
            category="economy",
            factory=lambda: BudgetPanel(
                open_economic_health_cb=lambda: open_panel("ECONOMIC_HEALTH"),
                open_resources_cb=lambda: open_panel("RESOURCES"),
                open_treaties_cb=lambda: open_panel("TREATIES"),
                open_covert_ops_cb=lambda: open_panel("COVERT_OPS"),
                open_unit_list_cb=lambda: open_panel("UNIT_LIST"),
            ),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="ECONOMIC_HEALTH",
            title="Economic Health",
            category="economy",
            factory=EconomicHealthPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="TRADE",
            title="Trade",
            category="economy",
            factory=TradePanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="MAIL",
            title="Mail",
            category="service",
            factory=lambda: MailPanel(
                open_treaty_cb=open_treaty,
                open_dispatch_cb=open_dispatch_cb,
                mail_inbox_state=mail_inbox_state or MailInboxState(),
                close_mail_cb=close_mail_cb,
            ),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="NEWS_LOG",
            title="Event Feed",
            category="service",
            factory=NewsPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="HISTORY",
            title="History & Analytics",
            category="service",
            factory=HistoryPanel,
            show_in_toggle_bar=False,
            icon=icons_fontawesome_6.ICON_FA_CHART_LINE,
            color=GAMETHEME.colors.info,
        ),
        PanelSpec(
            id="OBJECTIVES",
            title="Objectives",
            category="service",
            factory=ObjectivesPanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="ADVISOR_SETTINGS",
            title="Advisor Settings",
            category="service",
            factory=lambda: AdvisorSettingsPanel(settings_service),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="CONSOLE",
            title="Console",
            category="service",
            factory=ConsolePanel,
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="TOOLTIP_HELP",
            title="Tooltip Help",
            category="service",
            hotkey="F1",
            factory=lambda: TooltipHelpPanel(open_tutorial_cb),
            show_in_toggle_bar=False,
        ),
        PanelSpec(
            id="SETTINGS",
            title="Settings",
            category="service",
            factory=lambda: SettingsPanel(settings_service, window),
            show_in_toggle_bar=False,
        ),
    ]
