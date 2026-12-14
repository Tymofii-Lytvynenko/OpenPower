"""Server-owned migrations for tactical combat state compatibility."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import polars as pl

from src.shared.schema import WorldSchemaRegistry
from src.shared.state import GameState

_READINESS_STATUSES = {"parked", "ready", "fortified"}
_BATTLE_STATUSES = {"active", "stalemate", "concluded", "inactive"}
_TRANSITION_STAGES = {
    "direct",
    "parked_to_ready",
    "parked_to_fortified",
    "ready_to_fortified",
}
_ANCHOR_SOURCES = {"contact", "region_center"}
_POLITICAL_TABLE_NAMES = frozenset(
    {
        "country_governments",
        "government_form_rules",
        "political_parties",
        "country_laws",
        "law_transitions",
        "political_elections",
        "political_crises",
        "political_effects",
        "political_history",
    }
)


def migrate_political_state(
    state: GameState,
    schema_registry: WorldSchemaRegistry,
) -> None:
    """Add versioned political table fields to legacy runtime state without reseeding it."""

    political_schemas = WorldSchemaRegistry(
        replace(schema, preserve_extra_columns=True)
        for table_name in sorted(_POLITICAL_TABLE_NAMES)
        if (schema := schema_registry.get(table_name)) is not None
    )
    for table_name in sorted(_POLITICAL_TABLE_NAMES):
        schema = political_schemas.get(table_name)
        if schema is None:
            continue
        current = state.tables.get(table_name)
        if current is None:
            current = pl.DataFrame(
                schema={column: field.dtype for column, field in schema.columns.items()}
            )
        normalized = political_schemas.normalize(table_name, current)
        if table_name not in state.tables or not normalized.equals(current):
            state.update_table(table_name, normalized)


def migrate_tactical_combat_state(state: GameState) -> None:
    """Add feature columns to legacy saves before schema validation runs."""

    units = state.tables.get("units")
    if units is not None:
        additions: list[pl.Expr] = []
        if "readiness_status" not in units.columns:
            additions.append(pl.lit("ready").alias("readiness_status"))
        if "readiness_transition_id" not in units.columns:
            additions.append(pl.lit("").alias("readiness_transition_id"))
        if "readiness_progress" not in units.columns:
            additions.append(pl.lit(0.0).alias("readiness_progress"))
        if "readiness_eta_minute" not in units.columns:
            additions.append(pl.lit(0).cast(pl.Int64).alias("readiness_eta_minute"))
        if "unit_lifecycle" not in units.columns:
            additions.append(pl.lit("available").alias("unit_lifecycle"))
        if "training_state" not in units.columns:
            additions.append(pl.lit("").alias("training_state"))
        if "training_progress" not in units.columns:
            additions.append(pl.lit(0.0).cast(pl.Float64).alias("training_progress"))
        if additions:
            units = units.with_columns(additions)

        units = units.with_columns(
            pl.col("readiness_status")
            .cast(pl.Utf8)
            # Polars skips null values in map_elements by default.
            .fill_null("")
            .str.to_lowercase()
            .map_elements(_normalize_status, return_dtype=pl.Utf8)
            .alias("readiness_status"),
            pl.col("readiness_transition_id")
            .cast(pl.Utf8)
            .fill_null("")
            .alias("readiness_transition_id"),
            pl.col("readiness_progress")
            .cast(pl.Float64)
            .fill_null(0.0)
            .clip(0.0, 1.0)
            .alias("readiness_progress"),
            pl.col("readiness_eta_minute")
            .cast(pl.Int64)
            .fill_null(0)
            .alias("readiness_eta_minute"),
        )
        state.update_table("units", units)

    _migrate_battle_anchors(state)


def validate_tactical_combat_state(state: GameState) -> tuple[str, ...]:
    """Return deterministic validation issues for feature-owned state tables."""

    issues: list[str] = []
    units = state.tables.get("units")
    unit_rows = units.to_dicts() if units is not None and not units.is_empty() else []
    units_by_id = {str(row.get("id") or ""): row for row in unit_rows}

    transitions = state.tables.get("unit_readiness_transitions")
    transition_rows = (
        transitions.to_dicts()
        if transitions is not None and not transitions.is_empty()
        else []
    )
    transitions_by_id = {str(row.get("id") or ""): row for row in transition_rows}

    _validate_units_table(units, issues)
    _validate_transitions_table(transitions, transition_rows, units_by_id, issues)
    _validate_pending_orders_table(state, units_by_id, transitions_by_id, issues)
    _validate_unit_transition_references(units, unit_rows, transitions_by_id, issues)
    _validate_battles_table(state.tables.get("battles"), issues)

    return tuple(issues)


def _validate_units_table(units: pl.DataFrame | None, issues: list[str]) -> None:
    """Validate basic unit table fields and constraints."""
    if units is None:
        return
    if "id" not in units.columns:
        issues.append("units.missing_id")
    if "readiness_status" in units.columns:
        invalid = units.filter(
            ~pl.col("readiness_status").is_in(sorted(_READINESS_STATUSES))
        ).height
        if invalid:
            issues.append(f"units.invalid_readiness_status:{invalid}")
    if (
        "readiness_transition_id" in units.columns
        and "readiness_eta_minute" in units.columns
    ):
        negative_eta = units.filter(pl.col("readiness_eta_minute") < 0).height
        if negative_eta:
            issues.append(f"units.negative_readiness_eta:{negative_eta}")


def _validate_transitions_table(
    transitions: pl.DataFrame | None,
    transition_rows: list[dict[str, Any]],
    units_by_id: dict[str, dict[str, Any]],
    issues: list[str],
) -> None:
    """Validate readiness transition table columns, uniqueness, and row values."""
    if transitions is None or transitions.is_empty():
        return

    missing_columns = [
        col
        for col in (
            "id",
            "unit_id",
            "from_status",
            "target_status",
            "stage",
            "started_at_minute",
            "completes_at_minute",
            "progress",
            "pending_order_id",
        )
        if col not in transitions.columns
    ]
    issues.extend(
        [f"unit_readiness_transitions.missing_{col}" for col in missing_columns]
    )

    if {"unit_id", "id"}.issubset(transitions.columns):
        duplicate_units = (
            transitions.group_by("unit_id").len().filter(pl.col("len") > 1).height
        )
        if duplicate_units:
            issues.append(
                f"unit_readiness_transitions.duplicate_unit:{duplicate_units}"
            )

    required_columns = {
        "unit_id",
        "from_status",
        "target_status",
        "stage",
        "started_at_minute",
        "completes_at_minute",
        "progress",
    }
    if required_columns.issubset(transitions.columns):
        for row in transition_rows:
            _validate_single_transition_row(row, units_by_id, issues)


def _validate_single_transition_row(
    row: dict[str, Any],
    units_by_id: dict[str, dict[str, Any]],
    issues: list[str],
) -> None:
    """Validate an individual transition row against business rules and unit references."""
    transition_id = str(row.get("id") or "")
    unit_id = str(row.get("unit_id") or "")
    from_status = str(row.get("from_status") or "").strip().lower()
    target_status = str(row.get("target_status") or "").strip().lower()
    stage = str(row.get("stage") or "").strip().lower()
    started = int(row.get("started_at_minute") or 0)
    completes = int(row.get("completes_at_minute") or 0)
    progress = float(row.get("progress") or 0.0)

    if from_status not in _READINESS_STATUSES:
        issues.append(f"unit_readiness_transitions.invalid_from_status:{transition_id}")
    if target_status not in _READINESS_STATUSES:
        issues.append(
            f"unit_readiness_transitions.invalid_target_status:{transition_id}"
        )
    if stage not in _TRANSITION_STAGES:
        issues.append(f"unit_readiness_transitions.invalid_stage:{transition_id}")
    if completes < started:
        issues.append(f"unit_readiness_transitions.invalid_timing:{transition_id}")
    if not 0.0 <= progress <= 1.0:
        issues.append(f"unit_readiness_transitions.invalid_progress:{transition_id}")

    unit = units_by_id.get(unit_id)
    if unit is None:
        issues.append(f"unit_readiness_transitions.orphan_unit:{transition_id}")
    else:
        if str(unit.get("readiness_transition_id") or "") != transition_id:
            issues.append(
                f"unit_readiness_transitions.unit_reference_mismatch:{transition_id}"
            )
        if int(unit.get("readiness_eta_minute") or 0) != completes:
            issues.append(f"unit_readiness_transitions.eta_mismatch:{transition_id}")


def _validate_pending_orders_table(
    state: GameState,
    units_by_id: dict[str, dict[str, Any]],
    transitions_by_id: dict[str, dict[str, Any]],
    issues: list[str],
) -> None:
    """Validate pending orders table constraints and links to transitions."""
    pending = state.tables.get("unit_pending_orders")
    pending_rows = (
        pending.to_dicts() if pending is not None and not pending.is_empty() else []
    )
    if pending is None or pending.is_empty():
        return

    if {"unit_id", "status"}.issubset(pending.columns):
        duplicate_pending = (
            pending.filter(pl.col("status") == "queued")
            .group_by("unit_id")
            .len()
            .filter(pl.col("len") > 1)
            .height
        )
        if duplicate_pending:
            issues.append(
                f"unit_pending_orders.duplicate_queued_unit:{duplicate_pending}"
            )

    for row in pending_rows:
        order_id = str(row.get("id") or "")
        unit_id = str(row.get("unit_id") or "")
        status = str(row.get("status") or "").strip().lower()
        if unit_id not in units_by_id:
            issues.append(f"unit_pending_orders.orphan_unit:{order_id}")
        if status == "queued":
            transition_id = str(
                (units_by_id.get(unit_id) or {}).get("readiness_transition_id") or ""
            )
            transition = transitions_by_id.get(transition_id)
            if (
                transition is None
                or str(transition.get("pending_order_id") or "") != order_id
            ):
                issues.append(f"unit_pending_orders.unlinked_transition:{order_id}")


def _validate_unit_transition_references(
    units: pl.DataFrame | None,
    unit_rows: list[dict[str, Any]],
    transitions_by_id: dict[str, dict[str, Any]],
    issues: list[str],
) -> None:
    """Validate that unit transition references point to valid existing transitions."""
    if (
        units is not None
        and not units.is_empty()
        and {"id", "readiness_transition_id"}.issubset(units.columns)
    ):
        for row in unit_rows:
            transition_id = str(row.get("readiness_transition_id") or "")
            if transition_id and transition_id not in transitions_by_id:
                issues.append(f"units.orphan_readiness_transition:{row.get('id', '')}")


def _validate_battles_table(battles: pl.DataFrame | None, issues: list[str]) -> None:
    """Validate battle table status, timing, and anchor coordinate invariants."""
    if battles is None or battles.is_empty():
        return

    for row in battles.to_dicts():
        status = str(row.get("status") or "").strip().lower()
        battle_id = str(row.get("id") or "")
        if "status" in battles.columns:
            if status not in _BATTLE_STATUSES:
                issues.append(f"battles.invalid_status:{battle_id}")
            if int(row.get("updated_at_minute") or 0) < int(
                row.get("started_at_minute") or 0
            ):
                issues.append(f"battles.invalid_timing:{battle_id}")
            if status == "concluded" and int(row.get("concluded_at_minute") or 0) < int(
                row.get("started_at_minute") or 0
            ):
                issues.append(f"battles.invalid_conclusion_time:{battle_id}")

        has_anchor_fields = any(
            column in row
            for column in ("anchor_latitude", "anchor_longitude", "anchor_source")
        )
        if has_anchor_fields:
            latitude = row.get("anchor_latitude")
            longitude = row.get("anchor_longitude")
            source = str(row.get("anchor_source") or "").strip().lower()
            if not _is_valid_coordinate(latitude, longitude):
                issues.append(f"battles.invalid_anchor_coordinate:{battle_id}")
            if source not in _ANCHOR_SOURCES:
                issues.append(f"battles.invalid_anchor_source:{battle_id}")


def _normalize_status(value: Any) -> str:
    status = str(value or "").strip().lower()
    return status if status in _READINESS_STATUSES else "ready"


def _migrate_battle_anchors(state: GameState) -> None:
    """Backfill battle anchors before the world schema is captured."""

    battles = state.tables.get("battles")
    if battles is None:
        return

    regions = state.tables.get("regions")
    regions_by_id = _build_regions_by_id(regions)
    latitude_values: list[float | None] = []
    longitude_values: list[float | None] = []
    source_values: list[str] = []
    for row in battles.to_dicts():
        lat_val, lon_val, src_val = _resolve_battle_anchor(row, regions_by_id)
        latitude_values.append(lat_val)
        longitude_values.append(lon_val)
        source_values.append(src_val)

    battles = battles.with_columns(
        pl.Series("anchor_latitude", latitude_values, dtype=pl.Float64),
        pl.Series("anchor_longitude", longitude_values, dtype=pl.Float64),
        pl.Series("anchor_source", source_values, dtype=pl.Utf8),
    )
    state.update_table("battles", battles)


def _build_regions_by_id(regions: pl.DataFrame | None) -> dict[int, dict[str, Any]]:
    """Index region dictionaries by integer region ID."""
    if regions is None or regions.is_empty():
        return {}
    regions_by_id: dict[int, dict[str, Any]] = {}
    for region in regions.to_dicts():
        region_id_raw = region.get("id")
        if region_id_raw is not None:
            try:
                regions_by_id[int(region_id_raw)] = region
            except (TypeError, ValueError):
                continue
    return regions_by_id


def _resolve_battle_anchor(
    row: dict[str, Any], regions_by_id: dict[int, dict[str, Any]]
) -> tuple[float | None, float | None, str]:
    """Resolve anchor coordinates and source for a single battle row."""
    latitude = row.get("anchor_latitude")
    longitude = row.get("anchor_longitude")
    source = str(row.get("anchor_source") or "").strip().lower()

    if (
        latitude is not None
        and longitude is not None
        and _is_valid_coordinate(latitude, longitude)
    ):
        lat_val = float(latitude)
        lon_val = _normalize_longitude(float(longitude))
        if source in _ANCHOR_SOURCES:
            src_val = source
        elif not source:
            # A legacy coordinate with no provenance remains usable; the
            # validator can distinguish it from an explicitly bad value.
            src_val = "contact"
        else:
            src_val = source
        return lat_val, lon_val, src_val

    try:
        region_id = int(row.get("region_id") or 0)
    except (TypeError, ValueError):
        region_id = 0
    region = regions_by_id.get(region_id)
    if region is not None and _is_valid_coordinate(
        region.get("latitude"), region.get("longitude")
    ):
        return (
            float(region["latitude"]),
            _normalize_longitude(float(region["longitude"])),
            "region_center",
        )

    # Keep malformed rows visible to validation and isolate them on the
    # client rather than inventing a location or using 0,0 as a sentinel.
    return None, None, ""


def _is_valid_coordinate(latitude: Any, longitude: Any) -> bool:
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError):
        return False
    return (
        math.isfinite(lat)
        and math.isfinite(lon)
        and -90.0 <= lat <= 90.0
        and -180.0 <= lon <= 180.0
    )


def _normalize_longitude(longitude: float) -> float:
    normalized = float(longitude)
    while normalized >= 180.0:
        normalized -= 360.0
    while normalized < -180.0:
        normalized += 360.0
    return normalized
