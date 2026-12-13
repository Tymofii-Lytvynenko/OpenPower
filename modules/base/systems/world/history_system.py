"""Incremental, deterministic recording for historical observations and events."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping
from typing import Any

import polars as pl

from src.shared.events import EventNewDay, EventRealSecond
from src.shared.frame_fingerprint import frame_fingerprint
from src.shared.state import GameState
from src.shared.system_interfaces import ISystem, SystemAccess, SystemPhase
from src.shared.system_state import SYSTEM_STATE_CACHE

_COUNTRY_INDICATORS = {
    "gdp": "USD/year",
    "human_dev": "index",
    "money_reserves": "USD",
    "military_count": "units",
    "economic_health": "index",
    "inflation_rate": "ratio",
    "unemployment_rate": "ratio",
    "employment_rate": "ratio",
    "underemployment_rate": "ratio",
    "domestic_debt": "USD",
    "foreign_debt": "USD",
    "annual_debt_service": "USD/year",
    "arrears": "USD",
    "poverty_rate": "ratio",
    "infrastructure_index": "index",
    "telecom_index": "index",
    "public_service_index": "index",
    "industrial_access_index": "index",
    "migration_pressure": "index",
    "nominal_income_index": "index",
    "real_income_index": "index",
    "total_annual_revenue": "USD/year",
    "total_annual_expense": "USD/year",
    "expense_military_upkeep": "USD/year",
    "budget_research_ratio": "ratio",
    "budget_edu_ratio": "ratio",
    "budget_health_ratio": "ratio",
    "budget_infra_ratio": "ratio",
}

_HISTORICAL_COUNTRY_INDICATORS = {
    "birth_rate": ("country.baseline_2001.birth_rate", "births/1,000 people/year"),
    "death_rate": ("country.baseline_2001.death_rate", "deaths/1,000 people/year"),
    "fertility_rate": ("country.baseline_2001.fertility_rate", "births/woman"),
    "life_expectancy": ("country.baseline_2001.life_expectancy", "years at birth"),
    "arable_land_pct": ("country.baseline_2001.arable_land_pct", "% of land area"),
    "forest_area_pct": ("country.baseline_2001.forest_area_pct", "% of land area"),
    "reference_land_area_km2": ("country.baseline_2001.land_area", "km²"),
    "reference_total_area_km2": ("country.baseline_2001.total_surface_area", "km²"),
    "reference_water_area_km2": ("country.baseline_2001.inland_water_area", "km²"),
    "national_park_land_area_km2_2001": (
        "country.baseline_2001.national_park_area",
        "km²",
    ),
    "national_park_land_coverage_pct_2001": (
        "country.baseline_2001.national_park_land_coverage",
        "% of country area",
    ),
    "other_land_pct": ("country.baseline_2001.other_land_pct", "% of land area"),
    "reference_human_dev": ("country.baseline_2001.human_development", "HDI"),
    "reference_life_expectancy": (
        "country.baseline_2001.undp_life_expectancy",
        "years at birth",
    ),
    "expected_years_schooling": (
        "country.baseline_2001.expected_years_schooling",
        "years",
    ),
    "mean_years_schooling": ("country.baseline_2001.mean_years_schooling", "years"),
    "gross_national_income_per_capita_ppp": (
        "country.baseline_2001.gni_per_capita_ppp",
        "2021 PPP USD/person/year",
    ),
    "terrestrial_protected_area_pct_2000": (
        "country.baseline_2000.protected_area_pct",
        "% of country surface area",
    ),
    "historical_poverty_rate_pct": (
        "country.historical_poverty_line_estimate",
        "% of population",
    ),
}
_HISTORICAL_COUNTRY_INDICATOR_IDS = frozenset(
    indicator_id for indicator_id, _ in _HISTORICAL_COUNTRY_INDICATORS.values()
)
_HISTORICAL_COUNTRY_FIELDS_BY_ID = {
    indicator_id: field
    for field, (indicator_id, _) in _HISTORICAL_COUNTRY_INDICATORS.items()
}
_HISTORICAL_PROVENANCE_FIELD = "historical_metric_provenance_json"

_TABLES_READ = frozenset(
    {
        "countries",
        "regions",
        "countries_relations",
        "units",
        "strategic_weapons",
        "regional_infrastructure",
        "regional_production",
        "domestic_production",
        "countries_wars",
        "countries_treaties",
        "political_history",
        "economic_cause_records",
        "research_tracks",
        "country_governments",
        "political_parties",
        "country_laws",
        "resource_ledger",
        "battle_participants",
        "battles",
        "occupations",
        "migration_flows",
        "migration_signals",
        "infrastructure_projects",
        "random_events",
        "random_event_effects",
        "trade_routes",
        "history_indicator_definitions",
        "history_series_state",
        "history_snapshots",
        "history_events",
    }
)
_TABLES_WRITTEN = frozenset(
    {
        "history_indicator_definitions",
        "history_series_state",
        "history_snapshots",
        "history_events",
    }
)
_START_SEED_INDICATORS = frozenset(
    {
        "region.pop_14",
        "region.pop_15_64",
        "region.pop_65",
        "region.population",
        "country.population",
    }
    | _HISTORICAL_COUNTRY_INDICATOR_IDS
)
_REGIONAL_POPULATION_SOURCE = "modules/base/data/regions/regions_pop.tsv"
_REGIONAL_POPULATION_PROVENANCE = (
    "modules/base/data/sources/2001/regional_population_provenance.tsv"
)


class HistorySystem(ISystem):
    """Records only due observations, changed configured metrics, and new journal events."""

    access = SystemAccess(
        reads=_TABLES_READ, writes=_TABLES_WRITTEN, phase=SystemPhase.POST_PROCESS
    )
    runtime_state_contract = {
        "_defaults_key": SYSTEM_STATE_CACHE,
        "_idle_skip_key": SYSTEM_STATE_CACHE,
        "_next_due_minute": SYSTEM_STATE_CACHE,
    }

    def __init__(self) -> None:
        self._defaults_key: tuple[int, ...] | None = None
        self._idle_skip_key: tuple[int, ...] | None = None
        self._next_due_minute: int = 0

    @property
    def id(self) -> str:
        return "base.history"

    @property
    def dependencies(self) -> list[str]:
        return ["base.campaign"]

    def update(self, state: GameState, delta_time: float) -> None:
        self._ensure_defaults(state)
        series_table = state.tables.get("history_series_state")
        now = int(state.time.total_minutes)
        if series_table is not None and not series_table.is_empty():
            rev_sig = (
                id(state),
                *(int(state.table_revisions.get(t, 0)) for t in _TABLES_READ),
                len(state.journal.domain_events),
                len(state.journal.command_results),
            )
            if self._idle_skip_key == rev_sig and (
                now < self._next_due_minute
                or (
                    delta_time > 0.0
                    and not any(
                        isinstance(e, (EventRealSecond, EventNewDay))
                        for e in state.events
                    )
                )
            ):
                return
        self._record_observations(state)
        self._record_journal_events(state)
        self._record_economic_causes(state)
        updated_series = state.tables.get("history_series_state")
        if updated_series is not None and not updated_series.is_empty():
            min_due = updated_series.get_column("next_sample_at_minute").min()
            self._next_due_minute = (
                int(min_due) if isinstance(min_due, (int, float)) else 0
            )
            self._idle_skip_key = (
                id(state),
                *(int(state.table_revisions.get(t, 0)) for t in _TABLES_READ),
                len(state.journal.domain_events),
                len(state.journal.command_results),
            )

    def _default_country_definitions(self, state: GameState) -> list[dict[str, Any]]:
        countries = state.tables.get("countries")
        if countries is None:
            return []
        defaults: list[dict[str, Any]] = [
            self._definition(
                f"country.{field}", "country", "countries", field, "id", unit
            )
            for field, unit in _COUNTRY_INDICATORS.items()
            if field in countries.columns
        ]
        if _HISTORICAL_PROVENANCE_FIELD in countries.columns:
            defaults.extend(
                self._definition(
                    indicator_id,
                    "country",
                    "countries",
                    field,
                    "id",
                    unit,
                    sample_interval_minutes=5_256_000,
                    retention_window_minutes=5_256_000,
                    max_samples_per_series=1,
                )
                for field, (
                    indicator_id,
                    unit,
                ) in _HISTORICAL_COUNTRY_INDICATORS.items()
                if field in countries.columns
                and f"{field}_available" in countries.columns
            )
        defaults.extend(
            self._definition(
                f"politics.{field}", "country", "countries", field, "id", unit
            )
            for field, unit in (
                ("gvt_approval", "index"),
                ("gvt_stability", "index"),
                ("gvt_corruption", "index"),
            )
            if field in countries.columns
        )
        if "gdp" in countries.columns:
            defaults.append(
                self._definition(
                    "country.gdp_per_capita",
                    "country",
                    "countries",
                    "gdp",
                    "id",
                    "USD/person/year",
                    derivation="gdp_per_capita",
                )
            )
            defaults.append(
                self._definition(
                    "country.population",
                    "country",
                    "regions",
                    "id",
                    "owner",
                    "people",
                    aggregation="sum",
                    derivation="country_population",
                )
            )
        if {"total_annual_revenue", "total_annual_expense"}.issubset(countries.columns):
            defaults.append(
                self._definition(
                    "country.budget_balance",
                    "country",
                    "countries",
                    "total_annual_revenue",
                    "id",
                    "USD/year",
                    derivation="budget_balance",
                )
            )
        return defaults

    def _default_economy_politics_definitions(
        self, state: GameState
    ) -> list[dict[str, Any]]:
        defaults: list[dict[str, Any]] = []
        ledger = state.tables.get("resource_ledger")
        if ledger is not None and {"country_id", "balance_usd"}.issubset(
            ledger.columns
        ):
            defaults.append(
                self._definition(
                    "country.resource_balance",
                    "country",
                    "resource_ledger",
                    "balance_usd",
                    "country_id",
                    "USD/year",
                    aggregation="sum",
                    derivation="resource_balance",
                )
            )
        if ledger is not None and {
            "country_id",
            "consumption_usd",
            "balance_usd",
        }.issubset(ledger.columns):
            defaults.append(
                self._definition(
                    "country.resource_coverage",
                    "country",
                    "resource_ledger",
                    "balance_usd",
                    "country_id",
                    "ratio",
                    derivation="resource_coverage",
                )
            )
        governments = state.tables.get("country_governments")
        if governments is not None:
            defaults.extend(
                self._definition(
                    f"politics.{field}",
                    "country",
                    "country_governments",
                    field,
                    "country_id",
                    unit,
                )
                for field, unit in (
                    ("election_risk", "ratio"),
                    ("ideology_balance", "ratio"),
                )
                if field in governments.columns
            )
        parties = state.tables.get("political_parties")
        if parties is not None and {"country_id", "party_id", "support_share"}.issubset(
            parties.columns
        ):
            defaults.append(
                self._definition(
                    "politics.ruling_party_support",
                    "country",
                    "political_parties",
                    "support_share",
                    "country_id",
                    "ratio",
                    derivation="ruling_party_support",
                )
            )
        research = state.tables.get("research_tracks")
        if research is not None and "country_id" in research.columns:
            defaults.extend(
                self._definition(
                    ind_id,
                    "country",
                    "research_tracks",
                    col,
                    "country_id",
                    unit,
                    aggregation="sum",
                )
                for col, ind_id, unit in (
                    ("research_level", "research.total_level", "levels"),
                    ("progress", "research.total_progress", "progress"),
                )
                if col in research.columns
            )
        return defaults

    def _default_treaty_war_production_definitions(
        self, state: GameState
    ) -> list[dict[str, Any]]:
        defaults: list[dict[str, Any]] = []
        treaties = state.tables.get("countries_treaties")
        if treaties is not None and "members" in treaties.columns:
            defaults.append(
                self._definition(
                    "diplomacy.active_treaties",
                    "country",
                    "countries_treaties",
                    "members",
                    "id",
                    "treaties",
                    derivation="treaty_membership_count",
                )
            )
        wars = state.tables.get("countries_wars")
        if wars is not None and {"side_a", "side_b", "status"}.issubset(wars.columns):
            defaults.append(
                self._definition(
                    "military.active_wars",
                    "country",
                    "countries_wars",
                    "side_a",
                    "id",
                    "wars",
                    derivation="active_war_count",
                )
            )
        production = state.tables.get("domestic_production")
        if production is not None and {"country_id", "domestic_production"}.issubset(
            production.columns
        ):
            defaults.append(
                self._definition(
                    "country.resource_production",
                    "country",
                    "domestic_production",
                    "domestic_production",
                    "country_id",
                    "USD/year",
                    aggregation="sum",
                )
            )
        return defaults

    def _default_relations_and_military_definitions(
        self, state: GameState
    ) -> list[dict[str, Any]]:
        defaults: list[dict[str, Any]] = []
        relations = state.tables.get("countries_relations")
        if relations is not None and {"source", "target", "value"}.issubset(
            relations.columns
        ):
            defaults.append(
                self._definition(
                    "relationship.relation_value",
                    "relationship",
                    "countries_relations",
                    "value",
                    "source",
                    "relation points",
                    related_id_field="target",
                    sample_interval_minutes=10_080,
                )
            )
            defaults.append(
                self._definition(
                    "country.overall_relations",
                    "country",
                    "countries_relations",
                    "value",
                    "source",
                    "relation points",
                    derivation="overall_relations",
                )
            )
        units = state.tables.get("units")
        subject_field = (
            ("owner" if "owner" in units.columns else "country_id")
            if units is not None
            else ""
        )
        if units is not None and subject_field in units.columns:
            defaults.append(
                self._definition(
                    "military.unit_count",
                    "country",
                    "units",
                    "id",
                    subject_field,
                    "units",
                    aggregation="count",
                )
            )
            if "strength" in units.columns:
                defaults.append(
                    self._definition(
                        "military.total_strength",
                        "country",
                        "units",
                        "strength",
                        subject_field,
                        "strength",
                        aggregation="sum",
                    )
                )
            if {"strength", "unit_type"}.issubset(units.columns):
                defaults.append(
                    self._definition(
                        "military.conventional_strength",
                        "country",
                        "units",
                        "strength",
                        subject_field,
                        "OpenPower unit strength",
                        aggregation="sum",
                        derivation="conventional_forces",
                    )
                )
        weapons = state.tables.get("strategic_weapons")
        if weapons is not None and {"country_id", "quantity"}.issubset(weapons.columns):
            defaults.append(
                self._definition(
                    "strategic.weapon_quantity",
                    "country",
                    "strategic_weapons",
                    "quantity",
                    "country_id",
                    "weapons",
                    aggregation="sum",
                )
            )
        defaults.extend(
            self._default_region_and_infra_definitions(state, include_regions=False)
        )
        return defaults

    def _default_region_and_infra_definitions(
        self,
        state: GameState,
        *,
        include_regions: bool = True,
        include_infra: bool = True,
    ) -> list[dict[str, Any]]:
        defaults: list[dict[str, Any]] = []
        regions = state.tables.get("regions") if include_regions else None
        if regions is not None:
            for field, unit in (
                ("pop_14", "people"),
                ("pop_15_64", "people"),
                ("pop_65", "people"),
            ):
                if field in regions.columns:
                    defaults.append(
                        self._definition(
                            f"region.{field}",
                            "region",
                            "regions",
                            field,
                            "id",
                            unit,
                            sample_interval_minutes=10_080,
                        )
                    )
            population_fields = [
                name
                for name in ("pop_14", "pop_15_64", "pop_65")
                if name in regions.columns
            ]
            if population_fields:
                defaults.append(
                    self._definition(
                        "region.population",
                        "region",
                        "regions",
                        population_fields[0],
                        "id",
                        "people",
                        derivation="region_population",
                        sample_interval_minutes=10_080,
                    )
                )
        infrastructure = (
            state.tables.get("regional_infrastructure") if include_infra else None
        )
        if infrastructure is not None and {"region_id", "category", "level"}.issubset(
            infrastructure.columns
        ):
            categories = sorted(
                {
                    str(value)
                    for value in infrastructure.get_column("category")
                    .drop_nulls()
                    .to_list()
                }
            )
            defaults.extend(
                self._definition(
                    f"infrastructure.{self._slug(category)}.level",
                    "region",
                    "regional_infrastructure",
                    "level",
                    "region_id",
                    "level",
                    filter_field="category",
                    filter_value=category,
                    aggregation="mean",
                    sample_interval_minutes=10_080,
                )
                for category in categories
            )
        return defaults

    @staticmethod
    def _defaults_cache_key(state: GameState) -> tuple[Any, ...]:
        contributing_tables = (
            "history_indicator_definitions",
            "countries",
            "resource_ledger",
            "country_governments",
            "political_parties",
            "research_tracks",
            "countries_treaties",
            "countries_wars",
            "domestic_production",
            "regions",
            "countries_relations",
            "units",
            "strategic_weapons",
            "regional_infrastructure",
        )
        return (
            id(state),
            *(
                (name in state.tables, int(state.table_revisions.get(name, 0)))
                for name in contributing_tables
            ),
        )

    def _ensure_defaults(self, state: GameState) -> None:
        table = state.tables.get("history_indicator_definitions")
        if table is None:
            return
        defaults_key = self._defaults_cache_key(state)
        if table.height > 0 and self._defaults_key == defaults_key:
            return
        existing = (
            {str(v or "") for v in table.get_column("id").to_list()}
            if "id" in table.columns
            else set()
        )
        defaults = [
            *self._default_country_definitions(state),
            *self._default_economy_politics_definitions(state),
            *self._default_treaty_war_production_definitions(state),
            *self._default_region_and_infra_definitions(state, include_infra=False),
            *self._default_relations_and_military_definitions(state),
        ]
        missing = [row for row in defaults if row["id"] not in existing]
        if missing:
            state.update_table(
                "history_indicator_definitions", self._append(table, missing)
            )
        self._defaults_key = self._defaults_cache_key(state)

    @staticmethod
    def _definition(
        indicator_id: str,
        subject_type: str,
        source_table: str,
        source_field: str,
        subject_id_field: str,
        unit: str,
        *,
        related_id_field: str = "",
        aggregation: str = "last",
        derivation: str = "",
        filter_field: str = "",
        filter_value: str = "",
        sample_interval_minutes: int = 1440,
        retention_window_minutes: int = 5_256_000,
        max_samples_per_series: int = 3650,
    ) -> dict[str, Any]:
        return {
            "id": indicator_id,
            "subject_type": subject_type,
            "source_table": source_table,
            "source_field": source_field,
            "subject_id_field": subject_id_field,
            "related_id_field": related_id_field,
            "unit": unit,
            "sample_interval_minutes": sample_interval_minutes,
            "retention_window_minutes": retention_window_minutes,
            "max_samples_per_series": max_samples_per_series,
            "aggregation": aggregation,
            "derivation": derivation,
            "filter_field": filter_field,
            "filter_value": filter_value,
            "missing_data_policy": "mark_gap",
            "enabled": True,
            "schema_version": 1,
        }

    def _select_active_definitions(
        self,
        state: GameState,
        enabled: list[dict[str, Any]],
        series_table: pl.DataFrame,
        changed_tables: set[str],
        now: int,
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        initial = not series_table.height
        next_due_by_indicator = {
            str(row["indicator_id"]): int(row["next_sample_at_minute"] or 0)
            for row in series_table.group_by("indicator_id")
            .agg(pl.col("next_sample_at_minute").min())
            .to_dicts()
        }
        previous_fingerprints = state.globals.get("history_source_fingerprints", {})
        current_fingerprints = dict(previous_fingerprints)
        fp_cache: dict[tuple[str, tuple[str, ...]], str] = {}
        definition_changed = "history_indicator_definitions" in changed_tables
        active_definitions: list[dict[str, Any]] = []
        for definition in enabled:
            dependencies = self._definition_sources(definition)
            indicator = str(definition.get("id") or "")
            next_due = next_due_by_indicator.get(indicator)
            next_due_minute = next_due if next_due is not None else (2**63 - 1)
            if (
                not initial
                and not definition_changed
                and not (dependencies & changed_tables)
                and now < next_due_minute
            ):
                continue
            fingerprint = self._observation_fingerprint(state, definition, fp_cache)
            if fingerprint is not None:
                current_fingerprints[indicator] = fingerprint
                # Infrastructure rewrites regional capacity every tick. Those
                # revisions must not remeasure unchanged population indicators.
                if (
                    not initial
                    and not definition_changed
                    and now < next_due_minute
                    and previous_fingerprints.get(indicator) == fingerprint
                ):
                    continue
            active_definitions.append(definition)
        return active_definitions, current_fingerprints

    @staticmethod
    def _build_infra_category_cache(
        state: GameState, active_definitions: list[dict[str, Any]]
    ) -> tuple[dict[str, list[tuple[Any, ...]]] | None, list[str]]:
        cat_count = sum(
            1
            for d in active_definitions
            if str(d.get("source_table") or "") == "regional_infrastructure"
            and str(d.get("filter_field") or "") == "category"
            and not str(d.get("derivation") or "")
        )
        if cat_count <= 1:
            return None, []
        infra_table = state.tables.get("regional_infrastructure")
        if (
            infra_table is None
            or infra_table.is_empty()
            or "category" not in infra_table.columns
        ):
            return None, []
        infra_cols = list(infra_table.columns)
        cat_idx = infra_cols.index("category")
        infra_cache: dict[str, list[tuple[Any, ...]]] = {}
        for row in infra_table.iter_rows(named=False):
            infra_cache.setdefault(str(row[cat_idx] or ""), []).append(row)
        return infra_cache, infra_cols

    @staticmethod
    def _prepare_measured_frame(
        values: Mapping[str, float | None], kinds: dict[str, str]
    ) -> pl.DataFrame:
        measured_schema = {
            "subject_id": pl.Utf8,
            "value": pl.Float64,
            "value_kind": pl.Utf8,
            "_in_values": pl.Boolean,
        }
        if not values:
            return pl.DataFrame(schema=measured_schema)
        subj_ids = list(values.keys())
        return pl.DataFrame(
            {
                "subject_id": subj_ids,
                "value": [float(v) if v is not None else None for v in values.values()],
                "value_kind": [kinds.get(sid, "authoritative") for sid in subj_ids],
                "_in_values": [True] * len(subj_ids),
            },
            schema=measured_schema,
        )

    @staticmethod
    def _build_definition_updates(
        definition: dict[str, Any],
        values: Mapping[str, float | None],
        kinds: dict[str, str],
        def_series: pl.DataFrame,
        now: int,
        tick: int,
        source_rev: int,
        snapshots_schema: pl.Schema,
        series_schema: pl.Schema,
        snapshot_defaults: dict[str, Any],
        series_defaults: dict[str, Any],
    ) -> tuple[pl.DataFrame, pl.DataFrame, list[str]] | None:
        if not values and def_series.is_empty():
            return None
        indicator_id = str(definition.get("id") or "")
        interval = max(1, int(definition.get("sample_interval_minutes") or 1440))
        subject_type = str(definition.get("subject_type") or "world")
        unit_str = str(definition.get("unit") or "")
        missing_omit = (
            str(definition.get("missing_data_policy") or "mark_gap") == "omit"
        )
        next_boundary = HistorySystem._next_boundary(now, interval)
        measured_df = HistorySystem._prepare_measured_frame(values, kinds)

        existing_df = def_series.select(
            [
                "id",
                "subject_id",
                "next_sample_at_minute",
                "latest_value",
                "sample_count",
                "last_compacted_at_minute",
                "source_revision",
            ]
        )
        joined = measured_df.join(
            existing_df, on="subject_id", how="full", coalesce=True
        )

        is_new = pl.col("id").is_null()
        in_values = pl.col("_in_values").fill_null(False)
        is_removed = (
            (~is_new)
            & (~in_values)
            & pl.lit(missing_omit)
            & pl.col("latest_value").is_not_null()
        )
        due = is_new | (pl.lit(now) >= pl.col("next_sample_at_minute").fill_null(0))
        prev_val = pl.col("latest_value")
        curr_val = pl.col("value")
        both_null = prev_val.is_null() & curr_val.is_null()
        both_present = (
            prev_val.is_not_null()
            & curr_val.is_not_null()
            & prev_val.is_not_nan()
            & curr_val.is_not_nan()
        )
        both_finite = prev_val.is_finite() & curr_val.is_finite()
        tol = pl.max_horizontal(
            pl.lit(1e-12) * pl.max_horizontal(prev_val.abs(), curr_val.abs()),
            pl.lit(1e-12),
        )
        same_val = both_null | (
            both_present
            & (
                (prev_val == curr_val)
                | (both_finite & ((prev_val - curr_val).abs() <= tol))
            )
        )
        changed = is_new | (~same_val)
        emit_pass1 = (~(curr_val.is_null() & pl.lit(missing_omit))) & (due | changed)

        eff_removed = (~emit_pass1) & is_removed
        filtered = (
            joined.filter(emit_pass1 | is_removed)
            .with_columns(eff_removed.alias("_eff_removed"))
            .sort(["_eff_removed", "subject_id"])
        )
        if filtered.is_empty():
            return None
        eff_value = (
            pl.when(eff_removed)
            .then(pl.lit(None, dtype=pl.Float64))
            .otherwise(curr_val)
        )
        eff_boundary = (
            pl.when(eff_removed)
            .then(pl.lit("entity_removed"))
            .when(is_new)
            .then(pl.lit("initial"))
            .when(due)
            .then(pl.lit("interval"))
            .otherwise(pl.lit("change"))
        )
        eff_kind = (
            pl.when(eff_removed)
            .then(pl.lit("authoritative"))
            .otherwise(pl.col("value_kind").fill_null("authoritative"))
        )
        eff_confidence = (
            pl.when(eff_kind == "derived").then(pl.lit(0.9)).otherwise(pl.lit(1.0))
        )
        eff_completeness = (
            pl.when(eff_value.is_not_null())
            .then(pl.lit("complete"))
            .otherwise(pl.lit("missing"))
        )
        eff_next_sample = (
            pl.when(eff_removed)
            .then(pl.col("next_sample_at_minute").fill_null(0))
            .when(due)
            .then(pl.lit(next_boundary))
            .otherwise(pl.col("next_sample_at_minute").fill_null(0))
        )
        eff_sample_count = pl.col("sample_count").fill_null(0) + 1
        pass1_compacted = (
            pl.when(
                pl.col("last_compacted_at_minute").is_null()
                | (pl.col("last_compacted_at_minute") == 0)
            )
            .then(pl.lit(now))
            .otherwise(pl.col("last_compacted_at_minute"))
        )
        eff_last_compacted = (
            pl.when(eff_removed)
            .then(pl.col("last_compacted_at_minute").fill_null(0))
            .otherwise(pass1_compacted)
        )
        eff_source_rev = (
            pl.when(eff_removed)
            .then(pl.col("source_revision").fill_null(source_rev))
            .otherwise(pl.lit(source_rev))
        )
        snap_id_expr = pl.format(
            "history:{}:{}:{}:{}:{}",
            pl.lit(indicator_id),
            pl.lit(subject_type),
            pl.col("subject_id"),
            pl.lit(now),
            pl.lit(tick),
        )
        series_id_expr = pl.format(
            "{}:{}:{}",
            pl.lit(subject_type),
            pl.col("subject_id"),
            pl.lit(indicator_id),
        )

        computed = filtered.with_columns(
            [
                snap_id_expr.alias("_snap_id"),
                series_id_expr.alias("_series_id"),
                eff_value.alias("_value"),
                eff_boundary.alias("_boundary"),
                eff_confidence.alias("_confidence"),
                eff_completeness.alias("_completeness"),
                eff_kind.alias("_value_kind"),
                eff_next_sample.alias("_next_sample"),
                eff_sample_count.alias("_sample_count"),
                eff_last_compacted.alias("_last_compacted"),
                eff_source_rev.alias("_source_revision"),
            ]
        )

        snap_const = {
            "subject_type": subject_type,
            "indicator_id": indicator_id,
            "unit": unit_str,
            "game_minute": now,
            "tick": tick,
        }
        snap_map = {
            "id": pl.col("_snap_id"),
            "subject_id": pl.col("subject_id"),
            "value": pl.col("_value"),
            "source_boundary": pl.col("_boundary"),
            "confidence": pl.col("_confidence"),
            "completeness": pl.col("_completeness"),
            "value_kind": pl.col("_value_kind"),
        }
        snap_exprs = [
            (
                snap_map[col]
                if col in snap_map
                else pl.lit(snap_const.get(col, snapshot_defaults.get(col)))
            )
            .cast(dtype)
            .alias(col)
            for col, dtype in snapshots_schema.items()
        ]
        snap_df = computed.select(snap_exprs)

        series_const = {
            "subject_type": subject_type,
            "indicator_id": indicator_id,
            "unit": unit_str,
            "last_sample_minute": now,
            "last_sample_tick": tick,
            "schema_version": 1,
        }
        series_map = {
            "id": pl.col("_series_id"),
            "subject_id": pl.col("subject_id"),
            "latest_value": pl.col("_value"),
            "latest_snapshot_id": pl.col("_snap_id"),
            "latest_source_boundary": pl.col("_boundary"),
            "latest_confidence": pl.col("_confidence"),
            "latest_value_kind": pl.col("_value_kind"),
            "next_sample_at_minute": pl.col("_next_sample"),
            "sample_count": pl.col("_sample_count"),
            "last_compacted_at_minute": pl.col("_last_compacted"),
            "completeness": pl.col("_completeness"),
            "source_revision": pl.col("_source_revision"),
        }
        series_exprs = [
            (
                series_map[col]
                if col in series_map
                else pl.lit(series_const.get(col, series_defaults.get(col)))
            )
            .cast(dtype)
            .alias(col)
            for col, dtype in series_schema.items()
        ]
        series_df = computed.select(series_exprs)
        return snap_df, series_df, computed.get_column("_series_id").to_list()

    def _record_observations(self, state: GameState) -> None:
        definitions = state.tables.get("history_indicator_definitions")
        series_table = state.tables.get("history_series_state")
        snapshots_table = state.tables.get("history_snapshots")
        if definitions is None or series_table is None or snapshots_table is None:
            return
        # Static scenario facts are seeded once for new games, never sampled as live simulation state.
        enabled = [
            row
            for row in definitions.to_dicts()
            if row.get("enabled", True)
            and str(row.get("id") or "") not in _HISTORICAL_COUNTRY_INDICATOR_IDS
        ]
        if not enabled:
            return
        previous_revisions = state.globals.get("history_source_revisions")
        previous_revisions = (
            previous_revisions if isinstance(previous_revisions, dict) else {}
        )
        current_revisions = {
            name: int(state.table_revisions.get(name, 0)) for name in _TABLES_READ
        }
        changed_tables = {
            name
            for name, revision in current_revisions.items()
            if previous_revisions.get(name) != revision
        }
        now = int(state.time.total_minutes)
        tick = int(state.globals.get("tick", 0))
        active_definitions, current_fingerprints = self._select_active_definitions(
            state, enabled, series_table, changed_tables, now
        )
        active_ids = [
            str(definition.get("id") or "") for definition in active_definitions
        ]
        if not active_ids:
            state.globals["history_source_revisions"] = current_revisions
            state.globals["history_source_fingerprints"] = current_fingerprints
            return

        affected_series = series_table.filter(pl.col("indicator_id").is_in(active_ids))
        snapshot_defaults = self._row_defaults(state, "history_snapshots")
        series_defaults = self._row_defaults(state, "history_series_state")
        infra_cache, infra_cols = self._build_infra_category_cache(
            state, active_definitions
        )

        snap_frames: list[pl.DataFrame] = []
        series_frames: list[pl.DataFrame] = []
        updated_series_ids: set[str] = set()

        for definition in active_definitions:
            source_table = str(definition.get("source_table") or "")
            if (
                infra_cache is not None
                and source_table == "regional_infrastructure"
                and str(definition.get("filter_field") or "") == "category"
                and not str(definition.get("derivation") or "")
            ):
                values, kinds = self._measure_cached_category_rows(
                    definition, infra_cache, infra_cols
                )
            else:
                values, kinds = self._measure_definition(state, definition)
            indicator_id = str(definition.get("id") or "")
            subject_type = str(definition.get("subject_type") or "world")
            def_series = affected_series.filter(
                (pl.col("indicator_id") == indicator_id)
                & (pl.col("subject_type") == subject_type)
            )
            result = self._build_definition_updates(
                definition=definition,
                values=values,
                kinds=kinds,
                def_series=def_series,
                now=now,
                tick=tick,
                source_rev=int(state.table_revisions.get(source_table, 0)),
                snapshots_schema=snapshots_table.schema,
                series_schema=series_table.schema,
                snapshot_defaults=snapshot_defaults,
                series_defaults=series_defaults,
            )
            if result is not None:
                snap_df, series_df, ids = result
                snap_frames.append(snap_df)
                series_frames.append(series_df)
                updated_series_ids.update(ids)

        if snap_frames:
            state.update_table(
                "history_snapshots",
                pl.concat([snapshots_table, *snap_frames], how="vertical"),
            )
        if series_frames:
            untouched = series_table.filter(
                ~pl.col("id").is_in(list(updated_series_ids))
            )
            state.update_table(
                "history_series_state",
                pl.concat([untouched, *series_frames], how="vertical").sort("id"),
            )
        if snap_frames:
            self._compact(state, enabled, updated_series_ids, now)
        state.globals["history_series_snapshot_revision"] = int(
            state.table_revisions.get("history_snapshots", 0)
        )
        state.globals["history_source_fingerprints"] = current_fingerprints
        state.globals["history_source_revisions"] = current_revisions

    @staticmethod
    def _cached_frame_fingerprint(
        fp_cache: dict[tuple[str, tuple[str, ...]], str] | None,
        table_name: str,
        table: pl.DataFrame,
        columns: list[str],
    ) -> str:
        if fp_cache is None:
            return frame_fingerprint(table, columns)
        key = (table_name, tuple(columns))
        cached = fp_cache.get(key)
        if cached is None:
            cached = frame_fingerprint(table, columns)
            fp_cache[key] = cached
        return cached

    @staticmethod
    def _observation_fingerprint(
        state: GameState,
        definition: dict[str, Any],
        fp_cache: dict[tuple[str, tuple[str, ...]], str] | None = None,
    ) -> str | None:
        derivation = str(definition.get("derivation") or "")
        table_name = str(definition.get("source_table") or "")
        table = state.tables.get(table_name)
        if table is None:
            return None
        if derivation == "overall_relations":
            countries = state.tables.get("countries")
            if countries is None or "id" not in countries.columns:
                return None
            if not {"source", "target", "value"}.issubset(table.columns):
                return None
            relation_fp = HistorySystem._cached_frame_fingerprint(
                fp_cache, table_name, table, ["source", "target", "value"]
            )
            country_fp = HistorySystem._cached_frame_fingerprint(
                fp_cache, "countries", countries, ["id"]
            )
            return f"{country_fp}:{relation_fp}"
        derivation_columns: dict[str, tuple[str, ...]] = {
            "budget_balance": ("id", "total_annual_revenue", "total_annual_expense"),
            "resource_balance": ("country_id", "game_resource_id", "balance_usd"),
            "resource_coverage": ("country_id", "consumption_usd", "balance_usd"),
            "conventional_forces": (
                "id",
                "owner",
                "country_id",
                "unit_type",
                "strength",
            ),
        }
        if derivation in {"region_population", "country_population"}:
            identity = "id" if derivation == "region_population" else "owner"
            columns = [
                identity,
                *[
                    name
                    for name in ("pop_14", "pop_15_64", "pop_65")
                    if name in table.columns
                ],
            ]
        elif derivation in derivation_columns:
            columns = [
                name for name in derivation_columns[derivation] if name in table.columns
            ]
        elif derivation:
            return None
        else:
            raw_cols = dict.fromkeys(
                str(definition.get(key) or "")
                for key in (
                    "source_field",
                    "subject_id_field",
                    "related_id_field",
                    "filter_field",
                )
            )
            columns = [name for name in raw_cols if name]
        if not columns or not set(columns).issubset(table.columns):
            return None
        return HistorySystem._cached_frame_fingerprint(
            fp_cache, table_name, table, columns
        )

    @staticmethod
    def _resolve_row_subject(
        subject_val: Any, related_val: Any, is_rel: bool
    ) -> str | None:
        subject = str(subject_val or "").strip()
        if not subject:
            return None
        if is_rel:
            related = str(related_val or "").strip()
            if not related:
                return None
            return "|".join(sorted((subject.upper(), related.upper())))
        return subject

    def _measure_cached_category_rows(
        self,
        definition: dict[str, Any],
        cache: dict[str, list[tuple[Any, ...]]],
        columns: list[str],
    ) -> tuple[dict[str, float], dict[str, str]]:
        """Measure a category-filtered definition from a pre-indexed row cache."""
        field = str(definition.get("source_field") or "")
        subject_field = str(definition.get("subject_id_field") or "")
        related_field = str(definition.get("related_id_field") or "")
        if not {field, subject_field}.issubset(set(columns)):
            return {}, {}
        rows = cache.get(str(definition.get("filter_value") or ""))
        if not rows:
            return {}, {}
        col_idx = {name: i for i, name in enumerate(columns)}
        field_index = col_idx[field]
        subject_index = col_idx[subject_field]
        related_index = col_idx.get(related_field) if related_field else None
        is_rel = definition.get("subject_type") == "relationship" and bool(
            related_field
        )
        aggregation = str(definition.get("aggregation") or "last").lower()
        grouped: dict[str, list[float]] = {}
        for row in rows:
            related_val = row[related_index] if related_index is not None else None
            subject = self._resolve_row_subject(row[subject_index], related_val, is_rel)
            if subject is None:
                continue
            sample = self._parse_numeric_sample(row[field_index], aggregation)
            if sample is not None:
                grouped.setdefault(subject, []).append(sample)
        values = {
            subject: self._aggregate(samples, aggregation)
            for subject, samples in grouped.items()
        }
        return values, dict.fromkeys(values, "authoritative")

    def _region_population(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        table = state.tables.get("regions")
        if table is None:
            return {}, {}
        fields = [
            name for name in ("pop_14", "pop_15_64", "pop_65") if name in table.columns
        ]
        values = {
            str(row[0]): sum(float(value or 0.0) for value in row[1:])
            for row in table.select(["id", *fields]).iter_rows(named=False)
            if row[0] is not None
        }
        return values, dict.fromkeys(values, "derived")

    def _measure_definition(
        self, state: GameState, definition: dict[str, Any]
    ) -> tuple[dict[str, float], dict[str, str]]:
        derivation = str(definition.get("derivation") or "")
        handlers: dict[
            str, Callable[[GameState], tuple[dict[str, float], dict[str, str]]]
        ] = {
            "overall_relations": self._country_overall_relations,
            "gdp_per_capita": self._gdp_per_capita,
            "country_population": self._country_population,
            "region_population": self._region_population,
            "budget_balance": self._country_budget_balance,
            "resource_balance": self._country_resource_balance,
            "resource_coverage": self._resource_coverage,
            "treaty_membership_count": self._treaty_membership_count,
            "active_war_count": self._active_war_count,
            "ruling_party_support": self._ruling_party_support,
        }
        if derivation in handlers:
            return handlers[derivation](state)
        if derivation == "conventional_forces":
            return self._country_conventional_forces(state, definition)
        return self._measure_table_definition(state, definition)

    @staticmethod
    def _parse_numeric_sample(value: Any, aggregation: str) -> float | None:
        if aggregation == "count":
            return 1.0
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    def _measure_table_definition(
        self, state: GameState, definition: dict[str, Any]
    ) -> tuple[dict[str, float], dict[str, str]]:

        table = state.tables.get(str(definition.get("source_table") or ""))
        if table is None or table.is_empty():
            return {}, {}
        field = str(definition.get("source_field") or "")
        subject_field = str(definition.get("subject_id_field") or "")
        related_field = str(definition.get("related_id_field") or "")
        filter_field = str(definition.get("filter_field") or "")
        filter_value = str(definition.get("filter_value") or "")
        if not {field, subject_field}.issubset(table.columns):
            return {}, {}
        aggregation = str(definition.get("aggregation") or "last").lower()
        grouped: dict[str, list[float]] = {}
        # World tables contain many unrelated columns; materializing those for
        # every indicator dominated live simulation ticks on the full world.
        columns = list(
            dict.fromkeys(
                name
                for name in (field, subject_field, related_field, filter_field)
                if name and name in table.columns
            )
        )
        column_indices = {name: index for index, name in enumerate(columns)}
        field_index = column_indices[field]
        subject_index = column_indices[subject_field]
        related_index = column_indices.get(related_field)
        filter_index = column_indices.get(filter_field)
        if filter_field and filter_index is None and filter_value:
            return {}, {}
        is_rel = definition.get("subject_type") == "relationship" and bool(
            related_field
        )
        for row in table.select(columns).iter_rows(named=False):
            if (
                filter_index is not None
                and str(row[filter_index] or "") != filter_value
            ):
                continue
            related_val = row[related_index] if related_index is not None else None
            subject = self._resolve_row_subject(row[subject_index], related_val, is_rel)
            if subject is None:
                continue
            sample = self._parse_numeric_sample(row[field_index], aggregation)
            if sample is not None:
                grouped.setdefault(subject, []).append(sample)
        values = {
            subject: self._aggregate(samples, aggregation)
            for subject, samples in grouped.items()
        }
        return values, dict.fromkeys(values, "authoritative")

    def _country_budget_balance(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        countries = state.tables.get("countries")
        required = {"id", "total_annual_revenue", "total_annual_expense"}
        if countries is None or not required.issubset(countries.columns):
            return {}, {}

        values: dict[str, float] = {}
        for country_id, revenue, expense in countries.select(
            ["id", "total_annual_revenue", "total_annual_expense"]
        ).iter_rows(named=False):
            country = self._tag(country_id)
            if not country or revenue is None or expense is None:
                continue
            try:
                balance = float(revenue) - float(expense)
            except (TypeError, ValueError):
                continue
            if math.isfinite(balance):
                values[country] = balance
        return values, dict.fromkeys(values, "derived")

    def _parse_relation_pairs(
        self, relations: pl.DataFrame, known_countries: set[str]
    ) -> dict[tuple[str, str], float] | None:
        relation_values: dict[tuple[str, str], float] = {}
        for source_value, target_value, relation_value in relations.select(
            ["source", "target", "value"]
        ).iter_rows(named=False):
            source = self._tag(source_value)
            target = self._tag(target_value)
            if (
                source not in known_countries
                or target not in known_countries
                or source == target
            ):
                continue
            pair = (source, target)
            if pair in relation_values or relation_value is None:
                return None
            try:
                numeric_value = float(relation_value)
            except (TypeError, ValueError):
                return None
            if not math.isfinite(numeric_value):
                return None
            relation_values[pair] = numeric_value
        return relation_values

    def _country_overall_relations(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        countries = state.tables.get("countries")
        relations = state.tables.get("countries_relations")
        if countries is None or relations is None or "id" not in countries.columns:
            return {}, {}
        if not {"source", "target", "value"}.issubset(relations.columns):
            return {}, {}

        country_ids = sorted(
            {self._tag(value) for value in countries.get_column("id").to_list()} - {""}
        )
        if not country_ids:
            return {}, {}
        if len(country_ids) == 1:
            return {country_ids[0]: 100.0}, {country_ids[0]: "derived"}

        relation_values = self._parse_relation_pairs(relations, set(country_ids))
        if relation_values is None:
            return {}, {}

        expected_pair_count = len(country_ids) * (len(country_ids) - 1)
        if len(relation_values) != expected_pair_count:
            return {}, {}

        values = {
            source: sum(
                relation_values[(source, target)]
                for target in country_ids
                if target != source
            )
            / (len(country_ids) - 1)
            for source in country_ids
        }
        return values, dict.fromkeys(values, "derived")

    @staticmethod
    def _aggregate(values: list[float], aggregation: str) -> float:
        if aggregation == "sum" or aggregation == "count":
            return float(sum(values))
        if aggregation == "mean":
            return float(sum(values) / len(values)) if values else 0.0
        if aggregation == "max":
            return float(max(values)) if values else 0.0
        return float(values[-1])

    def _gdp_per_capita(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        countries = state.tables.get("countries")
        regions = state.tables.get("regions")
        if countries is None or regions is None or "gdp" not in countries.columns:
            return {}, {}
        owner_field = (
            "owner"
            if "owner" in regions.columns
            else "owner_tag"
            if "owner_tag" in regions.columns
            else ""
        )
        population_fields = [
            name
            for name in ("pop_14", "pop_15_64", "pop_65")
            if name in regions.columns
        ]
        if not owner_field or not population_fields:
            return {}, {}
        population: dict[str, float] = {}
        for row in regions.select([owner_field, *population_fields]).iter_rows(
            named=False
        ):
            owner = str(row[0] or "").strip().upper()
            if not owner:
                continue
            population[owner] = population.get(owner, 0.0) + sum(
                float(value or 0.0) for value in row[1:]
            )
        values: dict[str, float] = {}
        for country_value, gdp_value in countries.select(["id", "gdp"]).iter_rows(
            named=False
        ):
            country = str(country_value or "").strip().upper()
            people = population.get(country, 0.0)
            try:
                gdp = float(gdp_value)
            except (TypeError, ValueError):
                continue
            if country and people > 0 and math.isfinite(gdp):
                values[country] = gdp / people
        return values, dict.fromkeys(values, "derived")

    def _country_population(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        regions = state.tables.get("regions")
        if regions is None or "owner" not in regions.columns:
            return {}, {}
        fields = [
            name
            for name in ("pop_14", "pop_15_64", "pop_65")
            if name in regions.columns
        ]
        if not fields:
            return {}, {}
        totals: dict[str, float] = {}
        for row in regions.select(["owner", *fields]).iter_rows(named=False):
            owner = self._tag(row[0])
            if owner:
                totals[owner] = totals.get(owner, 0.0) + sum(
                    float(value or 0.0) for value in row[1:]
                )
        return totals, dict.fromkeys(totals, "derived")

    def _resource_coverage(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        ledger = state.tables.get("resource_ledger")
        if ledger is None or not {
            "country_id",
            "consumption_usd",
            "balance_usd",
        }.issubset(ledger.columns):
            return {}, {}
        totals: dict[str, list[float]] = {}
        for country_id, consumption_usd, balance_usd in ledger.select(
            ["country_id", "consumption_usd", "balance_usd"]
        ).iter_rows(named=False):
            country = self._tag(country_id)
            if not country:
                continue
            values = totals.setdefault(country, [0.0, 0.0])
            values[0] += max(0.0, float(consumption_usd or 0.0))
            balance = float(balance_usd or 0.0)
            if balance < 0:
                values[1] += abs(balance)
        coverage = {
            country: 1.0
            if consumption <= 0
            else max(0.0, min(1.0, 1.0 - shortage / consumption))
            for country, (consumption, shortage) in totals.items()
        }
        return coverage, dict.fromkeys(coverage, "derived")

    def _country_resource_balance(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        ledger = state.tables.get("resource_ledger")
        if ledger is None or not {"country_id", "balance_usd"}.issubset(ledger.columns):
            return {}, {}

        totals: dict[str, float] = {}
        incomplete: set[str] = set()
        for country_value, balance_value in ledger.select(
            ["country_id", "balance_usd"]
        ).iter_rows(named=False):
            country = self._tag(country_value)
            if not country:
                continue
            try:
                balance = float(balance_value)
            except (TypeError, ValueError):
                incomplete.add(country)
                continue
            if not math.isfinite(balance):
                incomplete.add(country)
                continue
            totals[country] = totals.get(country, 0.0) + balance

        # A country-wide balance is meaningful only when every recorded resource row has a value.
        values = {
            country: value
            for country, value in totals.items()
            if country not in incomplete
        }
        return values, dict.fromkeys(values, "derived")

    def _country_conventional_forces(
        self,
        state: GameState,
        definition: dict[str, Any],
    ) -> tuple[dict[str, float], dict[str, str]]:
        units = state.tables.get("units")
        subject_field = str(definition.get("subject_id_field") or "")
        if units is None or not {subject_field, "unit_type", "strength"}.issubset(
            units.columns
        ):
            return {}, {}

        totals: dict[str, float] = {}
        incomplete: set[str] = set()
        for country_value, unit_type, strength_value in units.select(
            [subject_field, "unit_type", "strength"]
        ).iter_rows(named=False):
            country = self._tag(country_value)
            normalized_type = str(unit_type or "").strip()
            if not country:
                continue
            totals.setdefault(country, 0.0)
            if not normalized_type:
                incomplete.add(country)
                continue
            if self._is_strategic_unit(normalized_type):
                continue
            try:
                strength = float(strength_value)
            except (TypeError, ValueError):
                incomplete.add(country)
                continue
            if not math.isfinite(strength):
                incomplete.add(country)
                continue
            totals[country] = totals.get(country, 0.0) + strength

        # The OpenPower conventional-force aggregate follows the military panel's strategic-unit split.
        values = {
            country: value
            for country, value in totals.items()
            if country not in incomplete
        }
        return values, dict.fromkeys(values, "derived")

    @staticmethod
    def _is_strategic_unit(unit_type: Any) -> bool:
        normalized = str(unit_type or "").casefold()
        return any(
            token in normalized
            for token in ("strategic", "missile", "rocket", "nuclear")
        )

    def _treaty_membership_count(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        treaties = state.tables.get("countries_treaties")
        if treaties is None or "members" not in treaties.columns:
            return {}, {}
        counts: dict[str, float] = {}
        has_status = "status" in treaties.columns
        cols = ["members", "status"] if has_status else ["members"]
        for row in treaties.select(cols).iter_rows(named=False):
            members = row[0] or []
            status = row[1] if has_status else "active"
            if str(status or "active").strip().lower() != "active":
                continue
            if isinstance(members, str):
                try:
                    members = json.loads(members)
                except (TypeError, ValueError):
                    members = []
            if isinstance(members, (list, tuple, set)):
                for country in {self._tag(item) for item in members if self._tag(item)}:
                    counts[country] = counts.get(country, 0.0) + 1.0
        return counts, dict.fromkeys(counts, "derived")

    def _active_war_count(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        wars = state.tables.get("countries_wars")
        if wars is None or not {"side_a", "side_b", "status"}.issubset(wars.columns):
            return {}, {}
        counts: dict[str, float] = {}
        for status, side_a, side_b in wars.select(
            ["status", "side_a", "side_b"]
        ).iter_rows(named=False):
            if str(status or "active").strip().lower() != "active":
                continue
            for side in (side_a or [], side_b or []):
                if isinstance(side, str):
                    try:
                        side = json.loads(side)
                    except (TypeError, ValueError):
                        side = [side]
                if isinstance(side, (list, tuple, set)):
                    for country in {
                        self._tag(item) for item in side if self._tag(item)
                    }:
                        counts[country] = counts.get(country, 0.0) + 1.0
        return counts, dict.fromkeys(counts, "derived")

    def _ruling_party_support(
        self, state: GameState
    ) -> tuple[dict[str, float], dict[str, str]]:
        parties = state.tables.get("political_parties")
        if parties is None or not {"country_id", "party_id", "support_share"}.issubset(
            parties.columns
        ):
            return {}, {}
        government_table = state.tables.get("country_governments")
        ruling_by_country: dict[str, str] = {}
        if government_table is not None and {"country_id", "ruling_party_id"}.issubset(
            government_table.columns
        ):
            ruling_by_country = {
                self._tag(cid): str(rpid or "").strip().casefold()
                for cid, rpid in government_table.select(
                    ["country_id", "ruling_party_id"]
                ).iter_rows(named=False)
            }
        has_is_ruling = "is_ruling" in parties.columns
        party_cols = (
            ["country_id", "party_id", "support_share", "is_ruling"]
            if has_is_ruling
            else ["country_id", "party_id", "support_share"]
        )
        rows: dict[str, float] = {}
        for row in parties.select(party_cols).iter_rows(named=False):
            country = self._tag(row[0])
            party = str(row[1] or "").strip().casefold()
            is_ruling = bool(row[3]) if has_is_ruling else False
            if country and (
                party == ruling_by_country.get(country)
                or (not ruling_by_country.get(country) and is_ruling)
            ):
                value = float(row[2] or 0.0)
                if math.isfinite(value):
                    rows[country] = value
        return rows, dict.fromkeys(rows, "derived")

    def _record_journal_events(self, state: GameState) -> None:
        table = state.tables.get("history_events")
        if table is None:
            return
        records = state.journal.domain_events
        cursor = int(state.globals.get("history_journal_cursor", 0))
        if cursor > len(records):
            cursor = len(records)
        existing = (
            {str(v or "") for v in table.get_column("id").to_list()}
            if "id" in table.columns
            else set()
        )
        additions: list[dict[str, Any]] = []
        for record in records[cursor:]:
            event_id = str(record.get("event_id") or "")
            if not event_id or f"journal:{event_id}" in existing:
                continue
            raw_payload = record.get("payload")
            payload: dict[str, Any] = (
                raw_payload if isinstance(raw_payload, dict) else {}
            )
            related = self._country_ids(payload)
            country = next(
                (
                    self._tag(payload.get(key))
                    for key in (
                        "country_id",
                        "country_tag",
                        "source_country_tag",
                        "attacker_tag",
                    )
                    if payload.get(key)
                ),
                "",
            )
            subject_type = (
                "country"
                if country
                else "region"
                if payload.get("region_id")
                else "world"
            )
            subject_id = country or str(payload.get("region_id") or "world")
            minute = int(
                record.get("game_minute")
                or self._event_minute(payload, int(state.time.total_minutes))
            )
            row = self._row_defaults(state, "history_events")
            row.update(
                {
                    "id": f"journal:{event_id}",
                    "event_type": str(record.get("event_type") or "DomainEvent"),
                    "subject_type": subject_type,
                    "subject_id": subject_id,
                    "related_country_ids_json": json.dumps(
                        sorted(related), separators=(",", ":")
                    ),
                    "region_id": int(payload.get("region_id") or 0),
                    "title": self._humanize(
                        str(record.get("event_type") or "Domain event")
                    ),
                    "details_json": json.dumps(
                        payload, sort_keys=True, separators=(",", ":"), default=str
                    ),
                    "source_type": str(record.get("source") or "simulation"),
                    "source_id": event_id,
                    "cause_source_type": str(
                        payload.get("cause_source_type")
                        or payload.get("source_type")
                        or ""
                    ),
                    "cause_source_id": str(
                        payload.get("cause_source_id") or payload.get("source_id") or ""
                    ),
                    "game_minute": minute,
                    "tick": int(record.get("tick") or state.globals.get("tick", 0)),
                    "confidence": 1.0,
                    "completeness": "authoritative",
                    "schema_version": 1,
                }
            )
            additions.append(row)
            existing.add(f"journal:{event_id}")
        state.globals["history_journal_cursor"] = len(records)
        if additions:
            state.update_table("history_events", self._append(table, additions))

    def _record_economic_causes(self, state: GameState) -> None:
        causes = state.tables.get("economic_cause_records")
        events = state.tables.get("history_events")
        if causes is None or events is None or causes.is_empty():
            return
        previous_revision = int(
            state.globals.get("history_economic_cause_revision", -1)
        )
        revision = int(state.table_revisions.get("economic_cause_records", 0))
        if revision == previous_revision:
            return
        known = (
            {str(v or "") for v in events.get_column("id").to_list()}
            if "id" in events.columns
            else set()
        )
        additions: list[dict[str, Any]] = []
        for cause in causes.to_dicts():
            cause_id = str(cause.get("id") or "")
            event_id = f"economic-cause:{cause_id}"
            if not cause_id or event_id in known:
                continue
            country = self._tag(cause.get("country_id"))
            row = self._row_defaults(state, "history_events")
            row.update(
                {
                    "id": event_id,
                    "event_type": "EconomicCauseRecorded",
                    "subject_type": "country",
                    "subject_id": country,
                    "related_country_ids_json": json.dumps(
                        [country] if country else []
                    ),
                    "title": f"{self._humanize(str(cause.get('indicator') or 'Economic'))} changed",
                    "details_json": json.dumps(
                        cause, sort_keys=True, separators=(",", ":"), default=str
                    ),
                    "source_type": str(cause.get("source_type") or "economic"),
                    "source_id": str(cause.get("source_id") or cause_id),
                    "cause_source_type": str(cause.get("source_type") or ""),
                    "cause_source_id": str(cause.get("source_id") or ""),
                    "game_minute": int(
                        cause.get("game_minute") or state.time.total_minutes
                    ),
                    "tick": int(state.globals.get("tick", 0)),
                    "confidence": float(cause.get("confidence") or 1.0),
                    "completeness": str(cause.get("completeness") or "complete"),
                    "schema_version": 1,
                }
            )
            additions.append(row)
            known.add(event_id)
        state.globals["history_economic_cause_revision"] = revision
        if additions:
            state.update_table("history_events", self._append(events, additions))

    def _compact(
        self,
        state: GameState,
        definitions: list[dict[str, Any]],
        touched_keys: set[str],
        now: int,
    ) -> None:
        snapshots = state.tables.get("history_snapshots")
        series_table = state.tables.get("history_series_state")
        if (
            snapshots is None
            or snapshots.is_empty()
            or series_table is None
            or not touched_keys
        ):
            return
        definition_by_id = {str(row.get("id") or ""): row for row in definitions}
        limits = pl.DataFrame(
            [
                {
                    "indicator_id": indicator_id,
                    "_sample_cap": max(
                        1, int(definition.get("max_samples_per_series") or 3650)
                    ),
                    "_retention": max(
                        1, int(definition.get("retention_window_minutes") or 5_256_000)
                    ),
                }
                for indicator_id, definition in definition_by_id.items()
            ],
            schema={
                "indicator_id": pl.Utf8,
                "_sample_cap": pl.Int64,
                "_retention": pl.Int64,
            },
        )
        # Check thresholds in columns before materializing full series rows.
        # Skip full-row conversion when no series has reached either threshold.
        candidates = (
            series_table.select(
                "id", "indicator_id", "sample_count", "last_compacted_at_minute"
            )
            .filter(pl.col("id").is_in(sorted(touched_keys)))
            .join(limits, on="indicator_id", how="left")
            .filter(
                (
                    pl.col("sample_count").fill_null(0)
                    > pl.col("_sample_cap").fill_null(3650) * 2
                )
                | (
                    int(now) - pl.col("last_compacted_at_minute").fill_null(0)
                    >= pl.col("_retention").fill_null(5_256_000)
                )
            )
        )
        compact_keys = set(candidates.get_column("id").to_list())
        if not compact_keys:
            return
        series_rows = series_table.to_dicts()
        series_by_key = {str(row.get("id") or ""): row for row in series_rows}

        key_expr = pl.concat_str(
            [pl.col("subject_type"), pl.col("subject_id"), pl.col("indicator_id")],
            separator="\u001f",
        )
        encoded_keys = {
            "\u001f".join(
                (
                    str(series_by_key[key].get("subject_type") or ""),
                    str(series_by_key[key].get("subject_id") or ""),
                    str(series_by_key[key].get("indicator_id") or ""),
                )
            )
            for key in compact_keys
        }
        affected_mask = key_expr.is_in(sorted(encoded_keys))
        affected = snapshots.filter(affected_mask)
        unaffected = snapshots.filter(~affected_mask)
        groups = affected.partition_by(
            ["subject_type", "subject_id", "indicator_id"],
            maintain_order=False,
            as_dict=True,
        )
        kept_groups: list[pl.DataFrame] = []
        for key in sorted(compact_keys):
            series_row = series_by_key[key]
            subject_type = str(series_row.get("subject_type") or "")
            subject_id = str(series_row.get("subject_id") or "")
            indicator_id = str(series_row.get("indicator_id") or "")
            group = groups.get(
                (subject_type, subject_id, indicator_id), snapshots.head(0)
            )
            definition = definition_by_id.get(indicator_id, {})
            cap = max(1, int(definition.get("max_samples_per_series") or 3650))
            retention = max(
                1, int(definition.get("retention_window_minutes") or 5_256_000)
            )
            compacted_group = self._compact_group(group, now, retention, cap)
            if compacted_group.height:
                kept_groups.append(compacted_group)
            series_row["sample_count"] = compacted_group.height
            series_row["last_compacted_at_minute"] = int(now)
        frames = [unaffected, *kept_groups]
        non_empty = [frame for frame in frames if frame.height]
        compacted = (
            pl.concat(non_empty, how="vertical") if non_empty else snapshots.head(0)
        )
        state.update_table("history_snapshots", compacted)
        state.update_table(
            "history_series_state", self._frame(series_table, series_rows)
        )

    @staticmethod
    def _compact_group(
        group: pl.DataFrame, now: int, retention: int, cap: int
    ) -> pl.DataFrame:
        recent = group.filter(pl.col("game_minute") >= int(now) - int(retention)).sort(
            ["game_minute", "tick", "id"]
        )
        if recent.height <= cap:
            return recent

        if cap <= 1:
            indices = [recent.height - 1]
        elif cap == 2:
            indices = [0, recent.height - 1]
        else:
            indices = sorted(
                {round(index * (recent.height - 1) / (cap - 1)) for index in range(cap)}
            )
        return (
            recent.with_row_index("_history_row_index")
            .filter(pl.col("_history_row_index").is_in(indices))
            .drop("_history_row_index")
        )

    @staticmethod
    def _downsample(rows: list[dict[str, Any]], cap: int) -> list[dict[str, Any]]:
        ordered = sorted(
            rows,
            key=lambda row: (
                int(row.get("game_minute") or 0),
                int(row.get("tick") or 0),
                str(row.get("id") or ""),
            ),
        )
        if cap <= 1:
            return ordered[-cap:]
        if cap == 2:
            return [ordered[0], ordered[-1]]
        indices = {
            round(index * (len(ordered) - 1) / (cap - 1)) for index in range(cap)
        }
        return [ordered[index] for index in sorted(indices)]

    @staticmethod
    def _next_due(
        series_by_key: dict[str, dict[str, Any]], definition: dict[str, Any]
    ) -> int:
        matching = [
            int(row.get("next_sample_at_minute") or 0)
            for row in series_by_key.values()
            if row.get("indicator_id") == definition.get("id")
        ]
        return min(matching, default=2**63 - 1)

    @staticmethod
    def _definition_sources(definition: dict[str, Any]) -> set[str]:
        sources = {str(definition.get("source_table") or "")}
        derivation = str(definition.get("derivation") or "")
        if derivation in {"gdp_per_capita", "region_population"}:
            sources.add("regions")
        if derivation == "overall_relations":
            sources.add("countries")
        if derivation == "resource_coverage":
            sources.add("resource_ledger")
        if derivation == "treaty_membership_count":
            sources.add("countries_treaties")
        if derivation == "active_war_count":
            sources.add("countries_wars")
        if derivation == "ruling_party_support":
            sources.update({"political_parties", "country_governments"})
        return sources

    @staticmethod
    def _next_boundary(now: int, interval: int) -> int:
        return (int(now) // max(1, int(interval)) + 1) * max(1, int(interval))

    @staticmethod
    def _same_value(left: Any, right: Any) -> bool:
        if left is None or right is None:
            return left is right
        try:
            return math.isclose(float(left), float(right), rel_tol=1e-12, abs_tol=1e-12)
        except (TypeError, ValueError):
            return left == right

    @staticmethod
    def _series_id(subject_type: str, subject_id: str, indicator_id: str) -> str:
        return f"{subject_type}:{subject_id}:{indicator_id}"

    @staticmethod
    def _row_defaults(state: GameState, table_name: str) -> dict[str, Any]:
        registry = state.schema_registry
        schema = registry.get(table_name) if registry is not None else None
        if schema is not None:
            return {name: column.default for name, column in schema.columns.items()}
        table = state.tables.get(table_name)
        return dict.fromkeys(table.columns) if table is not None else {}

    @staticmethod
    def _append(table: pl.DataFrame, rows: list[dict[str, Any]]) -> pl.DataFrame:
        if not rows:
            return table
        return pl.concat(
            [table, pl.DataFrame(rows, schema=table.schema)], how="vertical"
        )

    @staticmethod
    def _frame(table: pl.DataFrame, rows: list[dict[str, Any]]) -> pl.DataFrame:
        if not rows:
            return table.head(0)
        return pl.DataFrame(rows, schema=table.schema)

    @staticmethod
    def _country_ids(payload: dict[str, Any]) -> set[str]:
        ids: set[str] = set()
        for key in (
            "country_id",
            "country_tag",
            "source_country_tag",
            "target_country_tag",
            "attacker_tag",
            "defender_tag",
            "leader_a",
            "leader_b",
            "responder_country_tag",
            "claimant_id",
            "former_owner_id",
            "victor_tag",
            "previous_controller",
            "controller",
        ):
            if payload.get(key):
                ids.add(HistorySystem._tag(payload[key]))
        for key in (
            "side_a_countries",
            "side_b_countries",
            "country_ids",
            "participant_countries",
            "countries",
            "participants",
        ):
            value = payload.get(key)
            if isinstance(value, (list, tuple, set)):
                ids.update(HistorySystem._tag(item) for item in value if item)
        return {item for item in ids if item}

    @staticmethod
    def _tag(value: Any) -> str:
        return str(value or "").strip().upper()

    @staticmethod
    def _event_minute(payload: dict[str, Any], fallback: int) -> int:
        for key in (
            "at_minute",
            "started_at_minute",
            "updated_at_minute",
            "completed_at_minute",
            "concluded_at_minute",
            "effective_at_minute",
            "deadline_at_minute",
        ):
            if payload.get(key) is not None:
                try:
                    return int(payload[key])
                except (TypeError, ValueError):
                    continue
        return int(fallback)

    @staticmethod
    def _humanize(value: str) -> str:
        words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value).replace("_", " ").strip()
        return words or "Recorded event"

    @staticmethod
    def _slug(value: str) -> str:
        normalized = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
        return normalized or "other"


class HistoryStartSeedSystem(ISystem):
    """Seeds source-backed population and historical country metrics at minute zero for new games."""

    access = SystemAccess(
        reads=_TABLES_READ,
        writes=_TABLES_WRITTEN,
        phase=SystemPhase.STARTUP,
    )

    @property
    def id(self) -> str:
        return "base.history_start_seed"

    @property
    def dependencies(self) -> list[str]:
        return []

    @staticmethod
    def _extract_region_hex_map(state: GameState) -> dict[str, str]:
        regions = state.tables.get("regions")
        required_region_columns = {
            "id",
            "hex",
            "owner",
            "pop_14",
            "pop_15_64",
            "pop_65",
        }
        if (
            regions is None
            or regions.is_empty()
            or not required_region_columns.issubset(regions.columns)
        ):
            return {}
        region_rows = regions.select(["id", "hex"]).to_dicts()
        candidate_region_hexes = {
            str(row["id"]): str(row["hex"]).strip()
            for row in region_rows
            if row["id"] is not None
            and row["hex"] is not None
            and str(row["hex"]).strip()
        }
        if len(candidate_region_hexes) != len(region_rows):
            return {}
        if len(set(candidate_region_hexes.values())) != len(candidate_region_hexes):
            return {}
        return candidate_region_hexes

    @staticmethod
    def _expected_start_definitions() -> dict[str, tuple[str, str, str, str, str, str]]:
        expected = {
            "region.pop_14": ("region", "regions", "pop_14", "id", "", "people"),
            "region.pop_15_64": ("region", "regions", "pop_15_64", "id", "", "people"),
            "region.pop_65": ("region", "regions", "pop_65", "id", "", "people"),
            "region.population": (
                "region",
                "regions",
                "pop_14",
                "id",
                "region_population",
                "people",
            ),
            "country.population": (
                "country",
                "regions",
                "id",
                "owner",
                "country_population",
                "people",
            ),
        }
        expected.update(
            {
                indicator_id: ("country", "countries", field, "id", "", unit)
                for field, (
                    indicator_id,
                    unit,
                ) in _HISTORICAL_COUNTRY_INDICATORS.items()
            }
        )
        return expected

    @staticmethod
    def _seed_source_reference(
        indicator_id: str,
        subject_id: str,
        source_references: dict[str, str],
        region_hex_by_id: dict[str, str],
    ) -> str | None:
        if subject_id in source_references:
            return source_references[subject_id]
        if indicator_id.startswith("region."):
            region_hex = region_hex_by_id.get(str(subject_id))
            if not region_hex:
                return None
            return (
                f"{_REGIONAL_POPULATION_SOURCE}; provenance row: "
                f"{_REGIONAL_POPULATION_PROVENANCE}#hex={region_hex} "
                "(source, method, and status). Value uses the mod-layered runtime region row."
            )
        return (
            f"Sum of mod-layered {_REGIONAL_POPULATION_SOURCE} cohort rows by owner={subject_id}; "
            f"regional source, method, and status are keyed by hex in {_REGIONAL_POPULATION_PROVENANCE}."
        )

    @staticmethod
    def _is_valid_start_definition(
        definition: dict[str, Any] | None,
        expected: tuple[str, str, str, str, str, str],
    ) -> bool:
        if definition is None or not definition.get("enabled", True):
            return False
        actual = (
            str(definition.get("subject_type") or ""),
            str(definition.get("source_table") or ""),
            str(definition.get("source_field") or ""),
            str(definition.get("subject_id_field") or ""),
            str(definition.get("derivation") or ""),
            str(definition.get("unit") or ""),
        )
        return actual == expected

    def _append_start_seed_rows(
        self,
        state: GameState,
        history: HistorySystem,
        definition: dict[str, Any],
        indicator_id: str,
        tick: int,
        values: Mapping[str, float | None],
        kinds: dict[str, str],
        source_references: dict[str, str],
        confidences: dict[str, float],
        completeness_by_subject: dict[str, str],
        region_hex_by_id: dict[str, str],
        snapshot_defaults: dict[str, Any],
        series_defaults: dict[str, Any],
        snapshots: list[dict[str, Any]],
        series: list[dict[str, Any]],
    ) -> None:
        source_revision = int(
            state.table_revisions.get(
                str(definition.get("source_table") or "regions"), 0
            )
        )
        for subject_id, value in sorted(values.items()):
            source_reference = self._seed_source_reference(
                indicator_id, str(subject_id), source_references, region_hex_by_id
            )
            if source_reference is None:
                continue

            value_kind = kinds.get(subject_id, "authoritative")
            confidence = confidences.get(
                subject_id, 0.9 if value_kind == "derived" else 1.0
            )
            snapshot_id = f"history:{indicator_id}:{definition['subject_type']}:{subject_id}:0:{tick}"
            snapshot = dict(snapshot_defaults)
            snapshot.update(
                {
                    "id": snapshot_id,
                    "subject_type": str(definition["subject_type"]),
                    "subject_id": str(subject_id),
                    "indicator_id": indicator_id,
                    "value": value,
                    "unit": str(definition.get("unit") or ""),
                    "game_minute": 0,
                    "tick": tick,
                    "source_boundary": "initial",
                    "confidence": confidence,
                    "completeness": completeness_by_subject.get(subject_id, "complete"),
                    "value_kind": value_kind,
                    "source_reference": source_reference,
                }
            )
            snapshots.append(snapshot)

            series_id = history._series_id(
                str(definition["subject_type"]), str(subject_id), indicator_id
            )
            series_row = dict(series_defaults)
            series_row.update(
                {
                    "id": series_id,
                    "subject_type": str(definition["subject_type"]),
                    "subject_id": str(subject_id),
                    "indicator_id": indicator_id,
                    "unit": str(definition.get("unit") or ""),
                    "latest_value": value,
                    "latest_snapshot_id": snapshot_id,
                    "latest_source_boundary": "initial",
                    "latest_confidence": confidence,
                    "latest_value_kind": value_kind,
                    "last_sample_minute": 0,
                    "last_sample_tick": tick,
                    "next_sample_at_minute": history._next_boundary(
                        0, int(definition.get("sample_interval_minutes") or 1440)
                    ),
                    "sample_count": 1,
                    "last_compacted_at_minute": 0,
                    "completeness": completeness_by_subject.get(subject_id, "complete"),
                    "source_revision": source_revision,
                    "schema_version": 1,
                }
            )
            series.append(series_row)

    def update(self, state: GameState, delta_time: float) -> None:
        if state.globals.get("history_start_seed_pending") is not True:
            return

        state.globals["history_start_seed_pending"] = False
        if int(state.time.total_minutes) != 0:
            return

        region_hex_by_id = self._extract_region_hex_map(state)
        history = HistorySystem()
        history._ensure_defaults(state)
        definitions_table = state.tables.get("history_indicator_definitions")
        series_table = state.tables.get("history_series_state")
        snapshots_table = state.tables.get("history_snapshots")
        if definitions_table is None or series_table is None or snapshots_table is None:
            return
        if series_table.height or snapshots_table.height:
            return

        expected_definitions = self._expected_start_definitions()
        definitions = {
            str(row.get("id") or ""): row
            for row in definitions_table.to_dicts()
            if str(row.get("id") or "") in _START_SEED_INDICATORS
        }
        tick = int(state.globals.get("tick", 0))
        snapshots: list[dict[str, Any]] = []
        series: list[dict[str, Any]] = []
        snapshot_defaults = history._row_defaults(state, "history_snapshots")
        series_defaults = history._row_defaults(state, "history_series_state")

        for indicator_id in sorted(_START_SEED_INDICATORS):
            definition = definitions.get(indicator_id)
            expected = expected_definitions[indicator_id]
            if indicator_id == "country.population" and not region_hex_by_id:
                continue
            if definition is None or not self._is_valid_start_definition(
                definition, expected
            ):
                continue

            source_references: dict[str, str] = {}
            confidences: dict[str, float] = {}
            completeness_by_subject: dict[str, str] = {}
            if indicator_id in _HISTORICAL_COUNTRY_INDICATOR_IDS:
                field = _HISTORICAL_COUNTRY_FIELDS_BY_ID[indicator_id]
                (
                    values,
                    kinds,
                    source_references,
                    confidences,
                    completeness_by_subject,
                ) = self._historical_baseline_values(state, field)
            else:
                values, kinds = history._measure_definition(state, definition)
            self._append_start_seed_rows(
                state=state,
                history=history,
                definition=definition,
                indicator_id=indicator_id,
                tick=tick,
                values=values,
                kinds=kinds,
                source_references=source_references,
                confidences=confidences,
                completeness_by_subject=completeness_by_subject,
                region_hex_by_id=region_hex_by_id,
                snapshot_defaults=snapshot_defaults,
                series_defaults=series_defaults,
                snapshots=snapshots,
                series=series,
            )

        if not snapshots:
            return

        state.update_table(
            "history_snapshots", history._append(snapshots_table, snapshots)
        )
        state.update_table(
            "history_series_state", history._append(series_table, series)
        )
        state.globals["history_series_snapshot_revision"] = int(
            state.table_revisions.get("history_snapshots", 0)
        )

    @staticmethod
    def _historical_baseline_values(
        state: GameState,
        field: str,
    ) -> tuple[
        dict[str, float | None],
        dict[str, str],
        dict[str, str],
        dict[str, float],
        dict[str, str],
    ]:
        countries = state.tables.get("countries")
        if countries is None or not {
            "id",
            field,
            f"{field}_available",
            _HISTORICAL_PROVENANCE_FIELD,
        }.issubset(countries.columns):
            return {}, {}, {}, {}, {}

        values: dict[str, float | None] = {}
        kinds: dict[str, str] = {}
        references: dict[str, str] = {}
        confidences: dict[str, float] = {}
        completeness: dict[str, str] = {}
        for row in countries.to_dicts():
            subject_id = str(row.get("id") or "").strip()
            if not subject_id:
                continue
            is_available = HistoryStartSeedSystem._is_available(
                row.get(f"{field}_available")
            )
            try:
                value = float(row.get(field))
            except (TypeError, ValueError):
                value = math.nan

            source_index = row.get(_HISTORICAL_PROVENANCE_FIELD)
            if isinstance(source_index, str):
                try:
                    source_index = json.loads(source_index)
                except json.JSONDecodeError:
                    continue
            if not isinstance(source_index, dict):
                source_index = {}
            source = source_index.get(field)
            if not is_available:
                values[subject_id] = None
                kinds[subject_id] = "historical_unavailable"
                status_field = {
                    "reference_human_dev": "reference_human_dev_status",
                    "national_park_land_area_km2_2001": "national_park_status",
                    "national_park_land_coverage_pct_2001": "national_park_status",
                    "terrestrial_protected_area_pct_2000": "terrestrial_protected_area_method",
                    "other_land_pct": "other_land_source_flag_description",
                }.get(field, f"{field}_status")
                source_status = row.get(status_field) or ""
                reason = f"; status={source_status}" if source_status else ""
                references[subject_id] = (
                    f"No source-backed value is available for {field} in "
                    f"modules/base/data/countries/countries_historical.tsv; "
                    f"country={subject_id}; {field}_available=False{reason}."
                )
                confidences[subject_id] = 0.0
                completeness[subject_id] = "missing"
                continue
            if (
                not math.isfinite(value)
                or not isinstance(source, dict)
                or not str(source.get("source") or "").strip()
            ):
                values[subject_id] = None
                kinds[subject_id] = "historical_unavailable"
                references[subject_id] = (
                    f"Historical value for {field} was marked available but failed numeric/source validation; "
                    f"country={subject_id}; see modules/base/data/sources/2001/provenance.tsv."
                )
                confidences[subject_id] = 0.0
                completeness[subject_id] = "missing"
                continue

            value_kind = HistoryStartSeedSystem._historical_value_kind(field, source)
            values[subject_id] = value
            kinds[subject_id] = value_kind
            references[subject_id] = (
                HistoryStartSeedSystem._historical_source_reference(field, source)
            )
            confidences[subject_id] = {
                "historical_observation": 1.0,
                "historical_derived": 0.9,
                "historical_estimate": 0.65,
                "historical_imputed": 0.55,
                "historical_proxy": 0.4,
                "historical_inference": 0.35,
            }[value_kind]
            completeness[subject_id] = "complete"
        return values, kinds, references, confidences, completeness

    @staticmethod
    def _is_available(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        return str(value or "").strip().lower() in {"1", "true", "yes"}

    @staticmethod
    def _historical_field_kind(
        field: str, source: dict[str, Any], status: str
    ) -> str | None:
        if field == "other_land_pct":
            quality = str(
                source.get("other_land_source_flag_description") or ""
            ).lower()
            if (
                str(source.get("other_land_source_flag") or "").upper() == "I"
                or "imput" in quality
            ):
                return "historical_imputed"
            return "historical_estimate" if "estimate" in quality else None
        if field == "reference_human_dev":
            if "proxy" in status:
                return "historical_proxy"
            return (
                "historical_estimate"
                if ("estimate" in status or "model" in status)
                else None
            )
        if field == "terrestrial_protected_area_pct_2000":
            evidence = " ".join(
                (
                    str(source.get("source_note") or ""),
                    str(source.get("terrestrial_protected_area_method") or ""),
                )
            ).lower()
            return (
                "historical_inference"
                if ("derived as zero" in evidence or "derived zero" in evidence)
                else None
            )
        if field.startswith("national_park_"):
            if "inference" in status or "zero" in status:
                return "historical_inference"
            return (
                "historical_derived"
                if ("derived" in status or "sum" in status)
                else None
            )
        return None

    @staticmethod
    def _historical_value_kind(field: str, source: dict[str, Any]) -> str:
        source_name = str(source.get("source") or "").lower()
        status = str(
            source.get("reference_human_dev_status")
            or source.get("national_park_status")
            or ""
        ).lower()
        field_kind = HistoryStartSeedSystem._historical_field_kind(
            field, source, status
        )
        if field_kind is not None:
            return field_kind
        if "derived" in source_name or field == "reference_water_area_km2":
            return "historical_derived"
        if "factbook" in source_name or "estimate" in source_name:
            return "historical_estimate"
        return "historical_observation"

    @staticmethod
    def _historical_source_reference(field: str, source: dict[str, Any]) -> str:
        observation_year = source.get("observation_year")
        parts = [
            "Historical scenario baseline",
            f"scenario year={source.get('year') or 2001}",
            f"observation year={observation_year if observation_year is not None else 'not reported'}",
            f"source={source.get('source')}",
        ]
        if source.get("url"):
            parts.append(f"URL={source['url']}")
        if source.get("source_note"):
            parts.append(f"note={source['source_note']}")
        extra_keys = (
            "reference_human_dev_status",
            "reference_human_dev_method",
            "national_park_status",
            "national_park_notes",
            "other_land_source_flag",
            "other_land_source_flag_description",
            "terrestrial_protected_area_source",
            "terrestrial_protected_area_method",
        )
        parts.extend(f"{key}={source[key]}" for key in extra_keys if source.get(key))
        parts.insert(1, f"indicator field={field}")
        return "; ".join(parts)
