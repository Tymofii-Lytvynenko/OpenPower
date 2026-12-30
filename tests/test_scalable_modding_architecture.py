from __future__ import annotations

import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import polars as pl

from modules.base.systems.world.ai_system import AISystem
from src.core.ai_framework import AITableContext, empty_candidates
from src.core.modifiers import ModifierContribution, ModifierPipeline
from src.engine.mod_manager import ModManager, _validate_features
from src.shared.actions import GameAction
from src.shared.capabilities import (
    CapabilityProvider,
    CapabilityRegistry,
    CapabilitySpec,
)
from src.shared.config import GameConfig
from src.shared.mod_api import feature, mod


@runtime_checkable
class _UpkeepPolicy(Protocol):
    def upkeep(self, count: int) -> float: ...


class _DefaultUpkeep:
    def upkeep(self, count: int) -> float:
        return count * 10.0


class _ModdedUpkeep:
    def upkeep(self, count: int) -> float:
        return count * 7.5


class _InvalidUpkeep:
    pass


class _DummyAIPolicy:
    id = "mod_ext.custom_policy"
    required_tables = frozenset({"countries"})
    cadence_days = 1

    def build_candidates(self, context: AITableContext) -> pl.LazyFrame:
        return empty_candidates()

    def resolve_action(self, row: Mapping[str, Any]) -> GameAction | None:
        return None


class TestScalableModdingArchitecture(unittest.TestCase):
    def test_capability_registry_exclusive_and_explicit_replacement(self) -> None:
        spec = CapabilitySpec(
            id="base.military.upkeep",
            contract=_UpkeepPolicy,
            semantics="exclusive",
        )
        registry = CapabilityRegistry(
            specs=(spec,),
            providers=(
                CapabilityProvider(
                    "base.military.upkeep",
                    _DefaultUpkeep(),
                    provider_id="default",
                    owner_mod="base",
                    owner_feature="base.military",
                ),
            ),
        )
        self.assertEqual(registry.resolve("base.military.upkeep").upkeep(2), 20.0)

        ambiguous = CapabilityRegistry(
            specs=(spec,),
            providers=(
                CapabilityProvider(
                    "base.military.upkeep", _DefaultUpkeep(), provider_id="a"
                ),
                CapabilityProvider(
                    "base.military.upkeep", _ModdedUpkeep(), provider_id="b"
                ),
            ),
        )
        with self.assertRaisesRegex(ValueError, "Ambiguous providers"):
            ambiguous.validate()

        replaced = CapabilityRegistry(
            specs=(spec,),
            providers=(
                CapabilityProvider(
                    "base.military.upkeep", _DefaultUpkeep(), provider_id="default"
                ),
                CapabilityProvider(
                    "base.military.upkeep",
                    _ModdedUpkeep(),
                    provider_id="modded",
                    replaces="default",
                ),
            ),
        )
        replaced.validate()
        self.assertEqual(replaced.resolve("base.military.upkeep").upkeep(2), 15.0)

    def test_capability_registry_contract_and_ordered_semantics(self) -> None:
        spec = CapabilitySpec(id="base.upkeep", contract=_UpkeepPolicy)
        registry = CapabilityRegistry(specs=(spec,))
        with self.assertRaisesRegex(TypeError, "does not satisfy contract"):
            registry.register_provider(
                CapabilityProvider("base.upkeep", _InvalidUpkeep())
            )

        ordered_spec = CapabilitySpec(id="base.hooks", semantics="ordered")
        ordered = CapabilityRegistry(
            specs=(ordered_spec,),
            providers=(
                CapabilityProvider("base.hooks", "second", provider_id="b", order=20),
                CapabilityProvider("base.hooks", "first", provider_id="a", order=10),
            ),
        )
        self.assertEqual(ordered.resolve_all("base.hooks"), ("first", "second"))
        self.assertIn("base.hooks", ordered.describe())

    def test_feature_validation_detects_missing_deps_conflicts_duplicates_and_cycles(
        self,
    ) -> None:
        with self.assertRaisesRegex(
            RuntimeError, "missing required feature dependencies"
        ):
            _validate_features(
                [
                    (
                        "mod_a",
                        feature(feature_id="mod_a.x", dependencies=("missing.feat",)),
                    )
                ]
            )

        with self.assertRaisesRegex(RuntimeError, "conflicts with active feature"):
            _validate_features(
                [
                    ("base", feature(feature_id="base.world")),
                    (
                        "mod_a",
                        feature(feature_id="mod_a.alt", conflicts=("base.world",)),
                    ),
                ]
            )

        with self.assertRaisesRegex(RuntimeError, "Duplicate feature id"):
            _validate_features(
                [
                    ("base", feature(feature_id="base.world")),
                    ("mod_a", feature(feature_id="base.world")),
                ]
            )

        validated = _validate_features(
            [
                ("base", feature(feature_id="base.world")),
                ("mod_a", feature(feature_id="base.world", replaces=("base.world",))),
            ]
        )
        self.assertEqual(len(validated), 1)

        with self.assertRaisesRegex(RuntimeError, "Circular feature dependency"):
            _validate_features(
                [
                    ("mod_a", feature(feature_id="a", dependencies=("b",))),
                    ("mod_a", feature(feature_id="b", dependencies=("a",))),
                ]
            )

    def test_base_module_loads_as_cohesive_features_via_mod_manager(self) -> None:
        config = GameConfig(Path.cwd())
        manager = ModManager(config)
        manager.resolve_load_order()
        runtime = manager.load_runtime()

        feature_ids = {f.resolved_id for f in runtime.features}
        self.assertTrue(
            {
                "base.world",
                "base.demographics",
                "base.politics",
                "base.diplomacy",
                "base.economy",
                "base.infrastructure",
                "base.military",
                "base.ai",
            }.issubset(feature_ids)
        )
        self.assertGreaterEqual(len(runtime.systems), 35)
        self.assertEqual(len(runtime.ai_policies), 17)
        ai_systems = [s for s in runtime.systems if s.id == "base.ai"]
        self.assertEqual(len(ai_systems), 1)
        ai_system = ai_systems[0]
        self.assertIsInstance(ai_system, AISystem)
        if isinstance(ai_system, AISystem):
            self.assertEqual(len(ai_system._framework.policy_ids), 17)
        self.assertIsInstance(
            runtime.capabilities.resolve("base.economy.modifier_pipeline"),
            ModifierPipeline,
        )
        # Every base feature owns non-empty domain schemas and InternalEconomySystem binds the pipeline
        for feat in runtime.features:
            if feat.resolved_id.startswith("base."):
                self.assertGreater(len(feat.table_schemas), 0, feat.resolved_id)
        economy_systems = [s for s in runtime.systems if s.id == "base.economy"]
        self.assertEqual(len(economy_systems), 1)
        self.assertIsInstance(
            getattr(economy_systems[0], "_modifier_pipeline", None),
            ModifierPipeline,
        )

    def test_mod_preserves_feature_capability_provenance(self) -> None:
        spec = CapabilitySpec(id="ext.rule", semantics="additive")
        provider = CapabilityProvider("ext.rule", "impl", provider_id="p1")
        feat = feature(
            feature_id="ext.core",
            capability_specs=spec,
            capability_providers=provider,
        )
        contribution = mod(features=feat)
        self.assertEqual(contribution.capability_specs, (spec,))
        self.assertEqual(contribution.capability_providers[0].owner_feature, "ext.core")

    def test_ai_policy_extensibility_and_runtime_description(self) -> None:
        ai_sys = AISystem()
        custom_policy = _DummyAIPolicy()
        ai_sys.register_external_policies((custom_policy,))
        self.assertIn("mod_ext.custom_policy", ai_sys._framework.policy_ids)

        config = GameConfig(Path.cwd())
        manager = ModManager(config)
        manager.resolve_load_order()
        desc = manager.describe_runtime()
        self.assertIn("base", desc["mods"])
        self.assertGreaterEqual(len(desc["features"]), 8)
        self.assertGreaterEqual(len(desc["systems"]), 35)

    def test_modifier_pipeline_vectorized_stacking_and_breakdown(self) -> None:
        pipeline = ModifierPipeline(
            (
                ModifierContribution(
                    id="base.flat_bonus",
                    target="growth",
                    operation="additive",
                    value=0.02,
                    owner_mod="base",
                    owner_feature="base.economy",
                ),
                ModifierContribution(
                    id="mod.crisis_penalty",
                    target="growth",
                    operation="multiplicative",
                    value=0.5,
                    condition=pl.col("in_crisis"),
                    owner_mod="energy_crisis",
                    owner_feature="energy_crisis.core",
                ),
                ModifierContribution(
                    id="mod.override",
                    target="growth",
                    operation="replace",
                    value=0.0,
                    condition=pl.col("frozen"),
                    owner_mod="mod_x",
                    owner_feature="mod_x.freeze",
                ),
            )
        )
        df = pl.DataFrame(
            {
                "id": ["A", "B", "C"],
                "base_growth": [0.03, 0.03, 0.03],
                "in_crisis": [False, True, False],
                "frozen": [False, False, True],
            }
        )
        result = pipeline.apply(
            df.lazy(), "growth", base_column="base_growth", include_breakdown=True
        ).collect()
        values = result.get_column("growth").to_list()
        self.assertAlmostEqual(values[0], 0.05)
        self.assertAlmostEqual(values[1], 0.025)
        self.assertAlmostEqual(values[2], 0.0)
        self.assertIn("mod__base.flat_bonus", result.columns)

        with self.assertRaisesRegex(ValueError, "Duplicate modifier id"):
            pipeline.register(
                ModifierContribution(
                    id="base.flat_bonus",
                    target="growth",
                    operation="additive",
                    value=0.01,
                )
            )

    def test_synthetic_scaling_120_features(self) -> None:
        entries = [("base", feature(feature_id="feat.0"))]
        entries.extend(
            (
                f"mod_{idx % 5}",
                feature(
                    feature_id=f"feat.{idx}",
                    dependencies=(f"feat.{idx - 1}",),
                ),
            )
            for idx in range(1, 120)
        )
        validated = _validate_features(entries)
        self.assertEqual(len(validated), 120)
