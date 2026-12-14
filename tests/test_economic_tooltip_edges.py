"""Edge-case tests for historical_economic_tooltip public behavior."""

from __future__ import annotations

import math
import unittest

from src.client.ui.panels.historical_economic_baseline import (
    historical_economic_tooltip,
)

GDP_FIELD = "historical_gdp_current_usd_2001"
INFLATION_FIELD = "historical_inflation_cpi_pct_2001"


class _FakeDataFrameRow:
    """Minimal DataFrame-like row supporting .columns and row[key][0]."""

    def __init__(self, columns: tuple[str, ...], data: dict[str, object]) -> None:
        self.columns = columns
        self._data = data

    def __getitem__(self, key: str):
        return self._data[key]


class HistoricalEconomicTooltipEdgesTests(unittest.TestCase):
    """Cover alternate data, gameplay proxies, and missing/malformed provenance."""

    def test_none_row_and_non_finite_manual_value(self) -> None:
        tooltip_none = historical_economic_tooltip(
            None,
            GDP_FIELD,
            "$100",
            "GDP",
        )
        self.assertIn("Current simulated GDP: $100.", tooltip_none)
        self.assertIn("unavailable for NY.GDP.MKTP.CD", tooltip_none)

        tooltip_nan_manual = historical_economic_tooltip(
            {
                f"{GDP_FIELD}_available": 0,
                "countryinfo_economic_values_2001_json": {"gdp": math.nan},
            },
            GDP_FIELD,
            "$100",
            "GDP",
        )
        self.assertIn("unavailable for NY.GDP.MKTP.CD", tooltip_nan_manual)

    def test_available_baseline_with_invalid_or_non_finite_value(self) -> None:
        for bad_value in ("not-a-number", math.inf):
            tooltip = historical_economic_tooltip(
                {
                    f"{GDP_FIELD}_available": 1,
                    GDP_FIELD: bad_value,
                },
                GDP_FIELD,
                "$100",
                "GDP",
            )
            self.assertIn("because its stored value is invalid.", tooltip)

    def test_dataframe_like_row_missing_column_and_index_error(self) -> None:
        row = _FakeDataFrameRow(
            columns=(f"{GDP_FIELD}_available", GDP_FIELD),
            data={
                f"{GDP_FIELD}_available": [True],
                GDP_FIELD: [],  # Triggers IndexError on row[key][0]
            },
        )
        tooltip = historical_economic_tooltip(row, GDP_FIELD, "$100", "GDP")
        self.assertIn("because its stored value is invalid.", tooltip)

    def test_mapping_and_malformed_provenance_records(self) -> None:
        tooltip_mapping = historical_economic_tooltip(
            {
                f"{GDP_FIELD}_available": True,
                GDP_FIELD: 2500.0,
                "historical_economic_provenance_json": {
                    GDP_FIELD: {
                        "observation_year": "2001",
                        "unit": "USD",
                        "source_note": "Mapping provenance",
                    }
                },
            },
            GDP_FIELD,
            "$100",
            "GDP",
        )
        self.assertIn("2,500 USD", tooltip_mapping)
        self.assertIn("Source note: Mapping provenance", tooltip_mapping)
        self.assertIn(
            "Source URL: unavailable in the stored provenance record.",
            tooltip_mapping,
        )

        tooltip_malformed = historical_economic_tooltip(
            {
                f"{GDP_FIELD}_available": True,
                GDP_FIELD: 2500.0,
                "historical_economic_provenance_json": "{malformed",
                "countryinfo_economic_values_2001_json": "{malformed",
            },
            GDP_FIELD,
            "$100",
            "GDP",
        )
        self.assertIn("2,500.", tooltip_malformed)
        self.assertIn("Source observation year: unknown", tooltip_malformed)

    def test_alternate_observation_skips_invalid_and_non_finite_values(self) -> None:
        alt_field = "historical_gdp_snaama_current_usd_2001"
        for bad_value in ("bad", math.nan):
            tooltip = historical_economic_tooltip(
                {
                    f"{GDP_FIELD}_available": False,
                    f"{alt_field}_available": True,
                    alt_field: bad_value,
                },
                GDP_FIELD,
                "$100",
                "GDP",
            )
            self.assertNotIn("Alternative historical observation", tooltip)

    def test_alternate_observation_empty_source_note_and_url(self) -> None:
        alt_field = "historical_gdp_snaama_current_usd_2001"
        tooltip = historical_economic_tooltip(
            {
                f"{GDP_FIELD}_available": False,
                f"{alt_field}_available": True,
                alt_field: 1500.0,
            },
            GDP_FIELD,
            "$100",
            "GDP",
        )
        self.assertIn("Alternative historical observation", tooltip)
        self.assertNotIn("Alternative source scope and note:", tooltip)
        self.assertNotIn("Alternative source URL:", tooltip)

    def test_gameplay_proxy_not_applicable_with_and_without_note(self) -> None:
        prefix = f"{INFLATION_FIELD}_gameplay_proxy"
        tooltip_with_note = historical_economic_tooltip(
            {
                f"{INFLATION_FIELD}_available": False,
                f"{prefix}_available": False,
                f"{prefix}_provenance_json": {
                    "estimate_type": "not_applicable",
                    "source_note": "No currency union data.",
                },
            },
            INFLATION_FIELD,
            "2.0%",
            "inflation",
        )
        self.assertIn("not applicable.", tooltip_with_note)
        self.assertIn(
            "Proxy applicability note: No currency union data.", tooltip_with_note
        )

        tooltip_without_note = historical_economic_tooltip(
            {
                f"{INFLATION_FIELD}_available": False,
                f"{prefix}_available": False,
                f"{prefix}_provenance_json": {"estimate_type": "not_applicable"},
            },
            INFLATION_FIELD,
            "2.0%",
            "inflation",
        )
        self.assertIn("not applicable.", tooltip_without_note)
        self.assertNotIn("Proxy applicability note:", tooltip_without_note)

        tooltip_other = historical_economic_tooltip(
            {
                f"{INFLATION_FIELD}_available": False,
                f"{prefix}_available": False,
                f"{prefix}_provenance_json": {"estimate_type": "model_estimate"},
            },
            INFLATION_FIELD,
            "2.0%",
            "inflation",
        )
        self.assertNotIn("not applicable.", tooltip_other)
        self.assertNotIn("Gameplay proxy", tooltip_other)

    def test_gameplay_proxy_invalid_and_valid_values_with_urls(self) -> None:
        prefix = f"{INFLATION_FIELD}_gameplay_proxy"
        for bad_value in ("bad", math.inf):
            tooltip_bad = historical_economic_tooltip(
                {
                    f"{INFLATION_FIELD}_available": False,
                    f"{prefix}_available": True,
                    f"{prefix}_value": bad_value,
                    f"{prefix}_provenance_json": {"estimate_type": "regional_proxy"},
                },
                INFLATION_FIELD,
                "2.0%",
                "inflation",
            )
            self.assertNotIn("Gameplay proxy", tooltip_bad)

        tooltip_str_url = historical_economic_tooltip(
            {
                f"{INFLATION_FIELD}_available": False,
                f"{prefix}_available": True,
                f"{prefix}_value": 3.5,
                f"{prefix}_provenance_json": {
                    "unit": "%",
                    "scenario_year": "2001",
                    "source_year": "2000",
                    "estimate_type": "regional_proxy",
                    "confidence": "medium",
                    "method": "neighbor_median",
                    "source_scope": "regional",
                    "source_note": "Proxy note text.",
                    "source_urls": "https://example.com/proxy",
                },
            },
            INFLATION_FIELD,
            "2.0%",
            "inflation",
        )
        self.assertIn("3.5 %", tooltip_str_url)
        self.assertIn("Proxy note: Proxy note text.", tooltip_str_url)
        self.assertIn("Proxy source URLs: https://example.com/proxy", tooltip_str_url)

        tooltip_formatted_no_urls = historical_economic_tooltip(
            {
                f"{INFLATION_FIELD}_available": False,
                f"{prefix}_available": True,
                f"{prefix}_value": 4.25,
                f"{prefix}_provenance_json": {
                    "unit": "%",
                    "estimate_type": "regional_proxy",
                },
            },
            INFLATION_FIELD,
            "2.0%",
            "inflation",
            value_formatter=lambda v: f"{v:.1f}%",
        )
        self.assertIn("4.2%", tooltip_formatted_no_urls)
        self.assertIn(
            "Proxy source URLs: unavailable in the stored provenance record.",
            tooltip_formatted_no_urls,
        )
