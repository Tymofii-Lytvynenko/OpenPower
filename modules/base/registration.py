from modules.base.schema import BASE_TABLE_SCHEMAS
from modules.base.systems.demographics.migration_system import MigrationSystem
from modules.base.systems.demographics.population_system import PopulationSystem
from modules.base.systems.economy.budget_system import BudgetSystem
from modules.base.systems.economy.diplomatic_aid_system import DiplomaticAidSystem
from modules.base.systems.economy.economic_health_system import EconomicHealthSystem
from modules.base.systems.economy.internal_economy_system import InternalEconomySystem
from modules.base.systems.economy.trade_system import TradeSystem
from modules.base.systems.military.battle_strategy_system import BattleStrategySystem
from modules.base.systems.military.capability_system import MilitaryCapabilitySystem
from modules.base.systems.military.combat_system import CombatSystem
from modules.base.systems.military.covert_operations_system import (
    CovertOperationsSystem,
)
from modules.base.systems.military.foreign_order_system import ForeignOrderSystem
from modules.base.systems.military.military_system import MilitarySystem
from modules.base.systems.military.research_program_system import ResearchProgramSystem
from modules.base.systems.military.strategic_warfare_system import (
    StrategicWarfareSystem,
)
from modules.base.systems.politics.identity_policy_system import IdentityPolicySystem
from modules.base.systems.politics.political_lifecycle_system import (
    PoliticalLifecycleSystem,
)
from modules.base.systems.politics.politics_system import PoliticsSystem
from modules.base.systems.world.advanced_diplomacy_system import AdvancedDiplomacySystem
from modules.base.systems.world.advisor_recommendation_system import (
    AdvisorRecommendationSystem,
)
from modules.base.systems.world.advisor_settings_system import AdvisorSettingsSystem
from modules.base.systems.world.ai import (
    BattleStrategyPolicy,
    BudgetPolicy,
    BudgetSurvivalPolicy,
    CovertOperationsPolicy,
    DiplomacyPolicy,
    EconomicPolicy,
    InfrastructurePolicy,
    MigrationPolicy,
    MilitaryOperationsPolicy,
    MilitaryROIPolicy,
    MilitaryTrainingPolicy,
    PoliticalCrisisPolicy,
    PoliticalElectionPolicy,
    PoliticalLawPolicy,
    ProcurementPolicy,
    StrategicWarfarePolicy,
    WarPolicy,
)
from modules.base.systems.world.ai_system import AISystem
from modules.base.systems.world.bilateral_trade_system import BilateralTradeSystem
from modules.base.systems.world.bootstrap_system import BootstrapSystem
from modules.base.systems.world.campaign_system import (
    CampaignSetupSystem,
    CampaignSystem,
)
from modules.base.systems.world.diplomatic_balance_system import DiplomaticBalanceSystem
from modules.base.systems.world.history_system import (
    HistoryStartSeedSystem,
    HistorySystem,
)
from modules.base.systems.world.infrastructure_system import InfrastructureSystem
from modules.base.systems.world.random_events_system import RandomEventsSystem
from modules.base.systems.world.recognition_system import RecognitionSystem
from modules.base.systems.world.territory_system import TerritorySystem
from modules.base.systems.world.time_system import TimeSystem
from modules.base.systems.world.treaty_diplomacy import DiplomacySystem
from src.core.modifiers import ModifierPipeline
from src.shared.capabilities import CapabilityProvider, CapabilitySpec
from src.shared.mod_api import feature, mod
from src.shared.schema import TableSchema

BASE_MODIFIER_PIPELINE_CAPABILITY = CapabilitySpec(
    id="base.economy.modifier_pipeline",
    contract=ModifierPipeline,
    semantics="exclusive",
    description="Authoritative vectorized Polars modifier pipeline for base economic calculations.",
)

_FEATURE_SCHEMA_PREFIXES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("base.demographics", ("migration_",)),
    (
        "base.politics",
        (
            "country_election_results",
            "country_governments",
            "country_identity_",
            "country_laws",
            "country_party_roster_",
            "government_form_rules",
            "law_transitions",
            "political_",
        ),
    ),
    (
        "base.diplomacy",
        (
            "aggressive_expansion_",
            "annexation_claims",
            "coalition_pacts",
            "diplomatic_trade_deals",
            "peace_deals",
            "pending_treaties",
            "recognition_",
            "regional_recognition_status",
            "sphere_delegations",
            "treaty_effects",
        ),
    ),
    (
        "base.economy",
        (
            "debt_",
            "diplomatic_aid_transfers",
            "economic_",
            "regional_production",
            "seller_acceptance_profiles",
        ),
    ),
    ("base.infrastructure", ("infrastructure_", "regional_infrastructure")),
    (
        "base.military",
        (
            "battle_",
            "battles",
            "covert_",
            "demilitarization_limits",
            "foreign_unit_orders",
            "missile_defense_layers",
            "naval_blockades",
            "occupations",
            "production_orders",
            "research_tracks",
            "strategic_",
            "unit_",
            "war_exhaustion_states",
        ),
    ),
    ("base.ai", ("advisor_recommendations",)),
)


def _owner_feature_for_schema(table_name: str) -> str:
    for feature_id, prefixes in _FEATURE_SCHEMA_PREFIXES:
        if any(table_name == p or table_name.startswith(p) for p in prefixes):
            return feature_id
    return "base.world"


def _schemas_for_feature(feature_id: str) -> tuple[TableSchema, ...]:
    return tuple(
        schema
        for schema in BASE_TABLE_SCHEMAS
        if _owner_feature_for_schema(schema.name) == feature_id
    )


BASE_WORLD_FEATURE = feature(
    TimeSystem,
    BootstrapSystem,
    CampaignSetupSystem,
    CampaignSystem,
    AdvisorRecommendationSystem,
    AdvisorSettingsSystem,
    HistoryStartSeedSystem,
    HistorySystem,
    TerritorySystem,
    RandomEventsSystem,
    schemas=_schemas_for_feature("base.world"),
    feature_id="base.world",
)

BASE_DEMOGRAPHICS_FEATURE = feature(
    PopulationSystem,
    MigrationSystem,
    schemas=_schemas_for_feature("base.demographics"),
    feature_id="base.demographics",
    dependencies=("base.world",),
    ai_policies=(MigrationPolicy(),),
)

BASE_POLITICS_FEATURE = feature(
    IdentityPolicySystem,
    PoliticsSystem,
    PoliticalLifecycleSystem,
    schemas=_schemas_for_feature("base.politics"),
    feature_id="base.politics",
    dependencies=("base.world", "base.demographics"),
    ai_policies=(
        PoliticalLawPolicy(),
        PoliticalElectionPolicy(),
        PoliticalCrisisPolicy(),
    ),
)

BASE_DIPLOMACY_FEATURE = feature(
    AdvancedDiplomacySystem,
    DiplomacySystem,
    DiplomaticBalanceSystem,
    RecognitionSystem,
    schemas=_schemas_for_feature("base.diplomacy"),
    feature_id="base.diplomacy",
    dependencies=("base.world", "base.politics"),
    ai_policies=(DiplomacyPolicy(),),
)

BASE_ECONOMY_FEATURE = feature(
    BilateralTradeSystem,
    TradeSystem,
    ForeignOrderSystem,
    InternalEconomySystem,
    BudgetSystem,
    EconomicHealthSystem,
    DiplomaticAidSystem,
    schemas=_schemas_for_feature("base.economy"),
    feature_id="base.economy",
    dependencies=("base.world", "base.demographics", "base.diplomacy"),
    capability_specs=(BASE_MODIFIER_PIPELINE_CAPABILITY,),
    capability_providers=(
        CapabilityProvider(
            capability_id="base.economy.modifier_pipeline",
            implementation=ModifierPipeline(),
            provider_id="base.default_modifier_pipeline",
        ),
    ),
    ai_policies=(
        BudgetPolicy(),
        BudgetSurvivalPolicy(),
        EconomicPolicy(),
    ),
)

BASE_INFRASTRUCTURE_FEATURE = feature(
    InfrastructureSystem,
    schemas=_schemas_for_feature("base.infrastructure"),
    feature_id="base.infrastructure",
    dependencies=("base.world", "base.economy"),
    ai_policies=(InfrastructurePolicy(),),
)

BASE_MILITARY_FEATURE = feature(
    MilitarySystem,
    BattleStrategySystem,
    MilitaryCapabilitySystem,
    ResearchProgramSystem,
    CombatSystem,
    CovertOperationsSystem,
    StrategicWarfareSystem,
    schemas=_schemas_for_feature("base.military"),
    feature_id="base.military",
    dependencies=("base.world", "base.diplomacy", "base.economy"),
    ai_policies=(
        BattleStrategyPolicy(),
        CovertOperationsPolicy(),
        ProcurementPolicy(),
        MilitaryTrainingPolicy(),
        MilitaryROIPolicy(),
        MilitaryOperationsPolicy(),
        WarPolicy(),
        StrategicWarfarePolicy(),
    ),
)

BASE_AI_FEATURE = feature(
    lambda: AISystem(policies=()),
    schemas=_schemas_for_feature("base.ai"),
    feature_id="base.ai",
    dependencies=(
        "base.world",
        "base.demographics",
        "base.politics",
        "base.diplomacy",
        "base.economy",
        "base.military",
        "base.infrastructure",
    ),
)

BASE_FEATURES = (
    BASE_WORLD_FEATURE,
    BASE_DEMOGRAPHICS_FEATURE,
    BASE_POLITICS_FEATURE,
    BASE_DIPLOMACY_FEATURE,
    BASE_ECONOMY_FEATURE,
    BASE_INFRASTRUCTURE_FEATURE,
    BASE_MILITARY_FEATURE,
    BASE_AI_FEATURE,
)


def contribute():
    return mod(features=BASE_FEATURES)
