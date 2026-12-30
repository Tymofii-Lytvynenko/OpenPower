"""Economic-aid cash is settled once and annual reports reflect the live plan."""

from __future__ import annotations

import polars as pl
import pytest

from modules.base.schema import build_base_schema_registry
from modules.base.systems.economy.budget_system import BudgetSystem
from modules.base.systems.economy.diplomatic_aid_system import DiplomaticAidSystem
from src.shared.economy_meta import RESOURCE_MAPPING
from src.shared.events import EventRealSecond
from src.shared.state import GameState

_YEAR_SECONDS = 365.25 * 24 * 3600
_COUNTRY_IDS = ("CAN", "USA")
# The donor's ordinary annual expense is exactly 1,000; request 50, cap 10.
_AID_EFFECT = pl.DataFrame(
    {
        "treaty_id": ["aid"],
        "country_id": ["CAN"],
        "effect": ["economic_aid_recipient"],
        "value": [0.5],
        "detail": ['["USA"]'],
    }
)


def _world(*, active_aid: bool, fast: bool) -> GameState:
    tables = {
        "countries": pl.DataFrame(
            {
                "id": _COUNTRY_IDS,
                "gdp": [100.0, 20_000.0],
                "trade_expense": [100.0, 0.0],
                "money_reserves": [10_000.0, 10_000.0],
                # Aid must not be scaled by the recipient's policy efficiency.
                "economic_policy_modifier": [0.5, 1.0],
            }
        )
    }
    if fast:
        resources = tuple(sorted(RESOURCE_MAPPING))
        tables["resource_ledger"] = pl.DataFrame(
            {
                "country_id": [country for country in _COUNTRY_IDS for _ in resources],
                "game_resource_id": list(resources) * len(_COUNTRY_IDS),
                "consumption_usd": [0.0] * (len(_COUNTRY_IDS) * len(resources)),
            }
        )
    tables["treaty_effects"] = _AID_EFFECT if active_aid else _AID_EFFECT.clear()
    return GameState(tables=tables)


class _BudgetWithPathCheck(BudgetSystem):
    def __init__(self, expect_fast: bool) -> None:
        super().__init__()
        self.expect_fast = expect_fast

    def _try_process_budget_fast(self, state: GameState, fraction: float) -> bool:
        actual = super()._try_process_budget_fast(state, fraction)
        assert actual is self.expect_fast
        return actual


def _tick(state: GameState, budget: BudgetSystem, fraction: float) -> dict[str, dict]:
    state.events = [EventRealSecond(_YEAR_SECONDS * fraction, False)]
    budget.update(state, 0.1)
    DiplomaticAidSystem().update(state, 0.1)
    return {row["id"]: row for row in state.get_table("countries").to_dicts()}


def _assert_cash_delta(
    aid: dict[str, dict], control: dict[str, dict], settled: float,
) -> None:
    assert aid["USA"]["money_reserves"] == pytest.approx(
        control["USA"]["money_reserves"] - settled, rel=0, abs=1e-8
    )
    assert aid["CAN"]["money_reserves"] == pytest.approx(
        control["CAN"]["money_reserves"] + settled, rel=0, abs=1e-8
    )
    assert sum(row["money_reserves"] for row in aid.values()) == pytest.approx(
        sum(row["money_reserves"] for row in control.values()), rel=0, abs=1e-8
    )


@pytest.mark.parametrize("fast", [True, False])
def test_aid_cash_is_settled_once_in_successive_budget_ticks(fast: bool) -> None:
    aid_state = _world(active_aid=True, fast=fast)
    control = _world(active_aid=False, fast=fast)
    aid_budget = _BudgetWithPathCheck(fast)
    control_budget = _BudgetWithPathCheck(fast)
    settled = 0.0

    for fraction in (0.25, 0.5):
        aid = _tick(aid_state, aid_budget, fraction)
        baseline = _tick(control, control_budget, fraction)
        transfer = aid_state.get_table("diplomatic_aid_transfers")
        assert transfer.height == 1
        annual_amount = transfer.item(0, "annual_amount")
        settled += annual_amount * fraction
        _assert_cash_delta(aid, baseline, settled)
        # A previous aid payment is not part of the operating-expense cap.
        assert annual_amount == pytest.approx(10.0)


@pytest.mark.parametrize("fast", [True, False])
def test_budget_totals_report_current_aid_on_both_sides(fast: bool) -> None:
    aid_state = _world(active_aid=True, fast=fast)
    control = _world(active_aid=False, fast=fast)
    aid = _tick(aid_state, _BudgetWithPathCheck(fast), 0.25)
    baseline = _tick(control, _BudgetWithPathCheck(fast), 0.25)

    assert aid["USA"]["diplomatic_aid_expense"] == pytest.approx(10.0)
    assert aid["CAN"]["diplomatic_aid_income"] == pytest.approx(10.0)
    assert aid["USA"]["total_annual_expense"] == pytest.approx(
        baseline["USA"]["total_annual_expense"] + 10.0
    )
    assert aid["CAN"]["total_annual_revenue"] == pytest.approx(
        baseline["CAN"]["total_annual_revenue"] + 10.0
    )
    assert aid["CAN"]["total_annual_expense"] == pytest.approx(
        baseline["CAN"]["total_annual_expense"]
    )
    assert aid["USA"]["total_annual_revenue"] == pytest.approx(
        baseline["USA"]["total_annual_revenue"]
    )


@pytest.mark.parametrize("fast", [True, False])
@pytest.mark.parametrize("expiry", ["empty", "missing", "unrelated"])
def test_expired_aid_clears_reporting_without_phantom_debits(
    fast: bool, expiry: str,
) -> None:
    aid_state = _world(active_aid=True, fast=fast)
    control = _world(active_aid=False, fast=fast)
    aid_budget = _BudgetWithPathCheck(fast)
    control_budget = _BudgetWithPathCheck(fast)
    _tick(aid_state, aid_budget, 0.25)
    _tick(control, control_budget, 0.25)

    if expiry == "missing":
        aid_state.remove_table("treaty_effects")
    elif expiry == "unrelated":
        aid_state.update_table(
            "treaty_effects", _AID_EFFECT.with_columns(pl.lit("trade").alias("effect"))
        )
    else:
        aid_state.update_table("treaty_effects", _AID_EFFECT.clear())

    # The expiry tick and all later ticks may not charge the previous plan.
    for _ in range(2):
        aid = _tick(aid_state, aid_budget, 0.25)
        baseline = _tick(control, control_budget, 0.25)
        _assert_cash_delta(aid, baseline, settled=2.5)
        assert aid_state.get_table("diplomatic_aid_transfers").is_empty()
        for country in _COUNTRY_IDS:
            row = aid[country]
            assert row["diplomatic_aid_income"] == 0.0
            assert row["diplomatic_aid_expense"] == 0.0
            assert row["total_annual_revenue"] == pytest.approx(
                baseline[country]["total_annual_revenue"]
            )
            assert row["total_annual_expense"] == pytest.approx(
                baseline[country]["total_annual_expense"]
            )


@pytest.mark.parametrize("fast", [True, False])
def test_changed_aid_plan_replaces_previous_budget_contribution(fast: bool) -> None:
    aid_state = _world(active_aid=True, fast=fast)
    control = _world(active_aid=False, fast=fast)
    aid_budget = _BudgetWithPathCheck(fast)
    control_budget = _BudgetWithPathCheck(fast)
    _tick(aid_state, aid_budget, 0.25)
    _tick(control, control_budget, 0.25)

    # Lower the treaty request from 50 to 3, below the donor's cap.
    aid_state.update_table(
        "treaty_effects", _AID_EFFECT.with_columns(pl.lit(0.03).alias("value"))
    )
    aid = _tick(aid_state, aid_budget, 0.5)
    baseline = _tick(control, control_budget, 0.5)
    assert aid_state.get_table("diplomatic_aid_transfers").item(0, "annual_amount") == pytest.approx(3.0)
    _assert_cash_delta(aid, baseline, settled=4.0)
    assert aid["CAN"]["diplomatic_aid_income"] == pytest.approx(3.0)
    assert aid["USA"]["diplomatic_aid_expense"] == pytest.approx(3.0)
    assert aid["CAN"]["total_annual_revenue"] == pytest.approx(
        baseline["CAN"]["total_annual_revenue"] + 3.0
    )
    assert aid["USA"]["total_annual_expense"] == pytest.approx(
        baseline["USA"]["total_annual_expense"] + 3.0
    )


def test_aid_fields_and_transfer_table_have_runtime_schema_contracts() -> None:
    registry = build_base_schema_registry()
    partial_countries = registry.normalize(
        "countries", pl.DataFrame({"id": ["USA"]})
    )
    for column in ("diplomatic_aid_income", "diplomatic_aid_expense"):
        assert partial_countries[column].dtype == pl.Float64
        assert partial_countries.item(0, column) == 0.0
    legacy_state = GameState(tables={"countries": partial_countries})
    registry.ensure_state(legacy_state)
    transfers = legacy_state.get_table("diplomatic_aid_transfers")
    assert transfers.is_empty()
    assert transfers.schema == {
        "treaty_id": pl.Utf8,
        "donor_country_id": pl.Utf8,
        "recipient_country_id": pl.Utf8,
        "annual_amount": pl.Float64,
    }
    assert registry.get("diplomatic_aid_transfers").key_columns == (
        "treaty_id", "donor_country_id", "recipient_country_id"
    )
    assert "treaty_effects" in DiplomaticAidSystem.access.reads
    assert "diplomatic_aid_transfers" in DiplomaticAidSystem.access.writes


def test_fractional_aid_is_not_truncated_in_minimal_integer_state() -> None:
    state = GameState(
        tables={
            "countries": pl.DataFrame(
                {
                    "id": _COUNTRY_IDS,
                    "gdp": [100, 20_000],
                    "trade_expense": [100, 0],
                    "money_reserves": [100, 100],
                    "total_annual_expense": [105, 1000],
                }
            ),
            "treaty_effects": _AID_EFFECT,
        }
    )
    state.events = [EventRealSecond(_YEAR_SECONDS * 0.05, False)]
    DiplomaticAidSystem().update(state, 0.1)
    assert state.get_table("countries")["money_reserves"].to_list() == [100.5, 99.5]
    assert state.get_table("countries")["money_reserves"].dtype == pl.Float64
