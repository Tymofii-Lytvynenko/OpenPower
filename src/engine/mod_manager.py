from __future__ import annotations

import importlib
import logging
import sys
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from typing import Any

from src.core.save_migrations import CORE_SAVE_MIGRATIONS
from src.shared.capabilities import CapabilityRegistry
from src.shared.config import GameConfig
from src.shared.migrations import MigrationRegistry
from src.shared.mod_api import (
    ENGINE_MOD_API_VERSION,
    ModContribution,
    ModFeature,
    mod,
)
from src.shared.mods import (
    ModManifest,
    discover_mods,
    read_engine_version,
    resolve_mod_load_order,
    validate_engine_compatibility,
)
from src.shared.schema import WorldSchemaRegistry
from src.shared.system_interfaces import ISystem

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModRuntime:
    systems: tuple[ISystem, ...]
    schemas: WorldSchemaRegistry
    migrations: MigrationRegistry
    features: tuple[ModFeature, ...] = ()
    capabilities: CapabilityRegistry = field(default_factory=CapabilityRegistry)
    ai_policies: tuple[Any, ...] = ()


class ModManager:
    """Resolves modules and aggregates their versioned runtime contributions."""

    def __init__(self, config: GameConfig):
        self.config = config
        self.modules_dir = config.project_root / "modules"
        self.loaded_mods: list[ModManifest] = []
        self._runtime: ModRuntime | None = None

    def resolve_load_order(self) -> list[ModManifest]:
        print("[ModManager] Scanning for modules...")
        available_mods = self._discover_mods()
        if not available_mods:
            raise RuntimeError(f"No modules found in {self.modules_dir}.")
        sorted_mods = self._sort_mods(available_mods)
        self.loaded_mods = sorted_mods
        self.config.active_mods = [manifest.id for manifest in sorted_mods]
        self._runtime = None
        print(f"[ModManager] Resolved Load Order: {self.config.active_mods}")
        return sorted_mods

    def load_runtime(self) -> ModRuntime:
        if self._runtime is not None:
            return self._runtime
        if not self.loaded_mods:
            raise RuntimeError(
                "resolve_load_order() must run before loading mod contributions."
            )

        engine_version = read_engine_version(self.config.project_root)
        systems: list[ISystem] = []
        system_positions: dict[str, int] = {}
        system_owners: dict[str, str] = {}
        schemas = WorldSchemaRegistry()
        migrations = MigrationRegistry(CORE_SAVE_MIGRATIONS)
        feature_entries: list[tuple[str, ModFeature]] = []
        capabilities = CapabilityRegistry()
        ai_policies: list[Any] = []

        for manifest in self.loaded_mods:
            package_name = self._validate_manifest_for_import(manifest, engine_version)
            if package_name is None:
                continue
            registration_module = importlib.import_module(
                f"modules.{package_name}.registration"
            )
            contribution = _extract_contribution(manifest.id, registration_module)
            if contribution is None:
                continue
            self._apply_contribution(
                manifest.id,
                contribution,
                systems,
                system_positions,
                system_owners,
                schemas,
                migrations,
                feature_entries,
                capabilities,
                ai_policies,
            )

        validated_features = _validate_features(feature_entries)
        capabilities.validate()

        for system in systems:
            bind_caps = getattr(system, "bind_capabilities", None)
            if callable(bind_caps):
                bind_caps(capabilities)
            if ai_policies:
                hook = getattr(system, "register_external_policies", None)
                if callable(hook):
                    hook(tuple(ai_policies))

        self._runtime = ModRuntime(
            tuple(systems),
            schemas,
            migrations,
            features=validated_features,
            capabilities=capabilities,
            ai_policies=tuple(ai_policies),
        )
        return self._runtime

    def describe_runtime(self) -> dict[str, Any]:
        """Return a structured inspection summary of active mods, features, and capabilities."""
        runtime = self.load_runtime()
        return {
            "mods": [m.id for m in self.loaded_mods],
            "features": [
                {
                    "id": f.resolved_id,
                    "dependencies": list(f.dependencies),
                    "optional_dependencies": list(f.optional_dependencies),
                    "conflicts": list(f.conflicts),
                    "replaces": list(f.replaces),
                }
                for f in runtime.features
            ],
            "systems": [str(s.id) for s in runtime.systems],
            "capabilities": runtime.capabilities.describe(),
            "ai_policies": [
                str(getattr(p, "id", type(p).__name__)) for p in runtime.ai_policies
            ],
        }

    def _validate_manifest_for_import(
        self, manifest: ModManifest, engine_version: str
    ) -> str | None:
        validate_engine_compatibility(manifest, engine_version)
        if manifest.api_version != ENGINE_MOD_API_VERSION:
            raise RuntimeError(
                f"Module '{manifest.id}' targets API {manifest.api_version}; "
                f"engine requires {ENGINE_MOD_API_VERSION}."
            )
        registration_path = manifest.path / "registration.py"
        if not registration_path.exists():
            LOGGER.warning(
                "Module '%s' has no registration.py; skipping its runtime contributions.",
                manifest.id,
            )
            return None

        project_root = str(self.config.project_root)
        if project_root not in sys.path:
            sys.path.insert(0, project_root)
        package_name = manifest.path.name
        if not package_name.isidentifier():
            raise RuntimeError(
                f"Module directory '{package_name}' must be a valid Python identifier."
            )
        return package_name

    def _apply_contribution(
        self,
        mod_id: str,
        contribution: ModContribution,
        systems: list[ISystem],
        system_positions: dict[str, int],
        system_owners: dict[str, str],
        schemas: WorldSchemaRegistry,
        migrations: MigrationRegistry,
        feature_entries: list[tuple[str, ModFeature]],
        capabilities: CapabilityRegistry,
        ai_policies: list[Any],
    ) -> None:
        self._register_systems(
            mod_id, contribution.systems, systems, system_positions, system_owners
        )
        for schema in contribution.table_schemas:
            schemas.register(schema)
        for migration in contribution.save_migrations:
            migrations.register(migration)
        feature_entries.extend((mod_id, feat) for feat in contribution.features)
        for spec in contribution.capability_specs:
            capabilities.register_spec(spec)
        for provider in contribution.capability_providers:
            capabilities.register_provider(provider.with_provenance(owner_mod=mod_id))
        ai_policies.extend(contribution.ai_policies)

    @staticmethod
    def _register_systems(
        mod_id: str,
        contributed: tuple[ISystem, ...],
        systems: list[ISystem],
        system_positions: dict[str, int],
        system_owners: dict[str, str],
    ) -> None:
        for system in contributed:
            system_id = str(system.id).strip()
            existing_index = system_positions.get(system_id)
            if existing_index is not None:
                previous_owner = system_owners[system_id]
                if previous_owner == mod_id:
                    raise RuntimeError(
                        f"Module '{mod_id}' registers system id '{system_id}' more than once."
                    )
                LOGGER.warning(
                    "Module '%s' overrides system '%s' contributed by '%s'.",
                    mod_id,
                    system_id,
                    previous_owner,
                )
                systems[existing_index] = system
            else:
                system_positions[system_id] = len(systems)
                systems.append(system)
            system_owners[system_id] = mod_id

    def _discover_mods(self) -> dict[str, ModManifest]:
        return discover_mods(self.modules_dir)

    def _sort_mods(self, available: dict[str, ModManifest]) -> list[ModManifest]:
        return resolve_mod_load_order(self.config.active_mods, available)


def _extract_contribution(
    mod_id: str, registration_module: Any
) -> ModContribution | None:
    contributor = getattr(registration_module, "contribute", None)
    if callable(contributor):
        contribution = contributor()
        if not isinstance(contribution, ModContribution):
            raise TypeError(
                f"Module '{mod_id}' contribute() returned "
                f"{type(contribution).__name__}. Return mod(...) or "
                "an advanced ModContribution."
            )
        return contribution

    register = getattr(registration_module, "register", None)
    if callable(register):
        return _coerce_legacy_register(mod_id, register())

    LOGGER.warning(
        "Module '%s' registration.py has no contribute() or register() entry point; skipping it.",
        mod_id,
    )
    return None


def _coerce_legacy_register(mod_id: str, registered: Any) -> ModContribution:
    if isinstance(registered, ModContribution):
        return registered
    if registered is None:
        raise TypeError(
            f"Module '{mod_id}' register() must return a system or iterable of systems."
        )
    if isinstance(registered, (str, bytes, dict)):
        legacy_systems: tuple[Any, ...] = (registered,)
        return mod(*legacy_systems)
    try:
        legacy_systems = tuple(registered)
    except TypeError:
        legacy_systems = (registered,)
    return mod(*legacy_systems)


def _validate_features(
    entries: list[tuple[str, ModFeature]],
) -> tuple[ModFeature, ...]:
    """Validate feature IDs, conflicts, required dependencies, and acyclicity."""
    active_by_id: dict[str, tuple[str, ModFeature]] = {}
    unnamed: list[ModFeature] = []
    for mod_id, feat in entries:
        fid = feat.resolved_id
        if not fid:
            unnamed.append(feat)
            continue
        if fid in active_by_id and fid not in feat.replaces:
            prev_mod = active_by_id[fid][0]
            raise RuntimeError(
                f"Duplicate feature id '{fid}' declared by module '{mod_id}' "
                f"(already owned by '{prev_mod}'). Declare replaces=('{fid}',) to override."
            )
        active_by_id[fid] = (mod_id, feat)

    _check_feature_conflicts_and_deps(active_by_id)
    _check_feature_cycles(active_by_id)
    return tuple(feat for _, feat in active_by_id.values()) + tuple(unnamed)


def _check_feature_conflicts_and_deps(
    active_by_id: dict[str, tuple[str, ModFeature]],
) -> None:
    for fid, (mod_id, feat) in active_by_id.items():
        for conflict in feat.conflicts:
            if conflict in active_by_id:
                other_mod = active_by_id[conflict][0]
                raise RuntimeError(
                    f"Feature '{fid}' (module '{mod_id}') conflicts with active "
                    f"feature '{conflict}' (module '{other_mod}')."
                )
        missing = [dep for dep in feat.dependencies if dep not in active_by_id]
        if missing:
            raise RuntimeError(
                f"Feature '{fid}' (module '{mod_id}') is missing required feature "
                f"dependencies: {', '.join(missing)}."
            )


def _check_feature_cycles(
    active_by_id: dict[str, tuple[str, ModFeature]],
) -> None:
    graph = {fid: set(feat.dependencies) for fid, (_, feat) in active_by_id.items()}
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        cycle = exc.args[1] if len(exc.args) > 1 else ()
        raise RuntimeError(
            f"Circular feature dependency detected: {list(cycle)}"
        ) from exc
