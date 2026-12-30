"""Regression tests covering fixes for GitHub issues #8, #12, #13, #14, and #15."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import polars as pl
import pytest

from modules.base.systems.economy.market_cycle_calculations import (
    TreatyProductionBonusPolicy,
)
from modules.base.systems.economy.market_cycle_publisher import MarketCyclePublisher
from modules.base.systems.world.time_system import TimeSystem
from src.core.ai_framework import (
    AITableContext,
    DeclarativeAIFramework,
)
from src.core.cache_service import CacheService
from src.engine.command_pipeline import CommandPipeline
from src.engine.simulator import Engine
from src.shared.actions import ActionSetPaused, GameAction
from src.shared.capabilities import (
    CapabilityProvider,
    CapabilityRegistry,
    CapabilitySpec,
)
from src.shared.commands import CommandEnvelope, CommandStatus
from src.shared.events import EventNewHour, EventRealSecond
from src.shared.mods import ModManifest, discover_mods, resolve_mod_load_order
from src.shared.schema import ColumnSpec, TableSchema, WorldSchemaRegistry
from src.shared.snapshots import StateSnapshotDecoder, StateSnapshotEncoder
from src.shared.state import GameState
from src.shared.system_interfaces import ISystem, SystemAccess, SystemPhase


def test_issue_12_delayed_ack_prunes_stale_table() -> None:
    encoder = StateSnapshotEncoder()
    decoder = StateSnapshotDecoder()

    state = GameState(tables={"countries": pl.DataFrame({"id": ["USA"]})})
    pkt_a = encoder.encode(state, force_full=True)
    decoded_a = decoder.decode(pkt_a)
    assert set(decoded_a.tables) == {"countries"}
    encoder.acknowledge(pkt_a["sequence"])

    # Server adds temporary table T and sends delta B (unacknowledged by client).
    state.update_table("temp_table", pl.DataFrame({"id": ["T1"]}))
    pkt_b = encoder.encode(state)
    decoded_b = decoder.decode(pkt_b)
    assert "temp_table" in decoded_b.tables

    # Server removes T and sends delta C against ACK base A.
    state.tables.pop("temp_table")
    state.table_revisions.pop("temp_table", None)
    pkt_c = encoder.encode(state)
    decoded_c = decoder.decode(pkt_c)
    assert set(decoded_c.tables) == {"countries"}


def test_issue_12_command_result_retry_preserved_across_deltas() -> None:
    encoder = StateSnapshotEncoder()
    decoder = StateSnapshotDecoder()

    state = GameState(tables={"countries": pl.DataFrame({"id": ["USA"]})})
    pkt_a = encoder.encode(state, force_full=True)
    decoder.decode(pkt_a)
    encoder.acknowledge(pkt_a["sequence"])

    state.journal.append_command_result(
        {
            "command_id": "cmd-1",
            "actor_id": "USA",
            "sequence": 1,
            "tick": 1,
            "status": "rejected",
            "code": "protocol_error",
            "message": "bad seq",
        }
    )
    pkt_b = encoder.encode(state)
    decoded_b = decoder.decode(pkt_b)
    assert len(decoded_b.journal.command_results) == 1

    # Same command_id retried and accepted.
    state.journal.append_command_result(
        {
            "command_id": "cmd-1",
            "actor_id": "USA",
            "sequence": 1,
            "tick": 2,
            "status": "processed",
            "code": "",
            "message": "",
        }
    )
    pkt_c = encoder.encode(state)
    decoded_c = decoder.decode(pkt_c)
    assert len(decoded_c.journal.command_results) == 2
    assert decoded_c.journal.command_results[-1]["status"] == "processed"


def test_issue_12_post_update_contract_violation_rolls_back_state() -> None:
    class RogueSystem(ISystem):
        access = SystemAccess(
            reads=frozenset(),
            writes=frozenset(),
            handles=frozenset(),
            phase=SystemPhase.CLOCK,
        )

        @property
        def id(self) -> str:
            return "test.rogue"

        @property
        def dependencies(self) -> list[str]:
            return []

        def update(self, state: GameState, delta_time: float) -> None:
            state.globals["mutated"] = True
            self.undeclared_attr = "boom"

    engine = Engine(dev_mode=False)
    rogue = RogueSystem()
    engine.register_systems([rogue])

    state = GameState()
    result = engine.step(state, [], 0.1)
    assert result.success is False
    assert state.globals.get("tick", 0) == 0
    assert "mutated" not in state.globals
    assert not hasattr(rogue, "undeclared_attr")


def test_issue_12_command_pipeline_restores_seen_ids() -> None:
    pipeline = CommandPipeline(
        initial_sequences={"USA": 1},
        initial_seen_ids={"custom-id-1"},
    )
    pipeline.submit(
        CommandEnvelope(
            command_id="custom-id-1",
            actor_id="USA",
            sequence=2,
            action=ActionSetPaused(player_id="USA", is_paused=False),
        )
    )
    prepared = pipeline.prepare(GameState(), tick=2)
    assert not prepared.ready
    assert len(prepared.rejected) == 1
    assert "Duplicate command id" in prepared.rejected[0].message


def test_issue_12_ai_arbitration_prefers_higher_utility_across_domains() -> None:
    class DummyPolicy:
        required_tables: frozenset[str] = frozenset()
        cadence_days: int = 1

        def __init__(self, policy_id: str, domain: str, utility: float) -> None:
            self.id = policy_id
            self.domain = domain
            self._utility = utility

        def build_candidates(self, context: AITableContext) -> pl.LazyFrame:
            return pl.DataFrame(
                {
                    "country_id": ["USA"],
                    "policy_id": [self.id],
                    "domain": [self.domain],
                    "conflict_key": ["shared-key"],
                    "action_kind": [self.id],
                    "utility": [self._utility],
                    "reason_code": ["test"],
                    "quota": [1],
                }
            ).lazy()

        def resolve_action(self, row: dict[str, object]) -> GameAction | None:
            return ActionSetPaused(player_id="USA", is_paused=False)

    ai_engine = DeclarativeAIFramework(
        DummyPolicy("alpha_low", "a_domain", 0.2),
        DummyPolicy("zeta_high", "z_domain", 0.9),
    )
    evaluation = ai_engine.evaluate(
        AITableContext(
            tables={},
            day_ordinal=1,
            total_minutes=60,
            date_text="2001-01-01",
        )
    )
    assert evaluation.decisions.height == 1
    assert evaluation.decisions["policy_id"][0] == "zeta_high"


def test_issue_13_schema_registry_rejects_conflicting_defaults() -> None:
    registry = WorldSchemaRegistry()
    registry.register(
        TableSchema(
            name="countries",
            columns={"tax_rate": ColumnSpec(pl.Float64, default=0.1)},
            owner="mod_a",
        )
    )
    with pytest.raises(RuntimeError, match="Schema conflict"):
        registry.register(
            TableSchema(
                name="countries",
                columns={"tax_rate": ColumnSpec(pl.Float64, default=0.5)},
                owner="mod_b",
            )
        )


def test_issue_14_time_system_conserves_elapsed_time_across_pause_and_emits_all_hours() -> None:
    ts = TimeSystem()
    state = GameState()
    state.time.speed_level = 1  # 30 minutes per real second

    # Advance 0.9 real seconds -> 27 game minutes, no heartbeat yet.
    ts.update(state, 0.9)
    assert state.time.total_minutes == 27

    # Pause and cross the 1.0s heartbeat boundary.
    state.current_actions = [ActionSetPaused(player_id="local", is_paused=True)]
    ts.update(state, 0.2)
    heartbeats = [e for e in state.events if isinstance(e, EventRealSecond)]
    assert len(heartbeats) == 1
    assert heartbeats[0].game_seconds_passed == 0.0

    # Resume and cross next heartbeat -> accrued 27 minutes must be delivered.
    state.events.clear()
    state.current_actions = [ActionSetPaused(player_id="local", is_paused=False)]
    ts.update(state, 1.0)
    heartbeats = [e for e in state.events if isinstance(e, EventRealSecond)]
    assert len(heartbeats) == 1
    assert heartbeats[0].game_seconds_passed == pytest.approx(27 * 60.0)

    # Speed 5 advances 240 minutes in 0.1s -> must emit 4 EventNewHour events.
    state.events.clear()
    state.current_actions = []
    state.time.speed_level = 5
    ts.update(state, 0.1)
    hour_events = [e for e in state.events if isinstance(e, EventNewHour)]
    assert len(hour_events) == 4


def test_issue_15_missing_requested_mod_raises_and_duplicate_mod_id_rejected(tmp_path: Path) -> None:
    available = {
        "base": ModManifest(
            id="base", name="Base", version="1.0.0", dependencies=[], path=tmp_path / "base"
        )
    }
    with pytest.raises(RuntimeError, match="Missing requested mod"):
        resolve_mod_load_order(["base", "nonexistent"], available)

    mods_dir = tmp_path / "modules"
    for folder in ("mod_a", "mod_b"):
        d = mods_dir / folder
        d.mkdir(parents=True)
        (d / "mod.toml").write_text('id = "dup_mod"\nname = "Dup"\nversion = "1.0.0"\n', encoding="utf-8")
    with pytest.raises(RuntimeError, match="Duplicate mod id"):
        discover_mods(mods_dir)


def test_issue_15_cache_service_honors_explicit_root(tmp_path: Path) -> None:
    root_a = tmp_path / "root_a"
    root_b = tmp_path / "root_b"
    cache_a = CacheService(project_root=root_a)
    cache_b = CacheService(project_root=root_b)
    assert cache_a.cache_dir == root_a / "cache"
    assert cache_b.cache_dir == root_b / "cache"
    assert cache_a.get_asset_path("base", "x.png") == root_a / "modules" / "base" / "assets" / "x.png"
    target = cache_a.cache_dir / "arr.npy"
    cache_a.save_numpy_array(target, np.array([1, 2, 3]), in_background=False)
    loaded = cache_a.load_numpy_array(target)
    assert loaded is not None and loaded.tolist() == [1, 2, 3]


def test_issue_15_treaty_production_bonus_does_not_compound() -> None:
    state = GameState(
        tables={
            "treaty_effects": pl.DataFrame(
                {
                    "country_id": ["USA"],
                    "effect": ["resource_production_bonus"],
                    "value": [0.10],
                }
            )
        }
    )
    prod = pl.DataFrame(
        {
            "country_id": ["USA"],
            "game_resource_id": ["oil"],
            "domestic_production": [100.0],
        }
    )
    bonused = TreatyProductionBonusPolicy.apply(state, prod.lazy()).collect()
    assert bonused["domestic_production"][0] == pytest.approx(110.0)
    published = MarketCyclePublisher._production_table(bonused)
    assert published["domestic_production"][0] == pytest.approx(100.0)
    assert "_treaty_production_factor" not in published.columns


def test_issue_8_capability_registry_order_independent_and_optional_ambiguity() -> None:
    class ExpectedContract:
        pass

    registry = CapabilityRegistry()
    # Register provider BEFORE spec; validate() must still catch contract mismatch.
    registry.register_provider(
        CapabilityProvider(
            capability_id="test.cap",
            provider_id="bad",
            implementation=object(),
        )
    )
    registry.register_spec(CapabilitySpec(id="test.cap", contract=ExpectedContract))
    with pytest.raises(TypeError, match="does not satisfy contract"):
        registry.validate()

    # Optional resolution must reject ambiguous multiple providers consistently with resolve().
    ambiguous = CapabilityRegistry()
    ambiguous.register_provider(
        CapabilityProvider(capability_id="dup.cap", provider_id="p1", implementation=1)
    )
    ambiguous.register_provider(
        CapabilityProvider(capability_id="dup.cap", provider_id="p2", implementation=2)
    )
    with pytest.raises(ValueError, match="Ambiguous providers"):
        ambiguous.resolve_optional("dup.cap")
