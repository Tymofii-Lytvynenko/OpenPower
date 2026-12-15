from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

import polars as pl

ModifierOperation = Literal["additive", "multiplicative", "replace"]
_VALID_OPERATIONS: frozenset[str] = frozenset({"additive", "multiplicative", "replace"})


@dataclass(frozen=True)
class ModifierContribution:
    """Vectorized gameplay modifier targeting a named calculation property."""

    id: str
    target: str
    operation: ModifierOperation
    value: float | pl.Expr
    condition: pl.Expr | None = None
    owner_mod: str = ""
    owner_feature: str = ""
    order: int = 0
    description: str = ""

    def __post_init__(self) -> None:
        normalized_id = str(self.id).strip()
        normalized_target = str(self.target).strip()
        if not normalized_id:
            raise ValueError("ModifierContribution.id cannot be empty.")
        if not normalized_target:
            raise ValueError("ModifierContribution.target cannot be empty.")
        if self.operation not in _VALID_OPERATIONS:
            raise ValueError(
                f"Modifier '{normalized_id}' has unsupported operation '{self.operation}'."
            )
        object.__setattr__(self, "id", normalized_id)
        object.__setattr__(self, "target", normalized_target)

    def effective_expr(self) -> pl.Expr:
        """Return the Polars expression for this modifier, honoring its condition."""
        raw_expr = (
            self.value
            if isinstance(self.value, pl.Expr)
            else pl.lit(float(self.value), dtype=pl.Float64)
        )
        if self.condition is None:
            return raw_expr.cast(pl.Float64)
        neutral = 1.0 if self.operation == "multiplicative" else 0.0
        if self.operation == "replace":
            return (
                pl.when(self.condition).then(raw_expr.cast(pl.Float64)).otherwise(None)
            )
        return (
            pl.when(self.condition)
            .then(raw_expr.cast(pl.Float64))
            .otherwise(pl.lit(neutral, dtype=pl.Float64))
        )


class ModifierPipeline:
    """Deterministic, vectorized Polars modifier composition pipeline.

    Evaluation order for a target property:
    1. All `additive` modifiers are summed onto the base column.
    2. All `multiplicative` modifiers are multiplied onto the sum.
    3. Any applicable `replace` modifier (in deterministic order, last wins) overrides the result.
    """

    def __init__(self, contributions: Iterable[ModifierContribution] = ()) -> None:
        self._by_id: dict[str, ModifierContribution] = {}
        for contribution in contributions:
            self.register(contribution)

    def register(self, contribution: ModifierContribution) -> ModifierPipeline:
        if contribution.id in self._by_id:
            raise ValueError(
                f"Duplicate modifier id '{contribution.id}' already registered."
            )
        self._by_id[contribution.id] = contribution
        return self

    def for_target(self, target: str) -> tuple[ModifierContribution, ...]:
        """Return modifiers for a target in deterministic evaluation order."""
        normalized = str(target).strip()
        matching = [m for m in self._by_id.values() if m.target == normalized]
        return tuple(
            sorted(
                matching,
                key=lambda m: (m.order, m.owner_mod, m.owner_feature, m.id),
            )
        )

    def apply(
        self,
        frame: pl.LazyFrame,
        target: str,
        *,
        base_column: str,
        output_column: str | None = None,
        include_breakdown: bool = False,
    ) -> pl.LazyFrame:
        """Apply all modifiers for `target` as vectorized Polars expressions."""
        out_col = output_column or target
        mods = self.for_target(target)
        if not mods:
            return frame.with_columns(
                pl.col(base_column).cast(pl.Float64).alias(out_col)
            )

        expr = pl.col(base_column).cast(pl.Float64)
        breakdown_exprs: list[pl.Expr] = []
        expr = self._apply_operation(
            mods, "additive", expr, breakdown_exprs, include_breakdown
        )
        expr = self._apply_operation(
            mods, "multiplicative", expr, breakdown_exprs, include_breakdown
        )
        expr = self._apply_operation(
            mods, "replace", expr, breakdown_exprs, include_breakdown
        )
        return frame.with_columns(*breakdown_exprs, expr.alias(out_col))

    @staticmethod
    def _apply_operation(
        mods: tuple[ModifierContribution, ...],
        operation: ModifierOperation,
        expr: pl.Expr,
        breakdown_exprs: list[pl.Expr],
        include_breakdown: bool,
    ) -> pl.Expr:
        for mod in mods:
            if mod.operation != operation:
                continue
            term = mod.effective_expr()
            if operation == "additive":
                expr = expr + term
            elif operation == "multiplicative":
                expr = expr * term
            else:
                expr = pl.when(term.is_not_null()).then(term).otherwise(expr)
            if include_breakdown:
                breakdown_exprs.append(term.alias(f"mod__{mod.id}"))
        return expr
