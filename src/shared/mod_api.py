from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, TypeAlias, TypeVar

from src.shared.capabilities import CapabilityProvider, CapabilitySpec
from src.shared.migrations import SaveMigration
from src.shared.schema import TableSchema
from src.shared.system_interfaces import ISystem, SystemAccess

ENGINE_MOD_API_VERSION = 1
CLIENT_PRESENTATION_API_VERSION = 1
SystemFactory: TypeAlias = Callable[[], ISystem]
SystemSpec: TypeAlias = ISystem | type[ISystem] | SystemFactory
T = TypeVar("T")


class ClientPresentationKeys:
    """Stable contribution keys for optional, client-only mod extensions."""

    READINESS_POLICY_FACTORY = "base.military.readiness_policy_factory"
    COVERT_CREATION_QUOTE_SERVICE_FACTORY = (
        "base.military.covert_creation_quote_service_factory"
    )
    COVERT_SKILL_LEVELS = "base.military.covert_skill_levels"
    DOMESTIC_SECURITY_COVERAGE = "base.military.domestic_security_coverage"
    WEAPONS_TRADE_POLICY_FACTORY = "base.military.weapons_trade_policy_factory"
    UNIT_UPKEEP_BY_ID = "base.military.unit_upkeep_by_id"
    DEFAULT_ROLE_PROFILES = "base.military.default_role_profiles"
    CAPABILITY_BOUNDS = "base.military.capability_bounds"
    CAPABILITY_METADATA = "base.military.capability_metadata"
    CANONICAL_ROLE = "base.military.canonical_role"
    INITIAL_PRODUCTION_ETA_DAYS = "base.military.initial_production_eta_days"
    PRODUCTION_ORDER_QUOTE = "base.military.production_order_quote"
    TREATY_PRESSURE_SUMMARY = "base.diplomacy.treaty_pressure_summary"
    FOREIGN_GOVERNMENT_CHANGE_RESTRICTION = (
        "base.politics.foreign_government_change_restriction"
    )
    TREATY_ELIGIBILITY_QUERY_SERVICE_FACTORY = (
        "base.politics.treaty_eligibility_query_service_factory"
    )
    COUNTRY_DIPLOMACY_RESTRICTION = "base.politics.country_diplomacy_restriction"
    TREATY_TITLE_RESTRICTION = "base.politics.treaty_title_restriction"


@dataclass(frozen=True)
class ClientPresentationContribution:
    """Client-side presentation helpers loaded independently from simulation systems."""

    api_version: int
    values: Mapping[str, Any]


@dataclass(frozen=True)
class ModContribution:
    """Normalized runtime contribution consumed by the engine."""

    systems: tuple[ISystem, ...] = ()
    table_schemas: tuple[TableSchema, ...] = ()
    save_migrations: tuple[SaveMigration, ...] = ()
    features: tuple[ModFeature, ...] = ()
    capability_specs: tuple[CapabilitySpec, ...] = ()
    capability_providers: tuple[CapabilityProvider, ...] = ()
    ai_policies: tuple[Any, ...] = ()


@dataclass(frozen=True)
class ModFeature:
    """First-class feature composition unit with explicit ownership and dependencies."""

    system_specs: tuple[SystemSpec, ...] = ()
    table_schemas: tuple[TableSchema, ...] = ()
    save_migrations: tuple[SaveMigration, ...] = ()
    name: str = ""
    feature_id: str = ""
    dependencies: tuple[str, ...] = ()
    optional_dependencies: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    replaces: tuple[str, ...] = ()
    capability_specs: tuple[CapabilitySpec, ...] = ()
    capability_providers: tuple[CapabilityProvider, ...] = ()
    ai_policies: tuple[Any, ...] = ()

    @property
    def resolved_id(self) -> str:
        return str(self.feature_id or self.name).strip()


def feature(
    *systems: SystemSpec,
    schemas: TableSchema | Iterable[TableSchema] = (),
    migrations: SaveMigration | Iterable[SaveMigration] = (),
    name: str = "",
    feature_id: str = "",
    dependencies: str | Iterable[str] = (),
    optional_dependencies: str | Iterable[str] = (),
    conflicts: str | Iterable[str] = (),
    replaces: str | Iterable[str] = (),
    capability_specs: CapabilitySpec | Iterable[CapabilitySpec] = (),
    capability_providers: CapabilityProvider | Iterable[CapabilityProvider] = (),
    ai_policies: Iterable[Any] = (),
) -> ModFeature:
    """Declare a reusable feature pack without instantiating its systems yet."""

    resolved_name = str(name).strip()
    resolved_id = str(feature_id or resolved_name).strip()
    normalized_providers = tuple(
        provider.with_provenance(owner_feature=resolved_id)
        for provider in _normalize_values(
            capability_providers, CapabilityProvider, "capability_providers"
        )
    )
    return ModFeature(
        system_specs=tuple(systems),
        table_schemas=_normalize_values(schemas, TableSchema, "schemas"),
        save_migrations=_normalize_values(migrations, SaveMigration, "migrations"),
        name=resolved_name,
        feature_id=resolved_id,
        dependencies=_normalize_names(dependencies, "dependencies"),
        optional_dependencies=_normalize_names(
            optional_dependencies, "optional_dependencies"
        ),
        conflicts=_normalize_names(conflicts, "conflicts"),
        replaces=_normalize_names(replaces, "replaces"),
        capability_specs=_normalize_values(
            capability_specs, CapabilitySpec, "capability_specs"
        ),
        capability_providers=normalized_providers,
        ai_policies=tuple(ai_policies),
    )


def mod(
    *systems: SystemSpec,
    features: ModFeature | Iterable[ModFeature] = (),
    schemas: TableSchema | Iterable[TableSchema] = (),
    migrations: SaveMigration | Iterable[SaveMigration] = (),
    capability_specs: CapabilitySpec | Iterable[CapabilitySpec] = (),
    capability_providers: CapabilityProvider | Iterable[CapabilityProvider] = (),
    ai_policies: Iterable[Any] = (),
) -> ModContribution:
    """Build a strict contribution from a concise, modder-facing declaration.

    System classes are instantiated automatically. Preconfigured instances and
    zero-argument factories are also accepted, so simple mods stay terse while
    larger mods can compose reusable feature packs.
    """

    system_entries = [(system, "mod") for system in systems]
    table_schemas = list(_normalize_values(schemas, TableSchema, "schemas"))
    save_migrations = list(_normalize_values(migrations, SaveMigration, "migrations"))
    normalized_features = _normalize_values(features, ModFeature, "features")
    cap_specs = list(
        _normalize_values(capability_specs, CapabilitySpec, "capability_specs")
    )
    cap_providers = list(
        _normalize_values(
            capability_providers, CapabilityProvider, "capability_providers"
        )
    )
    policies = list(ai_policies)

    for pack in normalized_features:
        context = f"feature '{pack.resolved_id}'" if pack.resolved_id else "feature"
        system_entries.extend((system, context) for system in pack.system_specs)
        table_schemas.extend(pack.table_schemas)
        save_migrations.extend(pack.save_migrations)
        cap_specs.extend(pack.capability_specs)
        cap_providers.extend(pack.capability_providers)
        policies.extend(pack.ai_policies)

    return ModContribution(
        systems=tuple(_build_system(spec, context) for spec, context in system_entries),
        table_schemas=tuple(table_schemas),
        save_migrations=tuple(save_migrations),
        features=normalized_features,
        capability_specs=tuple(cap_specs),
        capability_providers=tuple(cap_providers),
        ai_policies=tuple(policies),
    )


def _build_system(spec: SystemSpec, context: str) -> ISystem:
    if isinstance(spec, type):
        try:
            candidate = spec()
        except TypeError as exc:
            raise TypeError(
                f"Could not instantiate system class {spec.__name__} in {context}. "
                "Use a zero-argument factory for configured systems."
            ) from exc
    elif _looks_like_system(spec):
        candidate = spec
    elif callable(spec):
        candidate = spec()
    else:
        raise TypeError(
            f"Expected a system class, instance, or factory in {context}; "
            f"got {type(spec).__name__}."
        )

    if not _looks_like_system(candidate):
        raise TypeError(
            f"System factory in {context} produced {type(candidate).__name__}, "
            "which does not implement the ISystem contract."
        )
    return candidate


def _looks_like_system(candidate: object) -> bool:
    return bool(
        isinstance(getattr(candidate, "access", None), SystemAccess)
        and isinstance(getattr(candidate, "id", None), str)
        and isinstance(getattr(candidate, "dependencies", None), list)
        and callable(getattr(candidate, "update", None))
    )


def _normalize_values(
    values: T | Iterable[T],
    expected_type: type[T],
    label: str,
) -> tuple[T, ...]:
    if isinstance(values, expected_type):
        return (values,)
    try:
        normalized = tuple(values)
    except TypeError as exc:
        raise TypeError(
            f"{label} must be a {expected_type.__name__} or an iterable of them."
        ) from exc

    invalid = [value for value in normalized if not isinstance(value, expected_type)]
    if invalid:
        raise TypeError(
            f"{label} must contain {expected_type.__name__} values, got "
            f"{type(invalid[0]).__name__}."
        )
    return normalized


def _normalize_names(values: str | Iterable[str], label: str) -> tuple[str, ...]:
    if isinstance(values, str):
        cleaned = values.strip()
        return (cleaned,) if cleaned else ()
    normalized: list[str] = []
    for item in values:
        if not isinstance(item, str):
            raise TypeError(
                f"{label} must contain string identifiers, got {type(item).__name__}."
            )
        cleaned = item.strip()
        if cleaned:
            normalized.append(cleaned)
    return tuple(normalized)
