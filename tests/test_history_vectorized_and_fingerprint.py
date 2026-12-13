"""Focused tests for deterministic frame_fingerprint and vectorized HistorySystem."""

from __future__ import annotations

import multiprocessing

import polars as pl
import pytest

from modules.base.systems.world.history_system import HistorySystem
from src.shared.frame_fingerprint import frame_fingerprint
from src.shared.state import GameState


def _compute_fp_in_worker(_: int) -> str:
    df = pl.DataFrame({"a": ["USA", "CAN", None], "b": [1.5, -0.0, 2.0]})
    return frame_fingerprint(df, ["a", "b"])


def test_frame_fingerprint_cross_process_determinism() -> None:
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(1) as pool:
        out1 = pool.apply(_compute_fp_in_worker, (0,))
    with ctx.Pool(1) as pool:
        out2 = pool.apply(_compute_fp_in_worker, (1,))
    if out1 != out2 or len(out1) != 32:
        raise AssertionError(
            f"Cross-process fingerprint mismatch: {out1!r} vs {out2!r}"
        )


def test_frame_fingerprint_version_schema_dtype_height_invalidation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    df_int = pl.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    df_float = pl.DataFrame({"a": [1.0, 2.0], "b": ["x", "y"]})
    df_empty = pl.DataFrame(schema={"a": pl.Int64, "b": pl.Utf8})

    fp_int = frame_fingerprint(df_int, ["a", "b"])
    fp_float = frame_fingerprint(df_float, ["a", "b"])
    fp_empty = frame_fingerprint(df_empty, ["a", "b"])
    fp_reordered = frame_fingerprint(df_int, ["b", "a"])

    if len({fp_int, fp_float, fp_empty, fp_reordered}) != 4:
        raise AssertionError(
            "Expected distinct fingerprints for dtype/height/column-order changes"
        )

    monkeypatch.setattr(pl, "__version__", "99.99.99")
    fp_upgraded = frame_fingerprint(df_int, ["a", "b"])
    if fp_upgraded == fp_int:
        raise AssertionError(
            "Expected fingerprint to invalidate when Polars version changes"
        )


def _make_history_state() -> GameState:
    state = GameState()
    state.time.total_minutes = 0
    state.globals["tick"] = 1
    state.tables["countries"] = pl.DataFrame(
        {"id": ["USA", "CAN"], "gdp": [100.0, 50.0]}
    )
    state.table_revisions["countries"] = 1
    state.tables["history_indicator_definitions"] = pl.DataFrame(
        {
            "id": ["country.gdp"],
            "subject_type": ["country"],
            "source_table": ["countries"],
            "source_field": ["gdp"],
            "subject_id_field": ["id"],
            "related_id_field": [""],
            "unit": ["USD"],
            "sample_interval_minutes": [1440],
            "retention_window_minutes": [10080],
            "max_samples_per_series": [10],
            "aggregation": ["last"],
            "derivation": [""],
            "filter_field": [""],
            "filter_value": [""],
            "missing_data_policy": ["omit"],
            "enabled": [True],
            "schema_version": [1],
        }
    )
    state.tables["history_series_state"] = pl.DataFrame(
        schema={
            "id": pl.Utf8,
            "subject_type": pl.Utf8,
            "subject_id": pl.Utf8,
            "indicator_id": pl.Utf8,
            "unit": pl.Utf8,
            "latest_value": pl.Float64,
            "latest_snapshot_id": pl.Utf8,
            "latest_source_boundary": pl.Utf8,
            "latest_confidence": pl.Float64,
            "latest_value_kind": pl.Utf8,
            "last_sample_minute": pl.Int64,
            "last_sample_tick": pl.Int64,
            "next_sample_at_minute": pl.Int64,
            "sample_count": pl.Int64,
            "last_compacted_at_minute": pl.Int64,
            "completeness": pl.Utf8,
            "source_revision": pl.Int64,
            "schema_version": pl.Int64,
        }
    )
    state.tables["history_snapshots"] = pl.DataFrame(
        schema={
            "id": pl.Utf8,
            "subject_type": pl.Utf8,
            "subject_id": pl.Utf8,
            "indicator_id": pl.Utf8,
            "value": pl.Float64,
            "unit": pl.Utf8,
            "game_minute": pl.Int64,
            "tick": pl.Int64,
            "source_boundary": pl.Utf8,
            "confidence": pl.Float64,
            "completeness": pl.Utf8,
            "value_kind": pl.Utf8,
            "source_reference": pl.Utf8,
        }
    )
    return state


def test_history_same_value_tolerance_and_entity_removed() -> None:
    system = HistorySystem()
    state = _make_history_state()

    # Initial observation
    system._record_observations(state)
    snaps = state.tables["history_snapshots"]
    if snaps.height != 2 or set(snaps.get_column("source_boundary").to_list()) != {
        "initial"
    }:
        raise AssertionError("Expected 2 initial snapshots")

    # Tiny float delta within 1e-12 rel/abs tol before interval due -> no new snapshot
    state.time.total_minutes = 10
    state.globals["tick"] = 2
    state.tables["countries"] = pl.DataFrame(
        {"id": ["USA", "CAN"], "gdp": [100.0 + 1e-13, 50.0]}
    )
    state.table_revisions["countries"] = 2
    system._record_observations(state)
    if state.tables["history_snapshots"].height != 2:
        raise AssertionError(
            "Expected no new snapshot for delta within 1e-12 tolerance"
        )

    # Remove CAN with missing_data_policy="omit" -> emits entity_removed
    state.time.total_minutes = 20
    state.globals["tick"] = 3
    state.tables["countries"] = pl.DataFrame({"id": ["USA"], "gdp": [100.0]})
    state.table_revisions["countries"] = 3
    system._record_observations(state)
    snaps = state.tables["history_snapshots"]
    if snaps.height != 3:
        raise AssertionError("Expected 3 snapshots after entity_removed")
    removed = snaps.filter(pl.col("subject_id") == "CAN").tail(1)
    if removed.get_column("source_boundary").to_list() != ["entity_removed"]:
        raise AssertionError("Expected entity_removed boundary")
    if removed.get_column("completeness").to_list() != ["missing"]:
        raise AssertionError("Expected missing completeness")


def test_history_ordering_revision_preservation_and_minute0_compaction() -> None:
    system = HistorySystem()
    state = _make_history_state()
    state.time.total_minutes = 0
    state.globals["tick"] = 1
    state.tables["countries"] = pl.DataFrame(
        {"id": ["ZAF", "CAN", "ALB"], "gdp": [10.0, 20.0, 30.0]}
    )
    state.table_revisions["countries"] = 1
    system._record_observations(state)

    # Tick 2: remove CAN (entity_removed), update ZAF & ALB (pass-one), at minute 50
    state.time.total_minutes = 50
    state.globals["tick"] = 2
    state.tables["countries"] = pl.DataFrame(
        {"id": ["ZAF", "ALB"], "gdp": [15.0, 35.0]}
    )
    state.table_revisions["countries"] = 7
    system._record_observations(state)

    snaps = state.tables["history_snapshots"].tail(3)
    # Pass-one rows (ALB, ZAF) must appear before entity_removed (CAN), sorted by subject_id
    if snaps.get_column("subject_id").to_list() != ["ALB", "ZAF", "CAN"]:
        raise AssertionError(
            f"Unexpected snapshot order: {snaps.get_column('subject_id').to_list()}"
        )
    if snaps.get_column("source_boundary").to_list() != [
        "change",
        "change",
        "entity_removed",
    ]:
        raise AssertionError("Unexpected boundaries in ordered snapshots")

    series = state.tables["history_series_state"]
    can_series = series.filter(pl.col("subject_id") == "CAN")
    alb_series = series.filter(pl.col("subject_id") == "ALB")
    # entity_removed preserves prior source_revision (1) and last_compacted_at_minute (0)
    if can_series.get_column("source_revision").to_list() != [1]:
        raise AssertionError("entity_removed did not preserve source_revision")
    if can_series.get_column("last_compacted_at_minute").to_list() != [0]:
        raise AssertionError("entity_removed did not preserve last_compacted_at_minute")
    # pass-one replaces 0 last_compacted_at_minute with now (50)
    if alb_series.get_column("last_compacted_at_minute").to_list() != [50]:
        raise AssertionError(
            "pass-one did not update 0 last_compacted_at_minute to now"
        )


def test_history_mark_gap_and_inf_nan_semantics() -> None:
    system = HistorySystem()
    state = _make_history_state()
    state.tables["history_indicator_definitions"] = state.tables[
        "history_indicator_definitions"
    ].with_columns(pl.lit("mark_gap").alias("missing_data_policy"))
    system._record_observations(state)
    if state.tables["history_snapshots"].height != 2:
        raise AssertionError("Expected 2 initial snapshots")

    # Remove CAN under mark_gap -> emits change with missing completeness (not entity_removed)
    state.time.total_minutes = 20
    state.globals["tick"] = 2
    state.tables["countries"] = pl.DataFrame({"id": ["USA"], "gdp": [100.0]})
    state.table_revisions["countries"] = 2
    system._record_observations(state)
    last = state.tables["history_snapshots"].tail(1)
    if last.get_column("source_boundary").to_list() != ["change"]:
        raise AssertionError("mark_gap removal should emit 'change' boundary")
    if last.get_column("completeness").to_list() != ["missing"]:
        raise AssertionError("mark_gap removal should have 'missing' completeness")

    # Vectorized +/-inf and NaN handling in _build_definition_updates:
    # inf == inf (no change), -inf != inf (change), nan != nan (change)
    defn = state.tables["history_indicator_definitions"].to_dicts()[0]
    series_schema = state.tables["history_series_state"].schema
    snaps_schema = state.tables["history_snapshots"].schema
    def_series = pl.DataFrame(
        {
            "id": [
                "country:USA:country.gdp",
                "country:CAN:country.gdp",
                "country:MEX:country.gdp",
            ],
            "subject_id": ["USA", "CAN", "MEX"],
            "next_sample_at_minute": [1440, 1440, 1440],
            "latest_value": [float("inf"), float("-inf"), float("nan")],
            "sample_count": [1, 1, 1],
            "last_compacted_at_minute": [10, 10, 10],
            "source_revision": [1, 1, 1],
        },
        schema={
            "id": pl.Utf8,
            "subject_id": pl.Utf8,
            "next_sample_at_minute": pl.Int64,
            "latest_value": pl.Float64,
            "sample_count": pl.Int64,
            "last_compacted_at_minute": pl.Int64,
            "source_revision": pl.Int64,
        },
    )
    res = HistorySystem._build_definition_updates(
        definition=defn,
        values={"USA": float("inf"), "CAN": float("inf"), "MEX": float("nan")},
        kinds={"USA": "authoritative", "CAN": "authoritative", "MEX": "authoritative"},
        def_series=def_series,
        now=20,
        tick=3,
        source_rev=2,
        snapshots_schema=snaps_schema,
        series_schema=series_schema,
        snapshot_defaults={},
        series_defaults={},
    )
    if res is None:
        raise AssertionError("Expected updates for CAN (-inf->inf) and MEX (nan->nan)")
    snap_df, _, _ = res
    if snap_df.get_column("subject_id").to_list() != ["CAN", "MEX"]:
        raise AssertionError(
            f"Unexpected inf/nan subjects: {snap_df.get_column('subject_id').to_list()}"
        )


def test_observation_fingerprint_missing_fields_and_cache_miss() -> None:
    state = _make_history_state()
    bad_def = {
        "id": "country.missing",
        "source_table": "countries",
        "source_field": "nonexistent_col",
        "subject_id_field": "id",
        "derivation": "",
    }
    if HistorySystem._observation_fingerprint(state, bad_def) is not None:
        raise AssertionError(
            "Expected None when configured field is missing from table"
        )

    # Save/load fingerprint cache miss: stale/old-format fingerprint triggers re-measurement
    system = HistorySystem()
    system._record_observations(state)
    state.globals["history_source_fingerprints"]["country.gdp"] = "legacy_ipc_digest"
    state.time.total_minutes = 10
    state.globals["tick"] = 2
    state.tables["countries"] = pl.DataFrame(
        {"id": ["USA", "CAN"], "gdp": [200.0, 50.0]}
    )
    state.table_revisions["countries"] = 2
    system._record_observations(state)
    if (
        state.globals["history_source_fingerprints"]["country.gdp"]
        == "legacy_ipc_digest"
    ):
        raise AssertionError("Expected stale fingerprint to be replaced")
    if state.tables["history_snapshots"].height != 3:
        raise AssertionError("Expected changed value to be recorded after cache miss")


def test_default_definition_order_and_late_table_invalidation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    system = HistorySystem()
    state = _make_history_state()
    state.tables["history_indicator_definitions"] = state.tables[
        "history_indicator_definitions"
    ].clear()
    state.tables["resource_ledger"] = pl.DataFrame(
        {"country_id": ["USA"], "balance_usd": [10.0], "consumption_usd": [5.0]}
    )
    state.tables["countries_treaties"] = pl.DataFrame({"members": ["[]"]})
    state.tables["domestic_production"] = pl.DataFrame(
        {"country_id": ["USA"], "domestic_production": [100.0]}
    )
    state.tables["regions"] = pl.DataFrame({"id": ["R1"], "pop_14": [10.0]})
    state.tables["countries_relations"] = pl.DataFrame(
        {"source": ["USA"], "target": ["CAN"], "value": [50.0]}
    )
    state.tables["units"] = pl.DataFrame(
        {"id": ["U1"], "owner": ["USA"], "strength": [5.0]}
    )
    state.tables["regional_infrastructure"] = pl.DataFrame(
        {"region_id": ["R1"], "category": ["roads"], "level": [1.0]}
    )

    system._ensure_defaults(state)
    ids = state.tables["history_indicator_definitions"].get_column("id").to_list()
    expected_subsequence = [
        "country.gdp",
        "country.resource_balance",
        "diplomacy.active_treaties",
        "country.resource_production",
        "region.pop_14",
        "relationship.relation_value",
        "military.unit_count",
        "infrastructure.roads.level",
    ]
    positions = [ids.index(item) for item in expected_subsequence]
    if positions != sorted(positions):
        raise AssertionError(f"Default definition order mismatch: {ids}")

    # (a) Repeated _ensure_defaults with unchanged tables hits the cache
    expected_key = HistorySystem._defaults_cache_key(state)
    if system._defaults_key != expected_key:
        raise AssertionError("Stored _defaults_key does not match _defaults_cache_key")

    def fail_on_cache_miss(_: GameState) -> list[dict[str, object]]:
        raise AssertionError("Expected _ensure_defaults to return from cache")

    with monkeypatch.context() as cache_spy:
        cache_spy.setattr(system, "_default_country_definitions", fail_on_cache_miss)
        system._ensure_defaults(state)

    # (b) Late addition of strategic_weapons (even at revision 0) invalidates _defaults_key
    state.tables["strategic_weapons"] = pl.DataFrame(
        {"country_id": ["USA"], "quantity": [3.0]}
    )
    system._ensure_defaults(state)
    updated_ids = (
        state.tables["history_indicator_definitions"].get_column("id").to_list()
    )
    if "strategic.weapon_quantity" not in updated_ids:
        raise AssertionError(
            "Late-added strategic_weapons did not trigger default definition"
        )

    # (c) Bumping a secondary table revision invalidates _defaults_key
    old_key = system._defaults_key
    state.table_revisions["units"] = state.table_revisions.get("units", 0) + 1
    system._ensure_defaults(state)
    if system._defaults_key == old_key:
        raise AssertionError(
            "Bumping secondary table revision did not invalidate _defaults_key"
        )


def test_measure_table_definition_missing_filter_and_missing_related_field() -> None:
    system = HistorySystem()
    state = _make_history_state()

    # Missing configured filter column with nonempty filter_value -> no rows
    filter_def = {
        "source_table": "countries",
        "source_field": "gdp",
        "subject_id_field": "id",
        "filter_field": "missing_filter_col",
        "filter_value": "some_category",
        "aggregation": "last",
    }
    vals, kinds = system._measure_table_definition(state, filter_def)
    if vals or kinds:
        raise AssertionError(
            f"Expected empty result for missing filter column, got {vals}"
        )

    # Relationship definition with missing related_id_field -> no rows
    rel_def = {
        "subject_type": "relationship",
        "source_table": "countries",
        "source_field": "gdp",
        "subject_id_field": "id",
        "related_id_field": "missing_related_col",
        "aggregation": "last",
    }
    vals2, kinds2 = system._measure_table_definition(state, rel_def)
    if vals2 or kinds2:
        raise AssertionError(
            f"Expected empty result for missing related_id_field, got {vals2}"
        )
