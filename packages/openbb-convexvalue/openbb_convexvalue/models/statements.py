"""US GAAP statements and statement growth through the ConvexValue FMP proxy.

Six fetchers over ``POST fmp/stable/<endpoint>`` (FMP stable), each bound to an
official ``openbb_core`` standard model:

- ``ConvexvalueIncomeStatementFetcher``  -> ``income_statement.IncomeStatementData``
  (``income-statement`` / ``income-statement-ttm``);
- ``ConvexvalueBalanceSheetFetcher``     -> ``balance_sheet.BalanceSheetData``
  (``balance-sheet-statement`` / ``balance-sheet-statement-ttm``);
- ``ConvexvalueCashFlowFetcher``         -> ``cash_flow.CashFlowStatementData``
  (``cash-flow-statement`` / ``cash-flow-statement-ttm``);
- ``ConvexvalueIncomeGrowthFetcher``     -> ``income_statement_growth.IncomeStatementGrowthData``
  (``income-statement-growth``);
- ``ConvexvalueBalanceGrowthFetcher``    -> ``balance_sheet_growth.BalanceSheetGrowthData``
  (``balance-sheet-statement-growth``);
- ``ConvexvalueCashGrowthFetcher``       -> ``cash_flow_growth.CashFlowStatementGrowthData``
  (``cash-flow-statement-growth``).

Field mapping: rows are flattened from FMP camelCase with ``snake_keys`` and the
``Data`` classes re-declare the FMP field set as typed columns (``Data`` allows
extra columns, so unknown metrics survive). The head keys follow the standard
models: ``date -> period_ending``, ``period -> fiscal_period``,
``calendarYear -> fiscal_year``, ``reportedCurrency -> reported_currency``; the
rest of the aliases only cover the names where ``snake_case(upstream)`` differs
from the standard field spelling (``eps -> basic_earnings_per_share`` etc.).

Semantics shared by all six: ``period`` picks annual/quarter, with ``ttm``
routed to the dedicated ``*-ttm`` endpoint (no ``period`` travels upstream) and
missing ``period`` stamped ``fiscal_period="TTM"``; ``limit`` (default 5) is
sent upstream by the statement reads and applied locally by every fetcher —
results are sorted ``period_ending`` descending (ties/None last) and truncated
after sorting. A true empty list is an empty success; an FMP error object or a
non-array payload fails with ``ConvexValueError``. The growth payloads' known
``Activites`` misspellings are corrected before mapping.
"""

from __future__ import annotations

import math
from datetime import date as dateType
from datetime import datetime
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.balance_sheet import (
    BalanceSheetData,
    BalanceSheetQueryParams,
)
from openbb_core.provider.standard_models.balance_sheet_growth import (
    BalanceSheetGrowthData,
    BalanceSheetGrowthQueryParams,
)
from openbb_core.provider.standard_models.cash_flow import (
    CashFlowStatementData,
    CashFlowStatementQueryParams,
)
from openbb_core.provider.standard_models.cash_flow_growth import (
    CashFlowStatementGrowthData,
    CashFlowStatementGrowthQueryParams,
)
from openbb_core.provider.standard_models.income_statement import (
    IncomeStatementData,
    IncomeStatementQueryParams,
)
from openbb_core.provider.standard_models.income_statement_growth import (
    IncomeStatementGrowthData,
    IncomeStatementGrowthQueryParams,
)
from pydantic import Field, ValidationError

from ..errors import ConvexValueError
from ..fmp import (
    SOURCE_NAME,
    fetch_fmp_rows,
    finalize_rows,
    snake_keys,
    strip_suffix,
    to_fmp_symbol,
)
from ..transport import command_scope
from .strict_text import strict_upper_symbol_validator

#: Query ``period`` value that routes to the dedicated ``*-ttm`` endpoints.
TTM_PERIOD = "ttm"

#: ``fiscal_period`` stamped on TTM rows whose payload carries no ``period`` key.
_TTM_FISCAL_PERIOD = "TTM"

#: Upstream key suffix used by the ``*-ttm`` statement endpoints.
_TTM_SUFFIX = "TTM"

#: Default ``limit`` of every fetcher in this module.
DEFAULT_LIMIT = 5

#: Placeholder strings FMP prints for a missing cell (blank, dash, nulls).
_PLACEHOLDER_STRINGS = ("", "-", "n/a", "na", "null", "none")

#: The cash-flow growth payload spells five keys with ``Activites`` (verified upstream quirk);
#: corrected before mapping so they land on the standard ``Activities`` field names.
GROWTH_KEY_FIXES: dict[str, str] = {
    "growthNetCashProvidedByOperatingActivites": "growthNetCashProvidedByOperatingActivities",
    "growthNetCashUsedForInvestingActivites": "growthNetCashUsedForInvestingActivities",
    "growthNetCashUsedProvidedByFinancingActivites": "growthNetCashUsedProvidedByFinancingActivities",
    "growthOtherFinancingActivites": "growthOtherFinancingActivities",
    "growthOtherInvestingActivites": "growthOtherInvestingActivities",
}

#: Head-key aliases shared by every statement/growth ``Data`` class. Entries map
#: ``field -> snake_case(upstream key)`` because rows are normalized with
#: ``snake_keys`` before validation (``date``/``period`` pass through unchanged;
#: FMP's ``fillingDate`` typo becomes ``filling_date``).
HEAD_ALIASES: dict[str, str] = {
    "period_ending": "date",
    "fiscal_period": "period",
    "fiscal_year": "calendar_year",
    "filing_date": "filling_date",
}

#: Income-statement aliases: standard names that differ from ``snake_case(upstream)``.
INCOME_ALIASES: dict[str, str] = {
    **HEAD_ALIASES,
    "general_and_admin_expense": "general_and_administrative_expenses",
    "research_and_development_expense": "research_and_development_expenses",
    "selling_and_marketing_expense": "selling_and_marketing_expenses",
    "selling_general_and_admin_expense": "selling_general_and_administrative_expenses",
    "total_operating_expenses": "operating_expenses",
    "total_operating_income": "operating_income",
    "total_other_income_expenses": "total_other_income_expenses_net",
    "total_pre_tax_income": "income_before_tax",
    "total_interest_expense": "interest_expense",
    "consolidated_net_income": "net_income",
    "basic_earnings_per_share": "eps",
    "diluted_earnings_per_share": "eps_diluted",
    "weighted_average_basic_shares_outstanding": "weighted_average_shs_out",
    "weighted_average_diluted_shares_outstanding": "weighted_average_shs_out_dil",
}

#: Balance-sheet aliases (FMP's ``totalNonCurrentAssets`` -> standard ``non_current_assets``).
BALANCE_ALIASES: dict[str, str] = {
    **HEAD_ALIASES,
    "non_current_assets": "total_non_current_assets",
}

#: Cash-flow statement aliases: every FMP key maps mechanically onto the field names below.
CASH_ALIASES: dict[str, str] = dict(HEAD_ALIASES)

#: Income-statement growth aliases (``growthEPS`` etc. -> the standard field spellings).
INCOME_GROWTH_ALIASES: dict[str, str] = {
    **HEAD_ALIASES,
    "growth_basic_earnings_per_share": "growth_eps",
    "growth_diluted_earnings_per_share": "growth_eps_diluted",
    "growth_gross_profit_margin": "growth_gross_profit_ratio",
    "growth_consolidated_net_income": "growth_net_income",
    "growth_weighted_average_basic_shares_outstanding": "growth_weighted_average_shs_out",
    "growth_weighted_average_diluted_shares_outstanding": "growth_weighted_average_shs_out_dil",
    "growth_general_and_admin_expense": "growth_general_and_administrative_expenses",
    "growth_research_and_development_expense": "growth_research_and_development_expenses",
    "growth_selling_and_marketing_expense": "growth_selling_and_marketing_expenses",
}

#: Balance-sheet growth aliases (upstream's ``growthOthertotalStockholdersEquity`` typo included).
BALANCE_GROWTH_ALIASES: dict[str, str] = {
    **HEAD_ALIASES,
    "growth_other_total_shareholders_equity": "growth_othertotal_stockholders_equity",
    "growth_prepaid_expenses": "growth_prepaids",
    "growth_accumulated_other_comprehensive_income": "growth_accumulated_other_comprehensive_income_loss",
}

#: Cash-flow growth aliases (FMP's compact upstream spellings -> the standard field names).
CASH_GROWTH_ALIASES: dict[str, str] = {
    **HEAD_ALIASES,
    "growth_acquisitions": "growth_acquisitions_net",
    "growth_sale_and_maturity_of_investments": "growth_sales_maturities_of_investments",
    "growth_net_cash_from_operating_activities": "growth_net_cash_provided_by_operating_activities",
    "growth_net_cash_from_investing_activities": "growth_net_cash_used_for_investing_activities",
    "growth_net_cash_from_financing_activities": "growth_net_cash_used_provided_by_financing_activities",
    "growth_purchase_of_investment_securities": "growth_purchases_of_investments",
    "growth_account_receivables": "growth_accounts_receivables",
    "growth_account_payable": "growth_accounts_payables",
    "growth_purchase_of_property_plant_and_equipment": "growth_investments_in_property_plant_and_equipment",
    "growth_repayment_of_debt": "growth_debt_repayment",
    "growth_net_change_in_cash_and_equivalents": "growth_net_change_in_cash",
    "growth_effect_of_exchange_rate_changes_on_cash": "growth_effect_of_forex_changes_on_cash",
    "growth_net_equity_issuance": "growth_net_stock_issuance",
    "growth_common_equity_issuance": "growth_common_stock_issued",
    "growth_common_equity_repurchased": "growth_common_stock_repurchased",
}


def _clean_cell(value: Any) -> Any:
    """One upstream cell: blanks/placeholder strings and non-finite numbers become ``None``.

    A real ``0``/``0.0`` is data and stays; a numeric string stays a string and
    is coerced by the model; a magnitude ``float()`` cannot hold (``1e999``) is
    a missing value — the platform JSON never carries an illegal constant.
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return None if text.lower() in _PLACEHOLDER_STRINGS else text
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, int):
        try:
            return value if math.isfinite(float(value)) else None
        except OverflowError:
            return None
    return value


def _prepare_row(row: dict[str, Any], *, suffix: str | None = None) -> dict[str, Any]:
    """Normalize one upstream row: apply key fixes, strip a TTM suffix, clean cells, snake_case.

    After stripping ``suffix`` from the metric keys, a row that carries no
    ``period`` key gets ``fiscal_period="TTM"`` (the ``*-ttm`` endpoints do not
    send ``period``; when upstream does send one, its value is kept).
    """
    prepared = {**row}
    if suffix:
        prepared = strip_suffix(prepared, suffix)
        if "period" not in prepared:
            prepared["period"] = _TTM_FISCAL_PERIOD
    return snake_keys({key: _clean_cell(value) for key, value in prepared.items()})


def _validate_rows(rows: list[dict[str, Any]], data_cls: type[Data]) -> list[Data]:
    """Validate each normalized row into ``data_cls``; a malformed row fails with a named error."""
    records: list[Data] = []
    for row in rows:
        try:
            records.append(data_cls.model_validate(row))
        except ValidationError as exc:
            detail = "; ".join(
                f"{'.'.join(map(str, error['loc'])) or '<row>'}: {error['msg']}" for error in exc.errors()[:3]
            )
            raise ConvexValueError(f"FMP statement row failed validation: {detail}") from exc
    return records


async def _fetch_rows(
    credentials: dict[str, str] | None,
    *,
    endpoint: str,
    symbol: str,
    period: str | None,
    limit: int | None,
    key_fixes: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """One upstream read: ``fetch_fmp_rows`` inside the command scope, with optional key fixes."""
    with command_scope(credentials):
        rows = await fetch_fmp_rows(endpoint, symbol=to_fmp_symbol(symbol), period=period, limit=limit)
    if key_fixes:
        rows = [{key_fixes.get(key, key): value for key, value in row.items()} for row in rows]
    return rows


def _transform_rows(
    query: Any,
    data: list[dict[str, Any]],
    data_cls: type[Data],
    *,
    suffix: str | None = None,
) -> AnnotatedResult[list[Data]]:
    """Shared ``transform_data``: normalize, validate, sort ``period_ending`` desc, truncate."""
    prepared = [_prepare_row(row, suffix=suffix) for row in data]
    records = _validate_rows(prepared, data_cls)
    return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.period_ending, source=SOURCE_NAME)


def _statement_period(query: Any) -> str | None:
    """The upstream ``period`` value: annual/quarter travel; TTM reads the dedicated endpoint."""
    return None if query.period == TTM_PERIOD else query.period


# --------------------------------------------------------------------------- #
# Query params (official standard bases + the CV period/limit contract)
# --------------------------------------------------------------------------- #


class ConvexvalueIncomeStatementQueryParams(IncomeStatementQueryParams):
    """Income statement query (annual default, quarter and TTM supported)."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter", "ttm"] = Field(default="annual", description="Reporting period.")
    limit: int | None = Field(
        default=DEFAULT_LIMIT, ge=1, description="Max records to return (applied locally after sorting)."
    )


class ConvexvalueBalanceSheetQueryParams(BalanceSheetQueryParams):
    """Balance sheet query (annual default, quarter and TTM supported)."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter", "ttm"] = Field(default="annual", description="Reporting period.")
    limit: int | None = Field(
        default=DEFAULT_LIMIT, ge=1, description="Max records to return (applied locally after sorting)."
    )


class ConvexvalueCashFlowQueryParams(CashFlowStatementQueryParams):
    """Cash flow statement query (annual default, quarter and TTM supported)."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter", "ttm"] = Field(default="annual", description="Reporting period.")
    limit: int | None = Field(
        default=DEFAULT_LIMIT, ge=1, description="Max records to return (applied locally after sorting)."
    )


class ConvexvalueIncomeGrowthQueryParams(IncomeStatementGrowthQueryParams):
    """Income statement growth query (annual default or quarter)."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter"] = Field(default="annual", description="Reporting period.")
    limit: int | None = Field(
        default=DEFAULT_LIMIT, ge=1, description="Max records to return (applied locally after sorting)."
    )


class ConvexvalueBalanceGrowthQueryParams(BalanceSheetGrowthQueryParams):
    """Balance sheet growth query (annual default or quarter)."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter"] = Field(default="annual", description="Reporting period.")
    limit: int | None = Field(
        default=DEFAULT_LIMIT, ge=1, description="Max records to return (applied locally after sorting)."
    )


class ConvexvalueCashGrowthQueryParams(CashFlowStatementGrowthQueryParams):
    """Cash flow statement growth query (annual default or quarter)."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter"] = Field(default="annual", description="Reporting period.")
    limit: int | None = Field(
        default=DEFAULT_LIMIT, ge=1, description="Max records to return (applied locally after sorting)."
    )


# --------------------------------------------------------------------------- #
# Data models (official standard bases + the re-declared FMP field set)
# --------------------------------------------------------------------------- #


class ConvexvalueIncomeStatementData(IncomeStatementData):
    """Income statement row: the standard head fields plus the FMP metric columns."""

    __alias_dict__ = INCOME_ALIASES

    filing_date: dateType | None = Field(default=None)
    accepted_date: datetime | None = Field(default=None)
    cik: str | None = Field(default=None)
    symbol: str | None = Field(default=None)
    reported_currency: str | None = Field(default=None)
    revenue: int | None = Field(default=None)
    cost_of_revenue: int | None = Field(default=None)
    gross_profit: int | None = Field(default=None)
    general_and_admin_expense: int | None = Field(default=None)
    research_and_development_expense: int | None = Field(default=None)
    selling_and_marketing_expense: int | None = Field(default=None)
    selling_general_and_admin_expense: int | None = Field(default=None)
    other_expenses: int | None = Field(default=None)
    total_operating_expenses: int | None = Field(default=None)
    cost_and_expenses: int | None = Field(default=None)
    interest_income: int | None = Field(default=None)
    total_interest_expense: int | None = Field(default=None)
    net_interest_income: int | None = Field(default=None)
    depreciation_and_amortization: int | None = Field(default=None)
    ebit: int | None = Field(default=None)
    ebitda: int | None = Field(default=None)
    total_operating_income: int | None = Field(default=None)
    non_operating_income_excluding_interest: int | None = Field(default=None)
    net_income_from_continuing_operations: int | None = Field(default=None)
    net_income_from_discontinued_operations: int | None = Field(default=None)
    total_other_income_expenses: int | None = Field(default=None)
    total_pre_tax_income: int | None = Field(default=None)
    income_tax_expense: int | None = Field(default=None)
    other_adjustments_to_net_income: int | None = Field(default=None)
    net_income_deductions: int | None = Field(default=None)
    consolidated_net_income: int | None = Field(default=None)
    bottom_line_net_income: int | None = Field(default=None)
    basic_earnings_per_share: float | None = Field(default=None)
    diluted_earnings_per_share: float | None = Field(default=None)
    weighted_average_basic_shares_outstanding: int | None = Field(default=None)
    weighted_average_diluted_shares_outstanding: int | None = Field(default=None)


class ConvexvalueBalanceSheetData(BalanceSheetData):
    """Balance sheet row: the standard head fields plus the FMP metric columns."""

    __alias_dict__ = BALANCE_ALIASES

    filing_date: dateType | None = Field(default=None)
    accepted_date: datetime | None = Field(default=None)
    cik: str | None = Field(default=None)
    symbol: str | None = Field(default=None)
    reported_currency: str | None = Field(default=None)
    account_payables: int | None = Field(default=None)
    accounts_receivables: int | None = Field(default=None)
    accrued_expenses: int | None = Field(default=None)
    accumulated_other_comprehensive_income_loss: int | None = Field(default=None)
    additional_paid_in_capital: int | None = Field(default=None)
    capital_lease_obligations: int | None = Field(default=None)
    capital_lease_obligations_current: int | None = Field(default=None)
    capital_lease_obligations_non_current: int | None = Field(default=None)
    cash_and_cash_equivalents: int | None = Field(default=None)
    cash_and_short_term_investments: int | None = Field(default=None)
    common_stock: int | None = Field(default=None)
    deferred_revenue: int | None = Field(default=None)
    deferred_revenue_non_current: int | None = Field(default=None)
    deferred_tax_liabilities_non_current: int | None = Field(default=None)
    goodwill: int | None = Field(default=None)
    goodwill_and_intangible_assets: int | None = Field(default=None)
    intangible_assets: int | None = Field(default=None)
    inventory: int | None = Field(default=None)
    long_term_debt: int | None = Field(default=None)
    long_term_investments: int | None = Field(default=None)
    minority_interest: int | None = Field(default=None)
    net_debt: int | None = Field(default=None)
    net_receivables: int | None = Field(default=None)
    other_assets: int | None = Field(default=None)
    other_current_assets: int | None = Field(default=None)
    other_current_liabilities: int | None = Field(default=None)
    other_liabilities: int | None = Field(default=None)
    other_non_current_assets: int | None = Field(default=None)
    other_non_current_liabilities: int | None = Field(default=None)
    other_payables: int | None = Field(default=None)
    other_receivables: int | None = Field(default=None)
    other_total_stockholders_equity: int | None = Field(default=None)
    preferred_stock: int | None = Field(default=None)
    prepaids: int | None = Field(default=None)
    property_plant_equipment_net: int | None = Field(default=None)
    retained_earnings: int | None = Field(default=None)
    short_term_debt: int | None = Field(default=None)
    short_term_investments: int | None = Field(default=None)
    tax_assets: int | None = Field(default=None)
    tax_payables: int | None = Field(default=None)
    total_assets: int | None = Field(default=None)
    total_current_assets: int | None = Field(default=None)
    total_current_liabilities: int | None = Field(default=None)
    total_debt: int | None = Field(default=None)
    total_equity: int | None = Field(default=None)
    total_investments: int | None = Field(default=None)
    total_liabilities: int | None = Field(default=None)
    total_liabilities_and_total_equity: int | None = Field(default=None)
    total_non_current_assets: int | None = Field(default=None)
    total_non_current_liabilities: int | None = Field(default=None)
    total_payables: int | None = Field(default=None)
    total_stockholders_equity: int | None = Field(default=None)
    treasury_stock: int | None = Field(default=None)


class ConvexvalueCashFlowData(CashFlowStatementData):
    """Cash flow statement row: the standard head fields plus the FMP metric columns."""

    __alias_dict__ = CASH_ALIASES

    filing_date: dateType | None = Field(default=None)
    accepted_date: datetime | None = Field(default=None)
    cik: str | None = Field(default=None)
    symbol: str | None = Field(default=None)
    reported_currency: str | None = Field(default=None)
    accounts_payables: int | None = Field(default=None)
    accounts_receivables: int | None = Field(default=None)
    acquisitions_net: int | None = Field(default=None)
    capital_expenditure: int | None = Field(default=None)
    cash_at_beginning_of_period: int | None = Field(default=None)
    cash_at_end_of_period: int | None = Field(default=None)
    change_in_working_capital: int | None = Field(default=None)
    common_dividends_paid: int | None = Field(default=None)
    common_stock_issuance: int | None = Field(default=None)
    common_stock_repurchased: int | None = Field(default=None)
    deferred_income_tax: int | None = Field(default=None)
    depreciation_and_amortization: int | None = Field(default=None)
    effect_of_forex_changes_on_cash: int | None = Field(default=None)
    free_cash_flow: int | None = Field(default=None)
    income_taxes_paid: int | None = Field(default=None)
    interest_paid: int | None = Field(default=None)
    inventory: int | None = Field(default=None)
    investments_in_property_plant_and_equipment: int | None = Field(default=None)
    long_term_net_debt_issuance: int | None = Field(default=None)
    net_cash_provided_by_financing_activities: int | None = Field(default=None)
    net_cash_provided_by_investing_activities: int | None = Field(default=None)
    net_cash_provided_by_operating_activities: int | None = Field(default=None)
    net_change_in_cash: int | None = Field(default=None)
    net_common_stock_issuance: int | None = Field(default=None)
    net_debt_issuance: int | None = Field(default=None)
    net_dividends_paid: int | None = Field(default=None)
    net_income: int | None = Field(default=None)
    net_preferred_stock_issuance: int | None = Field(default=None)
    net_stock_issuance: int | None = Field(default=None)
    operating_cash_flow: int | None = Field(default=None)
    other_financing_activities: int | None = Field(default=None)
    other_investing_activities: int | None = Field(default=None)
    other_non_cash_items: int | None = Field(default=None)
    other_working_capital: int | None = Field(default=None)
    preferred_dividends_paid: int | None = Field(default=None)
    purchases_of_investments: int | None = Field(default=None)
    sales_maturities_of_investments: int | None = Field(default=None)
    short_term_net_debt_issuance: int | None = Field(default=None)
    stock_based_compensation: int | None = Field(default=None)


class ConvexvalueIncomeGrowthData(IncomeStatementGrowthData):
    """Income statement growth row: the standard head fields plus the FMP growth columns."""

    __alias_dict__ = INCOME_GROWTH_ALIASES

    symbol: str | None = Field(default=None)
    reported_currency: str | None = Field(default=None)
    growth_revenue: float | None = Field(default=None)
    growth_cost_of_revenue: float | None = Field(default=None)
    growth_gross_profit: float | None = Field(default=None)
    growth_gross_profit_margin: float | None = Field(default=None)
    growth_general_and_admin_expense: float | None = Field(default=None)
    growth_research_and_development_expense: float | None = Field(default=None)
    growth_selling_and_marketing_expense: float | None = Field(default=None)
    growth_other_expenses: float | None = Field(default=None)
    growth_operating_expenses: float | None = Field(default=None)
    growth_cost_and_expenses: float | None = Field(default=None)
    growth_depreciation_and_amortization: float | None = Field(default=None)
    growth_interest_income: float | None = Field(default=None)
    growth_interest_expense: float | None = Field(default=None)
    growth_net_interest_income: float | None = Field(default=None)
    growth_ebit: float | None = Field(default=None)
    growth_ebitda: float | None = Field(default=None)
    growth_operating_income: float | None = Field(default=None)
    growth_non_operating_income_excluding_interest: float | None = Field(default=None)
    growth_total_other_income_expenses_net: float | None = Field(default=None)
    growth_other_adjustments_to_net_income: float | None = Field(default=None)
    growth_net_income_deductions: float | None = Field(default=None)
    growth_income_before_tax: float | None = Field(default=None)
    growth_income_tax_expense: float | None = Field(default=None)
    growth_net_income_from_continuing_operations: float | None = Field(default=None)
    growth_consolidated_net_income: float | None = Field(default=None)
    growth_basic_earnings_per_share: float | None = Field(default=None)
    growth_diluted_earnings_per_share: float | None = Field(default=None)
    growth_weighted_average_basic_shares_outstanding: float | None = Field(default=None)
    growth_weighted_average_diluted_shares_outstanding: float | None = Field(default=None)


class ConvexvalueBalanceGrowthData(BalanceSheetGrowthData):
    """Balance sheet growth row: the standard head fields plus the FMP growth columns."""

    __alias_dict__ = BALANCE_GROWTH_ALIASES

    symbol: str | None = Field(default=None)
    reported_currency: str | None = Field(default=None)
    growth_cash_and_cash_equivalents: float | None = Field(default=None)
    growth_short_term_investments: float | None = Field(default=None)
    growth_cash_and_short_term_investments: float | None = Field(default=None)
    growth_accounts_receivables: float | None = Field(default=None)
    growth_other_receivables: float | None = Field(default=None)
    growth_net_receivables: float | None = Field(default=None)
    growth_inventory: float | None = Field(default=None)
    growth_other_current_assets: float | None = Field(default=None)
    growth_total_current_assets: float | None = Field(default=None)
    growth_property_plant_equipment_net: float | None = Field(default=None)
    growth_goodwill: float | None = Field(default=None)
    growth_intangible_assets: float | None = Field(default=None)
    growth_goodwill_and_intangible_assets: float | None = Field(default=None)
    growth_long_term_investments: float | None = Field(default=None)
    growth_tax_assets: float | None = Field(default=None)
    growth_other_non_current_assets: float | None = Field(default=None)
    growth_total_non_current_assets: float | None = Field(default=None)
    growth_other_assets: float | None = Field(default=None)
    growth_total_assets: float | None = Field(default=None)
    growth_account_payables: float | None = Field(default=None)
    growth_other_payables: float | None = Field(default=None)
    growth_total_payables: float | None = Field(default=None)
    growth_accrued_expenses: float | None = Field(default=None)
    growth_prepaid_expenses: float | None = Field(default=None)
    growth_capital_lease_obligations_current: float | None = Field(default=None)
    growth_short_term_debt: float | None = Field(default=None)
    growth_tax_payables: float | None = Field(default=None)
    growth_deferred_revenue: float | None = Field(default=None)
    growth_other_current_liabilities: float | None = Field(default=None)
    growth_total_current_liabilities: float | None = Field(default=None)
    growth_deferred_revenue_non_current: float | None = Field(default=None)
    growth_long_term_debt: float | None = Field(default=None)
    growth_deferred_tax_liabilities_non_current: float | None = Field(default=None)
    growth_other_non_current_liabilities: float | None = Field(default=None)
    growth_total_non_current_liabilities: float | None = Field(default=None)
    growth_other_liabilities: float | None = Field(default=None)
    growth_total_liabilities: float | None = Field(default=None)
    growth_retained_earnings: float | None = Field(default=None)
    growth_accumulated_other_comprehensive_income: float | None = Field(default=None)
    growth_minority_interest: float | None = Field(default=None)
    growth_additional_paid_in_capital: float | None = Field(default=None)
    growth_other_total_shareholders_equity: float | None = Field(default=None)
    growth_total_shareholders_equity: float | None = Field(default=None)
    growth_common_stock: float | None = Field(default=None)
    growth_preferred_stock: float | None = Field(default=None)
    growth_treasury_stock: float | None = Field(default=None)
    growth_total_equity: float | None = Field(default=None)
    growth_total_liabilities_and_shareholders_equity: float | None = Field(default=None)
    growth_total_investments: float | None = Field(default=None)
    growth_total_debt: float | None = Field(default=None)
    growth_net_debt: float | None = Field(default=None)


class ConvexvalueCashGrowthData(CashFlowStatementGrowthData):
    """Cash flow statement growth row: the standard head fields plus the FMP growth columns."""

    __alias_dict__ = CASH_GROWTH_ALIASES

    symbol: str | None = Field(default=None)
    reported_currency: str | None = Field(default=None)
    growth_net_income: float | None = Field(default=None)
    growth_depreciation_and_amortization: float | None = Field(default=None)
    growth_deferred_income_tax: float | None = Field(default=None)
    growth_stock_based_compensation: float | None = Field(default=None)
    growth_change_in_working_capital: float | None = Field(default=None)
    growth_account_receivables: float | None = Field(default=None)
    growth_inventory: float | None = Field(default=None)
    growth_account_payable: float | None = Field(default=None)
    growth_other_working_capital: float | None = Field(default=None)
    growth_other_non_cash_items: float | None = Field(default=None)
    growth_net_cash_from_operating_activities: float | None = Field(default=None)
    growth_purchase_of_property_plant_and_equipment: float | None = Field(default=None)
    growth_acquisitions: float | None = Field(default=None)
    growth_purchase_of_investment_securities: float | None = Field(default=None)
    growth_sale_and_maturity_of_investments: float | None = Field(default=None)
    growth_other_investing_activities: float | None = Field(default=None)
    growth_net_cash_from_investing_activities: float | None = Field(default=None)
    growth_short_term_net_debt_issuance: float | None = Field(default=None)
    growth_long_term_net_debt_issuance: float | None = Field(default=None)
    growth_net_debt_issuance: float | None = Field(default=None)
    growth_repayment_of_debt: float | None = Field(default=None)
    growth_common_equity_issuance: float | None = Field(default=None)
    growth_common_equity_repurchased: float | None = Field(default=None)
    growth_net_equity_issuance: float | None = Field(default=None)
    growth_dividends_paid: float | None = Field(default=None)
    growth_preferred_dividends_paid: float | None = Field(default=None)
    growth_other_financing_activities: float | None = Field(default=None)
    growth_net_cash_from_financing_activities: float | None = Field(default=None)
    growth_effect_of_exchange_rate_changes_on_cash: float | None = Field(default=None)
    growth_net_change_in_cash_and_equivalents: float | None = Field(default=None)
    growth_cash_at_beginning_of_period: float | None = Field(default=None)
    growth_cash_at_end_of_period: float | None = Field(default=None)
    growth_operating_cash_flow: float | None = Field(default=None)
    growth_capital_expenditure: float | None = Field(default=None)
    growth_income_taxes_paid: float | None = Field(default=None)
    growth_interest_paid: float | None = Field(default=None)
    growth_free_cash_flow: float | None = Field(default=None)


# --------------------------------------------------------------------------- #
# Fetchers
# --------------------------------------------------------------------------- #


class ConvexvalueIncomeStatementFetcher(
    Fetcher[ConvexvalueIncomeStatementQueryParams, list[ConvexvalueIncomeStatementData]]
):
    """Fetch income statements through ConvexValue (the official IncomeStatement model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueIncomeStatementQueryParams:
        return ConvexvalueIncomeStatementQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueIncomeStatementQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_rows(
            credentials,
            endpoint="income-statement-ttm" if query.period == TTM_PERIOD else "income-statement",
            symbol=query.symbol,
            period=_statement_period(query),
            limit=query.limit,
        )

    @staticmethod
    def transform_data(
        query: ConvexvalueIncomeStatementQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueIncomeStatementData]]:
        del kwargs
        suffix = _TTM_SUFFIX if query.period == TTM_PERIOD else None
        return _transform_rows(query, data, ConvexvalueIncomeStatementData, suffix=suffix)


class ConvexvalueBalanceSheetFetcher(Fetcher[ConvexvalueBalanceSheetQueryParams, list[ConvexvalueBalanceSheetData]]):
    """Fetch balance sheets through ConvexValue (the official BalanceSheet model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueBalanceSheetQueryParams:
        return ConvexvalueBalanceSheetQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueBalanceSheetQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_rows(
            credentials,
            endpoint="balance-sheet-statement-ttm" if query.period == TTM_PERIOD else "balance-sheet-statement",
            symbol=query.symbol,
            period=_statement_period(query),
            limit=query.limit,
        )

    @staticmethod
    def transform_data(
        query: ConvexvalueBalanceSheetQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueBalanceSheetData]]:
        del kwargs
        suffix = _TTM_SUFFIX if query.period == TTM_PERIOD else None
        return _transform_rows(query, data, ConvexvalueBalanceSheetData, suffix=suffix)


class ConvexvalueCashFlowFetcher(Fetcher[ConvexvalueCashFlowQueryParams, list[ConvexvalueCashFlowData]]):
    """Fetch cash flow statements through ConvexValue (the official CashFlowStatement model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueCashFlowQueryParams:
        return ConvexvalueCashFlowQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueCashFlowQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_rows(
            credentials,
            endpoint="cash-flow-statement-ttm" if query.period == TTM_PERIOD else "cash-flow-statement",
            symbol=query.symbol,
            period=_statement_period(query),
            limit=query.limit,
        )

    @staticmethod
    def transform_data(
        query: ConvexvalueCashFlowQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueCashFlowData]]:
        del kwargs
        suffix = _TTM_SUFFIX if query.period == TTM_PERIOD else None
        return _transform_rows(query, data, ConvexvalueCashFlowData, suffix=suffix)


class ConvexvalueIncomeGrowthFetcher(Fetcher[ConvexvalueIncomeGrowthQueryParams, list[ConvexvalueIncomeGrowthData]]):
    """Fetch income statement growth through ConvexValue (the official IncomeStatementGrowth model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueIncomeGrowthQueryParams:
        return ConvexvalueIncomeGrowthQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueIncomeGrowthQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_rows(
            credentials,
            endpoint="income-statement-growth",
            symbol=query.symbol,
            period=query.period,
            limit=None,  # the growth endpoint is read whole; limit truncates locally only
        )

    @staticmethod
    def transform_data(
        query: ConvexvalueIncomeGrowthQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueIncomeGrowthData]]:
        del kwargs
        return _transform_rows(query, data, ConvexvalueIncomeGrowthData)


class ConvexvalueBalanceGrowthFetcher(Fetcher[ConvexvalueBalanceGrowthQueryParams, list[ConvexvalueBalanceGrowthData]]):
    """Fetch balance sheet growth through ConvexValue (the official BalanceSheetGrowth model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueBalanceGrowthQueryParams:
        return ConvexvalueBalanceGrowthQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueBalanceGrowthQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_rows(
            credentials,
            endpoint="balance-sheet-statement-growth",
            symbol=query.symbol,
            period=query.period,
            limit=None,  # the growth endpoint is read whole; limit truncates locally only
        )

    @staticmethod
    def transform_data(
        query: ConvexvalueBalanceGrowthQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueBalanceGrowthData]]:
        del kwargs
        return _transform_rows(query, data, ConvexvalueBalanceGrowthData)


class ConvexvalueCashGrowthFetcher(Fetcher[ConvexvalueCashGrowthQueryParams, list[ConvexvalueCashGrowthData]]):
    """Fetch cash flow statement growth through ConvexValue (the official CashFlowStatementGrowth model)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueCashGrowthQueryParams:
        return ConvexvalueCashGrowthQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueCashGrowthQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_rows(
            credentials,
            endpoint="cash-flow-statement-growth",
            symbol=query.symbol,
            period=query.period,
            limit=None,  # the growth endpoint is read whole; limit truncates locally only
            key_fixes=GROWTH_KEY_FIXES,
        )

    @staticmethod
    def transform_data(
        query: ConvexvalueCashGrowthQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueCashGrowthData]]:
        del kwargs
        return _transform_rows(query, data, ConvexvalueCashGrowthData)


__all__ = [
    "BALANCE_ALIASES",
    "BALANCE_GROWTH_ALIASES",
    "CASH_ALIASES",
    "CASH_GROWTH_ALIASES",
    "DEFAULT_LIMIT",
    "GROWTH_KEY_FIXES",
    "HEAD_ALIASES",
    "INCOME_ALIASES",
    "INCOME_GROWTH_ALIASES",
    "TTM_PERIOD",
    "ConvexvalueBalanceGrowthData",
    "ConvexvalueBalanceGrowthFetcher",
    "ConvexvalueBalanceGrowthQueryParams",
    "ConvexvalueBalanceSheetData",
    "ConvexvalueBalanceSheetFetcher",
    "ConvexvalueBalanceSheetQueryParams",
    "ConvexvalueCashFlowData",
    "ConvexvalueCashFlowFetcher",
    "ConvexvalueCashFlowQueryParams",
    "ConvexvalueCashGrowthData",
    "ConvexvalueCashGrowthFetcher",
    "ConvexvalueCashGrowthQueryParams",
    "ConvexvalueIncomeGrowthData",
    "ConvexvalueIncomeGrowthFetcher",
    "ConvexvalueIncomeGrowthQueryParams",
    "ConvexvalueIncomeStatementData",
    "ConvexvalueIncomeStatementFetcher",
    "ConvexvalueIncomeStatementQueryParams",
]
