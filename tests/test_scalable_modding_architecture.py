from __future__ import annotations

import unittest
from pathlib import Path
from typing import Protocol, runtime_checkable

from src.engine.mod_manager import ModManager, _validate_features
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
