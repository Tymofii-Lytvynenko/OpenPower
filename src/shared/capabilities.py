from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any, Literal

ExtensionSemantics = Literal["exclusive", "replace", "additive", "ordered"]
_VALID_SEMANTICS: frozenset[str] = frozenset(
    {"exclusive", "replace", "additive", "ordered"}
)


@dataclass(frozen=True)
class CapabilitySpec:
    """Typed public contract declaration for a cross-feature capability."""

    id: str
    contract: type[Any] | None = None
    semantics: ExtensionSemantics = "exclusive"
    description: str = ""

    def __post_init__(self) -> None:
        normalized_id = str(self.id).strip()
        if not normalized_id:
            raise ValueError("CapabilitySpec.id cannot be empty.")
        if self.semantics not in _VALID_SEMANTICS:
            raise ValueError(
                f"Capability '{normalized_id}' has unsupported semantics '{self.semantics}'."
            )
        object.__setattr__(self, "id", normalized_id)


@dataclass(frozen=True)
class CapabilityProvider:
    """Declared implementation of a capability with ownership and ordering metadata."""

    capability_id: str
    implementation: Any
    provider_id: str = ""
    owner_feature: str = ""
    owner_mod: str = ""
    replaces: str = ""
    order: int = 0

    def __post_init__(self) -> None:
        normalized_cap = str(self.capability_id).strip()
        if not normalized_cap:
            raise ValueError("CapabilityProvider.capability_id cannot be empty.")
        object.__setattr__(self, "capability_id", normalized_cap)
        object.__setattr__(self, "provider_id", str(self.provider_id).strip())
        object.__setattr__(self, "owner_feature", str(self.owner_feature).strip())
        object.__setattr__(self, "owner_mod", str(self.owner_mod).strip())
        object.__setattr__(self, "replaces", str(self.replaces).strip())

    def with_provenance(
        self, *, owner_mod: str = "", owner_feature: str = ""
    ) -> CapabilityProvider:
        """Attach mod/feature ownership without overriding explicit provenance."""
        return replace(
            self,
            owner_mod=self.owner_mod or str(owner_mod).strip(),
            owner_feature=self.owner_feature or str(owner_feature).strip(),
        )

    @property
    def label(self) -> str:
        parts = [p for p in (self.owner_mod, self.owner_feature, self.provider_id) if p]
        return ":".join(parts) if parts else type(self.implementation).__name__


class CapabilityRegistry:
    """Deterministic, typed capability composition container resolved at startup."""

    def __init__(
        self,
        specs: Iterable[CapabilitySpec] = (),
        providers: Iterable[CapabilityProvider] = (),
    ) -> None:
        self._specs: dict[str, CapabilitySpec] = {}
        self._providers: dict[str, list[CapabilityProvider]] = {}
        for spec in specs:
            self.register_spec(spec)
        for provider in providers:
            self.register_provider(provider)

    def register_spec(self, spec: CapabilitySpec) -> None:
        existing = self._specs.get(spec.id)
        if existing is not None and existing != spec:
            raise ValueError(
                f"Conflicting CapabilitySpec for '{spec.id}': {existing!r} vs {spec!r}."
            )
        self._specs[spec.id] = spec

    def register_provider(self, provider: CapabilityProvider) -> None:
        spec = self._specs.get(provider.capability_id)
        if (
            spec is not None
            and spec.contract is not None
            and not isinstance(provider.implementation, spec.contract)
        ):
            raise TypeError(
                f"Provider '{provider.label}' for capability '{provider.capability_id}' "
                f"does not satisfy contract {spec.contract.__name__}."
            )
        self._providers.setdefault(provider.capability_id, []).append(provider)

    def validate(self) -> None:
        """Validate all registered capabilities and fail on ambiguous providers."""
        for cap_id in sorted(self._providers):
            self._resolve_providers(cap_id)

    def resolve(self, capability_id: str) -> Any:
        """Resolve a single exclusive/replaceable capability implementation."""
        providers = self._resolve_providers(capability_id)
        if not providers:
            raise LookupError(
                f"No provider registered for capability '{capability_id}'."
            )
        if len(providers) > 1:
            labels = ", ".join(p.label for p in providers)
            raise ValueError(
                f"Capability '{capability_id}' resolved to multiple providers ({labels}); "
                "use resolve_all() for additive/ordered capabilities."
            )
        return providers[0].implementation

    def resolve_optional(self, capability_id: str) -> Any | None:
        """Resolve a single capability implementation, or None if unregistered."""
        if capability_id not in self._providers:
            return None
        providers = self._resolve_providers(capability_id)
        return providers[0].implementation if providers else None

    def resolve_all(self, capability_id: str) -> tuple[Any, ...]:
        """Resolve all implementations for an additive or ordered capability."""
        if capability_id not in self._providers:
            return ()
        return tuple(p.implementation for p in self._resolve_providers(capability_id))

    def providers_for(self, capability_id: str) -> tuple[CapabilityProvider, ...]:
        """Return resolved provider descriptors with provenance for inspection."""
        if capability_id not in self._providers:
            return ()
        return tuple(self._resolve_providers(capability_id))

    def describe(self) -> dict[str, list[dict[str, Any]]]:
        """Return a serializable inspection summary of all capabilities and providers."""
        summary: dict[str, list[dict[str, Any]]] = {}
        for cap_id in sorted(set(self._specs) | set(self._providers)):
            resolved = (
                self._resolve_providers(cap_id) if cap_id in self._providers else []
            )
            summary[cap_id] = [
                {
                    "provider_id": p.provider_id,
                    "owner_mod": p.owner_mod,
                    "owner_feature": p.owner_feature,
                    "replaces": p.replaces,
                    "order": p.order,
                }
                for p in resolved
            ]
        return summary

    def _resolve_providers(self, capability_id: str) -> list[CapabilityProvider]:
        raw = list(self._providers.get(capability_id, ()))
        if not raw:
            return []
        spec = self._specs.get(capability_id)
        semantics: ExtensionSemantics = (
            spec.semantics if spec is not None else "exclusive"
        )
        if semantics == "additive":
            return raw
        if semantics == "ordered":
            return sorted(
                raw,
                key=lambda p: (p.order, p.owner_mod, p.owner_feature, p.provider_id),
            )
        return self._resolve_single_provider(capability_id, raw, semantics)

    def _resolve_single_provider(
        self,
        capability_id: str,
        raw: list[CapabilityProvider],
        semantics: ExtensionSemantics,
    ) -> list[CapabilityProvider]:
        if len(raw) == 1:
            return raw
        if semantics == "exclusive":
            replacements = [p for p in raw if p.replaces]
            if not replacements:
                labels = ", ".join(p.label for p in raw)
                raise ValueError(
                    f"Ambiguous providers for exclusive capability '{capability_id}': {labels}. "
                    "Declare explicit 'replaces' or use 'additive'/'ordered' semantics."
                )
        replaced_targets = {p.replaces for p in raw if p.replaces}
        remaining = [
            p
            for p in raw
            if p.provider_id not in replaced_targets
            and p.owner_feature not in replaced_targets
            and p.owner_mod not in replaced_targets
            and p.label not in replaced_targets
        ]
        if len(remaining) != 1:
            labels = ", ".join(p.label for p in remaining) or "<none>"
            raise ValueError(
                f"Ambiguous replacement chain for capability '{capability_id}': "
                f"remaining providers = [{labels}]."
            )
        return remaining
