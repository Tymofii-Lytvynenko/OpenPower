import json
import unittest
from types import SimpleNamespace

from src.client.ui.panels.country_more_info import CountryMoreInfoPanel


def _model(
    *,
    tag: str = "USA",
    name: str = "United States",
    historical_metrics: dict | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        tag=tag,
        name=name,
        historical_metrics=historical_metrics or {},
    )


class CountryRenderEdgesTest(unittest.TestCase):
    def test_other_land_tooltip_missing_scenario_and_cia_branches(self) -> None:
        missing_model = _model(historical_metrics={})
        missing_tip = CountryMoreInfoPanel._other_land_tooltip(missing_model)
        self.assertIn(
            "No FAOSTAT-compatible observation or scenario estimate is available",
            missing_tip,
        )

        cia_model = _model(
            historical_metrics={
                "scenario_other_land_2001_pct": 12.3456,
                "scenario_other_land_2001_area_1000ha": 100.0,
                "scenario_other_land_2001_reference_period": "2001",
                "scenario_other_land_2001_method": "residual",
                "scenario_other_land_2001_quality": "low",
                "scenario_other_land_2001_source_flag": "Imputed",
                "scenario_other_land_2001_scope": "national",
                "scenario_other_land_2001_source_note": "Scenario note.",
                "scenario_other_land_2001_source_urls": "https://example.org/fao",
                "scenario_cia_land_use_other_2001_pct": 8.5,
                "scenario_cia_land_use_other_2001_scope": "CIA 2001",
                "scenario_cia_land_use_other_2001_source_note": "CIA note.",
                "scenario_cia_land_use_other_2001_source_url": "https://example.org/cia",
            }
        )
        cia_tip = CountryMoreInfoPanel._other_land_tooltip(cia_model)
        self.assertIn("Low-confidence Other land scenario estimate for 2001", cia_tip)
        self.assertIn("Scenario note.", cia_tip)
        self.assertIn("Sources: https://example.org/fao", cia_tip)
        self.assertIn("Separate CIA Factbook 2001 `other` category: 8.5000%", cia_tip)

    def test_historical_rate_area_and_area_tooltip_branches(self) -> None:
        panel = CountryMoreInfoPanel()
        empty_model = _model(historical_metrics={})
        self.assertEqual(panel._historical_rate(empty_model, "birth_rate"), "—")
        self.assertEqual(
            panel._historical_area(empty_model, "reference_water_area_km2"), "—"
        )
        self.assertEqual(
            panel._historical_area_tooltip(empty_model, "reference_water_area_km2"),
            "No sourced historical area observation is available for this country.",
        )

        provenance = {
            "reference_water_area_km2": {
                "source": "WDI",
                "observation_year": 2001,
                "source_year": 2024,
                "source_scope": "national",
                "source_note": "Inland water note.",
                "url": "https://example.org/water",
            }
        }
        water_model = _model(
            historical_metrics={
                "birth_rate": 12.5,
                "reference_water_area_km2": 1500.0,
                "historical_metric_provenance_json": json.dumps(provenance),
            }
        )
        self.assertEqual(panel._historical_rate(water_model, "birth_rate"), "12.50 ‰")
        self.assertEqual(
            panel._historical_area(water_model, "reference_water_area_km2"), "1 500"
        )
        water_tip = panel._historical_area_tooltip(
            water_model, "reference_water_area_km2"
        )
        self.assertIn("Historical national inland-water area: 1 500 km²", water_tip)
        self.assertIn("Source edition year: 2024.", water_tip)
        self.assertIn("Inland water note.", water_tip)
        self.assertIn("Source: https://example.org/water", water_tip)

    def test_historical_demographics_tooltip_branches(self) -> None:
        panel = CountryMoreInfoPanel()
        empty_tip = panel._historical_demographics_tooltip(
            _model(historical_metrics={})
        )
        self.assertIn("PIP $3/day (2021 PPP) poverty headcount: unavailable", empty_tip)

        provenance = {
            "historical_poverty_rate_pct": {
                "source": "National Survey",
                "observation_year": 2001,
                "source_year": 2003,
            }
        }
        rich_model = _model(
            historical_metrics={
                "fertility_rate": 2.15,
                "life_expectancy": 77.4,
                "historical_poverty_rate_pct": 14.2,
                "historical_metric_provenance_json": json.dumps(provenance),
                "gameplay_poverty_estimate_3usd_2021_ppp_model_type": "not_estimated",
                "gameplay_poverty_estimate_3usd_2021_ppp_source_note": "missing HDI",
            }
        )
        rich_tip = panel._historical_demographics_tooltip(rich_model)
        self.assertIn("fertility: 2.15 children/woman", rich_tip)
        self.assertIn("life expectancy: 77.40 years", rich_tip)
        self.assertIn("National Survey, source year 2003", rich_tip)
        self.assertIn(
            "PIP $3/day (2021 PPP) poverty headcount: unavailable",
            rich_tip,
        )

    def test_development_supplement_tooltip_empty_and_populated(self) -> None:
        empty_tip = CountryMoreInfoPanel._development_supplement_tooltip(
            _model(historical_metrics={})
        )
        self.assertIn(
            "No separate WDI or Barro-Lee education/income supplement is available",
            empty_tip,
        )

        populated = _model(
            historical_metrics={
                "historical_school_life_expectancy_wdi_years_2001": 15.25,
                "historical_school_life_expectancy_wdi_years_2001_observation_year": 2001,
                "historical_school_life_expectancy_wdi_years_2001_source": "WDI",
                "historical_school_life_expectancy_wdi_years_2001_source_scope": "national",
                "historical_school_life_expectancy_wdi_years_2001_source_note": "Primary to tertiary.",
                "historical_school_life_expectancy_wdi_years_2001_source_url": "https://example.org/wdi",
            }
        )
        populated_tip = CountryMoreInfoPanel._development_supplement_tooltip(populated)
        self.assertIn("School life expectancy (years): 15.25", populated_tip)
        self.assertIn("Primary to tertiary.", populated_tip)
        self.assertIn("Source: https://example.org/wdi", populated_tip)

    def test_country_hdi_tooltip_metadata_and_not_reported_branches(self) -> None:
        cases = (
            (
                {
                    "reference_human_dev_status": "official_legacy_method",
                    "reference_human_dev_method": "HDR 2003",
                    "reference_human_dev_source": "UNDP",
                    "reference_human_dev_source_url": "https://example.org/hdr2003",
                },
                (
                    "older HDR 2003 method",
                    "HDR 2003",
                    "Source: UNDP.",
                    "https://example.org/hdr2003",
                ),
            ),
            (
                {
                    "reference_human_dev_status": "calculated_estimate",
                    "reference_human_dev_method": "Composite",
                    "reference_human_dev_source": "OpenPower",
                    "reference_human_dev_source_url": "https://example.org/est",
                },
                (
                    "Estimated 2001 HDI; not published by UNDP.",
                    "Composite",
                    "Source: OpenPower.",
                    "https://example.org/est",
                ),
            ),
            (
                {
                    "reference_human_dev_status": "regional_estimate_proxy",
                    "reference_human_dev_method": "Regional",
                    "reference_human_dev_source": "UN",
                    "reference_human_dev_source_url": "https://example.org/proxy",
                },
                (
                    "Historical HDI proxy, not a comparable UNDP 2001 country observation.",
                    "Regional",
                    "Source: UN.",
                    "https://example.org/proxy",
                ),
            ),
            (
                {
                    "reference_human_dev_status": "not_reported",
                    "reference_human_dev": 0.72,
                },
                ("Human development index for 2001.",),
            ),
            (
                {
                    "reference_human_dev_status": "not_applicable",
                    "reference_human_dev_method": "No data.",
                },
                ("neutral 0.50 fallback", "No data."),
            ),
        )
        for metrics, expected_fragments in cases:
            with self.subTest(status=metrics["reference_human_dev_status"]):
                tip = CountryMoreInfoPanel._country_hdi_tooltip(
                    _model(historical_metrics=metrics)
                )
                for fragment in expected_fragments:
                    self.assertIn(fragment, tip)
