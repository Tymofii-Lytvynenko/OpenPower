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

BASE_MODIFIER_PIPELINE_CAPABILITY = CapabilitySpec(
    id="base.economy.modifier_pipeline",
    contract=ModifierPipeline,
    semantics="exclusive",
    description="Authoritative vectorized Polars modifier pipeline for base economic calculations.",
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
    schemas=BASE_TABLE_SCHEMAS,
    feature_id="base.world",
)

BASE_DEMOGRAPHICS_FEATURE = feature(
    PopulationSystem,
    MigrationSystem,
    feature_id="base.demographics",
    dependencies=("base.world",),
    ai_policies=(MigrationPolicy(),),
)

BASE_POLITICS_FEATURE = feature(
    IdentityPolicySystem,
    PoliticsSystem,
    PoliticalLifecycleSystem,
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
