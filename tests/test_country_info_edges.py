import json
import unittest
from types import SimpleNamespace

import polars as pl

from src.client.ui.panels.country_more_info import (
    CountryMoreInfoPanel,
    CountryMoreInfoPresenter,
)


def _model(
    *,
    tag: str = "USA",
    name: str = "United States",
    historical_metrics: dict | None = None,
    party_status: str = "reported",
) -> SimpleNamespace:
    return SimpleNamespace(
        tag=tag,
        name=name,
        historical_metrics=historical_metrics or {},
        party_roster_2001=SimpleNamespace(
            status=party_status,
            source_country=name,
        ),
    )


class CountryInfoEdgesTest(unittest.TestCase):
    def test_historical_world_hdi_fallbacks_and_valid_value(self):
        presenter = CountryMoreInfoPresenter()
        empty_state = SimpleNamespace(globals={}, tables={})
        self.assertEqual(presenter._historical_world_hdi(empty_state), (None, None))

        bad_cols = SimpleNamespace(
            globals={},
            tables={"historical_world_indicators": pl.DataFrame({"id": ["WLD"]})},
        )
        self.assertEqual(presenter._historical_world_hdi(bad_cols), (None, None))

        invalid_val = SimpleNamespace(
            globals={},
            tables={
                "historical_world_indicators": pl.DataFrame(
                    {"id": ["WLD"], "year": [2001], "reference_human_dev": ["bad"]}
                )
            },
        )
        self.assertEqual(presenter._historical_world_hdi(invalid_val), (None, None))

        out_of_range = SimpleNamespace(
            globals={},
            tables={
                "historical_world_indicators": pl.DataFrame(
                    {"id": ["WLD"], "year": [2001], "reference_human_dev": [1.5]}
                )
            },
        )
        self.assertEqual(presenter._historical_world_hdi(out_of_range), (None, None))

        valid = SimpleNamespace(
            globals={},
            tables={
                "historical_world_indicators": pl.DataFrame(
                    {"id": ["WLD"], "year": [2001], "reference_human_dev": [0.65]}
                )
            },
        )
        self.assertEqual(presenter._historical_world_hdi(valid), (65.0, 2001))

    def test_land_and_climate_tooltips_cover_provenance_variants(self):
        invalid_json = _model(
            historical_metrics={"historical_metric_provenance_json": "{bad"}
        )
        self.assertIn(
            "source details unavailable",
            CountryMoreInfoPanel._land_metric_tooltip(invalid_json, "arable"),
        )
        self.assertIn(
            "source details unavailable",
            CountryMoreInfoPanel._climate_context_tooltip(invalid_json),
        )

        provenance = {
            "arable": {
                "source": "FAO",
                "observation_year": 2000,
                "source_year": 2002,
                "source_scope": "national",
                "source_note": "Surveyed.",
                "url": "https://example.org/fao",
            },
            "climate_description": {
                "source": "Regional Atlas",
                "source_year": 2001,
                "source_scope": "regional proxy",
                "source_note": "Nearest station.",
                "url": "https://example.org/climate",
            },
        }
        rich_model = _model(
            historical_metrics={
                "historical_metric_provenance_json": json.dumps(provenance)
            }
        )
        land_tip = CountryMoreInfoPanel._land_metric_tooltip(rich_model, "arable")
        self.assertIn("Source scope: national.", land_tip)
        self.assertIn("Source publication or release year: 2002.", land_tip)
        self.assertIn("https://example.org/fao", land_tip)

        proxy_tip = CountryMoreInfoPanel._climate_context_tooltip(rich_model)
        self.assertIn("territory or regional proxy", proxy_tip)
        self.assertIn("Source document/edition year: 2001.", proxy_tip)

        factbook_model = _model(
            historical_metrics={
                "historical_metric_provenance_json": {
                    "climate_description": {"source": "CIA Factbook 2001"}
                }
            }
        )
        self.assertIn(
            "2001 CIA Factbook",
            CountryMoreInfoPanel._climate_context_tooltip(factbook_model),
        )

        other_model = _model(
            historical_metrics={
                "historical_metric_provenance_json": {
                    "climate_description": {"source": "Local Gazetteer"}
                }
            }
        )
        self.assertIn(
            "describing this territory",
            CountryMoreInfoPanel._climate_context_tooltip(other_model),
        )

    def test_historical_value_scenario_json_fallback(self):
        bad_json = _model(
            historical_metrics={
                "forest_pct_available": False,
                "countryinfo_scenario_values_2001_json": "{bad",
            }
        )
        self.assertIsNone(
            CountryMoreInfoPanel._historical_value(bad_json, "forest_pct")
        )

        valid_json = _model(
            historical_metrics={
                "forest_pct_available": "false",
                "countryinfo_scenario_values_2001_json": json.dumps(
                    {"forest_pct": 12.5}
                ),
            }
        )
        self.assertEqual(
            CountryMoreInfoPanel._historical_value(valid_json, "forest_pct"),
            12.5,
        )

    def test_protected_area_and_national_park_tooltips(self):
        maldives = _model(
            historical_metrics={
                "terrestrial_protected_area_source": "Maldives Ministry of Environment",
                "terrestrial_protected_area_method": "Atoll inventory.",
                "terrestrial_protected_area_source_url": "https://example.org/mv",
                "national_park_land_coverage_pct_2001": 1.25,
            }
        )
        mv_tip = CountryMoreInfoPanel._protected_area_tooltip(maldives)
        self.assertIn("1.2500%", mv_tip)
        self.assertIn("not a direct UNSD observation", mv_tip)

        unsd_pse = _model(
            historical_metrics={
                "id": "PSE",
                "terrestrial_protected_area_source": "UNSD",
            }
        )
        self.assertIn(
            "UN Statistics Division",
            CountryMoreInfoPanel._protected_area_tooltip(unsd_pse),
        )

        reported = _model(
            historical_metrics={
                "terrestrial_protected_area_pct_2000": 8.4,
                "terrestrial_protected_area_source": "National Report",
                "terrestrial_protected_area_method": "GIS",
                "terrestrial_protected_area_source_url": "https://example.org/pa",
            }
        )
        rep_tip = CountryMoreInfoPanel._protected_area_tooltip(reported)
        self.assertIn("8.4%", rep_tip)
        self.assertIn("https://example.org/pa", rep_tip)

        status_only = _model(
            historical_metrics={
                "national_park_status": "documented estimate",
                "national_park_notes": "Park only.",
            }
        )
        self.assertIn(
            "documented estimate",
            CountryMoreInfoPanel._protected_area_tooltip(status_only),
        )

        no_data = _model(historical_metrics={})
        self.assertIn(
            "No matching 2000 observation",
            CountryMoreInfoPanel._protected_area_tooltip(no_data),
        )

        park_model = _model(
            historical_metrics={
                "national_park_land_area_km2_2001": 42.5,
                "national_park_land_coverage_pct_2001": 0.5,
                "national_park_status": "verified",
                "national_park_notes": "Gazetted.",
                "national_park_source_url": "https://example.org/np",
                "national_park_denominator_source_url": "https://example.org/den",
            }
        )
        park_tip = CountryMoreInfoPanel._national_park_tooltip(park_model)
        self.assertIn("42.50 km²; 0.5000% of land area.", park_tip)
        self.assertIn("Denominator source: https://example.org/den.", park_tip)

    def test_hdi_tooltip_fallbacks(self):
        cases = [
            ("official_undp_hdr2025", "UNDP HDR 2025 retrospective"),
            ("official_legacy_method", "older HDR 2003 method"),
            ("calculated_estimate", "not published by UNDP"),
            ("regional_estimate_proxy", "Historical HDI proxy"),
            ("not_applicable", "neutral 0.50 fallback"),
            ("unknown_status", "No historical HDI value"),
        ]
        for status, expected in cases:
            m = _model(historical_metrics={"reference_human_dev_status": status})
            self.assertIn(expected, CountryMoreInfoPanel._country_hdi_tooltip(m))
