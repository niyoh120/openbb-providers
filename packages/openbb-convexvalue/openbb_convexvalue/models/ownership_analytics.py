"""Deep institutional ownership and fund disclosure analytics (FMP stable through CV).

Six CV-only fetchers over the ``fmp/stable`` proxy, mounted on the
``convexvalue.ownership`` router:

| fetcher | command | FMP stable endpoint |
|---|---|---|
| ``...BeneficialOwnershipFetcher`` | ``...ownership.beneficial_ownership`` | ``acquisition-of-beneficial-ownership`` |
| ``...HolderPerformanceFetcher`` | ``...ownership.holder_performance`` | ``.../holder-performance-summary`` |
| ``...HolderIndustryBreakdownFetcher`` | ``...ownership.holder_industry_breakdown`` | ``.../industry-breakdown`` |
| ``...IndustrySummaryFetcher`` | ``...ownership.industry_summary`` | ``institutional-ownership/industry-summary`` |
| ``...FundHoldersFetcher`` | ``...ownership.fund_holders`` | ``funds/disclosure-holders-latest`` |
| ``...FundHoldersSearchFetcher`` | ``...ownership.fund_holders_search`` | ``funds/disclosure-holders-search`` |

(the ``...`` prefix of a fetcher stands for ``Convexvalue``, of a command
for ``convexvalue`` and of an endpoint for ``institutional-ownership``.)

Period selection follows the upstream's own contract (shared with
``ownership_filings``): the industry analytics accept a **complete**
``year`` + ``quarter`` (a half-specified period is a parameter error) and
both-missing resolves to the most recent ended UTC quarter through
:func:`latest_ended_quarter`.

Shared boundaries (the package-wide contract): FMP answering an empty list
is a legitimate empty success (``result=[]``); an error payload or a
malformed (non-list) body raises :class:`ConvexValueError`; rows that
arrive but none of which survives normalization is a failed read, never an
empty success. Missing values read as ``None`` while a real ``0`` /
``False`` survives. Symbols travel through :func:`to_fmp_symbol`
(``BRK.B`` -> ``BRK-B``) and CIK / CUSIP strings keep their leading zeros.
Upstream percentages are points; the models document normalized fractions,
so ``7.48`` becomes ``0.0748`` — ``0`` stays ``0.0``.
"""

from __future__ import annotations

from datetime import date as dateType
from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, field_validator, model_validator

from ..errors import ConvexValueError
from ..fmp import (
    SOURCE_NAME,
    as_date,
    as_float,
    as_int,
    clean_text,
    fetch_fmp_rows,
    finalize_rows,
    to_fmp_symbol,
)
from ..transport import command_scope
from .ownership_filings import latest_ended_quarter

#: FMP missing-value prints (package rule: blank and placeholder text read as null).
_MISSING_MARKERS = frozenset({"", "NA", "N/A"})


def _is_missing(value: Any) -> bool:
    """True when a raw upstream value is an absence (``None`` or a blank /
    placeholder text). A real ``0`` / ``False`` is a value."""
    if value is None:
        return True
    return isinstance(value, str) and value.strip().upper() in _MISSING_MARKERS


def _text(value: Any) -> str | None:
    """Stripped text; FMP's missing prints (``""`` / ``"NA"`` / ``"N/A"``) read as ``None``."""
    if _is_missing(value):
        return None
    return clean_text(value)


def _fraction(value: Any) -> float | None:
    """Upstream percentage points -> the model's normalized fraction
    (``7.48`` -> ``0.0748``); a missing print is ``None`` and ``0`` stays
    ``0.0``. A value that will not parse (a container) raises: the row is
    malformed rather than silently nulled."""
    if _is_missing(value):
        return None
    if isinstance(value, bool):
        raise ValueError(f"percentage is a bool: {value!r}")
    number = as_float(value)
    if number is None:
        raise ValueError(f"percentage does not parse: {value!r}")
    return number / 100.0


def _require_float(value: Any) -> float | None:
    """The raw value of a numeric field: a number (or numeric text) or an
    absence; a container or unparseable text is a malformed row (raises)."""
    if _is_missing(value):
        return None
    if isinstance(value, bool):
        raise ValueError(f"number is a bool: {value!r}")
    number = as_float(value)
    if number is None:
        raise ValueError(f"number does not parse: {value!r}")
    return number


def _normalize_rows(
    endpoint: str,
    rows: list[dict[str, Any]],
    transform: Any,
) -> list[dict[str, Any]]:
    """Normalize every row of a page through *transform*; a row whose values
    will not normalize (a container under a numeric key, an unparseable
    percentage) is malformed and is dropped — while rows that arrived but
    none of which survived is a failed read, never an empty success."""
    kept: list[dict[str, Any]] = []
    for row in rows:
        try:
            kept.append(transform(row))
        except (ValueError, TypeError):
            continue
    if rows and not kept:
        raise ConvexValueError(f"FMP endpoint {endpoint} returned no usable row")
    return kept


# --------------------------------------------------------------------------- #
# 1. beneficial ownership (FMP acquisition-of-beneficial-ownership)
# --------------------------------------------------------------------------- #


class ConvexvalueBeneficialOwnershipQueryParams(QueryParams):
    """Beneficial-ownership query for one issuer (FMP
    ``acquisition-of-beneficial-ownership``)."""

    symbol: str = Field(description="Ticker of the issuer.")
    limit: int | None = Field(default=None, ge=1, description="Max filings to return after the filing-date sort.")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _require_symbol(cls, value: Any) -> Any:
        text = str(value).strip().upper() if value is not None else ""
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text


class ConvexvalueBeneficialOwnershipData(Data):
    """One reporting person's beneficial stake in one issuer (a Form 13G/13D
    acquisition-of-beneficial-ownership row)."""

    __alias_dict__ = {
        "filing_date": "filingDate",
        "accepted_date": "acceptedDate",
        "name_of_reporting_person": "nameOfReportingPerson",
        "citizenship_or_place_of_organization": "citizenshipOrPlaceOfOrganization",
        "sole_voting_power": "soleVotingPower",
        "shared_voting_power": "sharedVotingPower",
        "sole_dispositive_power": "soleDispositivePower",
        "shared_dispositive_power": "sharedDispositivePower",
        "amount_beneficially_owned": "amountBeneficiallyOwned",
        "percent_of_class": "percentOfClass",
        "type_of_reporting_person": "typeOfReportingPerson",
    }

    cik: str | None = Field(default=None, coerce_numbers_to_str=True, description="Issuer CIK (leading zeros kept).")
    symbol: str | None = Field(default=None)
    filing_date: dateType | None = Field(default=None, description="The day of the filing.")
    accepted_date: dateType | None = Field(default=None, description="Acceptance day of the filing.")
    cusip: str | None = Field(
        default=None, coerce_numbers_to_str=True, description="Security CUSIP (leading zeros kept)."
    )
    name_of_reporting_person: str | None = Field(default=None, description="The reporting person or entity.")
    citizenship_or_place_of_organization: str | None = Field(default=None)
    sole_voting_power: int | float | None = Field(default=None, description="Shares with sole voting power.")
    shared_voting_power: int | float | None = Field(default=None, description="Shares with shared voting power.")
    sole_dispositive_power: int | float | None = Field(default=None, description="Shares with sole dispositive power.")
    shared_dispositive_power: int | float | None = Field(
        default=None, description="Shares with shared dispositive power."
    )
    amount_beneficially_owned: int | float | None = Field(default=None, description="Shares beneficially owned.")
    percent_of_class: float | None = Field(
        default=None, description="Stake as a normalized fraction of the class (0.0748 = 7.48%)."
    )
    type_of_reporting_person: str | None = Field(
        default=None, description="SEC reporting-person type code (e.g. IA, HC)."
    )
    url: str | None = Field(default=None, description="Filing index page.")
    source: str = Field(default="convexvalue", description="Data source.")

    @field_validator("percent_of_class", mode="before", check_fields=False)
    @classmethod
    def _normalize_percent(cls, value: Any) -> Any:
        return _fraction(value)


def _beneficial_row(row: dict[str, Any]) -> dict[str, Any]:
    """One beneficial-ownership row: the share counts (printed as numeric
    strings) become numbers, the dates become days and the identifier
    strings (``cik``, ``cusip``) keep their leading zeros. ``percentOfClass``
    is type-checked but stays raw: the model's validator normalizes points
    -> fraction."""
    out = {**row}
    for key in (
        "soleVotingPower",
        "sharedVotingPower",
        "soleDispositivePower",
        "sharedDispositivePower",
        "amountBeneficiallyOwned",
    ):
        out[key] = None if (number := _require_float(out.get(key))) is None else as_int(number)
    # type-checked here (a container is a malformed row) but normalized by the model's validator
    out["percentOfClass"] = _require_float(out.get("percentOfClass"))
    out["filingDate"] = as_date(out.get("filingDate"))
    out["acceptedDate"] = as_date(out.get("acceptedDate"))
    for key in (
        "cik",
        "symbol",
        "cusip",
        "nameOfReportingPerson",
        "citizenshipOrPlaceOfOrganization",
        "typeOfReportingPerson",
        "url",
    ):
        out[key] = _text(out.get(key))
    return out


class ConvexvalueBeneficialOwnershipFetcher(
    Fetcher[ConvexvalueBeneficialOwnershipQueryParams, list[ConvexvalueBeneficialOwnershipData]]
):
    """Fetch one issuer's beneficial-ownership filings through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueBeneficialOwnershipQueryParams:
        return ConvexvalueBeneficialOwnershipQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueBeneficialOwnershipQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        symbol = to_fmp_symbol(query.symbol)
        with command_scope(credentials):
            rows = await fetch_fmp_rows("acquisition-of-beneficial-ownership", symbol=symbol, limit=query.limit)
        return _normalize_rows("acquisition-of-beneficial-ownership", rows, _beneficial_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueBeneficialOwnershipQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueBeneficialOwnershipData]]:
        del kwargs
        records = [ConvexvalueBeneficialOwnershipData.model_validate(row) for row in data]
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.filing_date, source=SOURCE_NAME)


# --------------------------------------------------------------------------- #
# 2. holder performance (FMP institutional-ownership/holder-performance-summary)
# --------------------------------------------------------------------------- #


class ConvexvalueHolderPerformanceQueryParams(QueryParams):
    """One institution's holding-performance summary query (FMP
    ``institutional-ownership/holder-performance-summary``)."""

    cik: str = Field(description="Institution CIK (leading zeros kept).")
    page: int | None = Field(default=None, ge=0, description="Raw upstream page number (0-based).")
    limit: int | None = Field(default=None, ge=1, description="Max summaries to return after the date sort.")

    @field_validator("cik", mode="before", check_fields=False)
    @classmethod
    def _require_cik_text(cls, value: Any) -> Any:
        """The CIK is required non-blank text: an integer is read as its
        decimal spelling and a bool is rejected (``True`` is no identifier)."""
        if isinstance(value, bool):
            raise ValueError("cik must be a CIK string, not a bool")
        text = str(value).strip() if value is not None else ""
        if not text:
            raise ValueError("cik must be a non-blank CIK (leading zeros kept)")
        return text


class ConvexvalueHolderPerformanceData(Data):
    """One institution's portfolio performance summary for one reporting
    period. Every ``*Percentage`` and ``turnover*`` figure is a normalized
    fraction; the raw ``performance*`` figures pass through as published."""

    __alias_dict__ = {
        "investor_name": "investorName",
        "portfolio_size": "portfolioSize",
        "securities_added": "securitiesAdded",
        "securities_removed": "securitiesRemoved",
        "market_value": "marketValue",
        "previous_market_value": "previousMarketValue",
        "change_in_market_value": "changeInMarketValue",
        "change_in_market_value_percent": "changeInMarketValuePercentage",
        "average_holding_period": "averageHoldingPeriod",
        "average_holding_period_top10": "averageHoldingPeriodTop10",
        "average_holding_period_top20": "averageHoldingPeriodTop20",
        "turnover": "turnover",
        "turnover_alternate_sell": "turnoverAlternateSell",
        "turnover_alternate_buy": "turnoverAlternateBuy",
        "performance": "performance",
        "performance_percent": "performancePercentage",
        "last_performance": "lastPerformance",
        "change_in_performance": "changeInPerformance",
        "performance_1_year": "performance1year",
        "performance_percent_1_year": "performancePercentage1year",
        "performance_3_year": "performance3year",
        "performance_percent_3_year": "performancePercentage3year",
        "performance_5_year": "performance5year",
        "performance_percent_5_year": "performancePercentage5year",
        "performance_since_inception": "performanceSinceInception",
        "performance_percent_since_inception": "performanceSinceInceptionPercentage",
    }

    date: dateType | None = Field(default=None, description="End of the reporting period.")
    cik: str | None = Field(default=None, coerce_numbers_to_str=True, description="Institution CIK.")
    investor_name: str | None = Field(default=None, description="Investing entity.")
    portfolio_size: float | None = Field(default=None, description="Number of securities held.")
    securities_added: float | None = Field(default=None)
    securities_removed: float | None = Field(default=None)
    market_value: float | None = Field(default=None)
    previous_market_value: float | None = Field(default=None)
    change_in_market_value: float | None = Field(default=None)
    change_in_market_value_percent: float | None = Field(default=None, description="Normalized fraction.")
    average_holding_period: float | None = Field(default=None)
    average_holding_period_top10: float | None = Field(default=None)
    average_holding_period_top20: float | None = Field(default=None)
    turnover: float | None = Field(default=None, description="Portfolio turnover as a normalized fraction.")
    turnover_alternate_sell: float | None = Field(default=None, description="Normalized fraction.")
    turnover_alternate_buy: float | None = Field(default=None, description="Normalized fraction.")
    performance: float | None = Field(default=None)
    performance_percent: float | None = Field(default=None, description="Normalized fraction.")
    last_performance: float | None = Field(default=None)
    change_in_performance: float | None = Field(default=None)
    performance_1_year: float | None = Field(default=None)
    performance_percent_1_year: float | None = Field(default=None, description="Normalized fraction.")
    performance_3_year: float | None = Field(default=None)
    performance_percent_3_year: float | None = Field(default=None, description="Normalized fraction.")
    performance_5_year: float | None = Field(default=None)
    performance_percent_5_year: float | None = Field(default=None, description="Normalized fraction.")
    performance_since_inception: float | None = Field(default=None)
    performance_percent_since_inception: float | None = Field(default=None, description="Normalized fraction.")
    source: str = Field(default="convexvalue", description="Data source.")

    @field_validator(
        "change_in_market_value_percent",
        "turnover",
        "turnover_alternate_sell",
        "turnover_alternate_buy",
        "performance_percent",
        "performance_percent_1_year",
        "performance_percent_3_year",
        "performance_percent_5_year",
        "performance_percent_since_inception",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def _normalize_percent(cls, value: Any) -> Any:
        return _fraction(value)


#: Holder-performance keys that carry plain numbers (never percentages).
_PERFORMANCE_NUMBERS = (
    "portfolioSize",
    "securitiesAdded",
    "securitiesRemoved",
    "marketValue",
    "previousMarketValue",
    "changeInMarketValue",
    "averageHoldingPeriod",
    "averageHoldingPeriodTop10",
    "averageHoldingPeriodTop20",
    "performance",
    "lastPerformance",
    "changeInPerformance",
    "performance1year",
    "performance3year",
    "performance5year",
    "performanceSinceInception",
)

#: Holder-performance keys carrying percentage points (normalized by the model's validators).
_PERFORMANCE_PERCENTS = (
    "changeInMarketValuePercentage",
    "turnover",
    "turnoverAlternateSell",
    "turnoverAlternateBuy",
    "performancePercentage",
    "performancePercentage1year",
    "performancePercentage3year",
    "performancePercentage5year",
    "performanceSinceInceptionPercentage",
)


def _holder_performance_row(row: dict[str, Any]) -> dict[str, Any]:
    """One performance-summary row: the date becomes a day and every numeric
    field (the plain numbers and the percentage points the model's validators
    later divide by 100) is type-checked, so a container under any numeric
    key is a malformed row here, not a validation failure at the end."""
    out = {**row}
    out["date"] = as_date(out.get("date"))
    for key in (*_PERFORMANCE_NUMBERS, *_PERFORMANCE_PERCENTS):
        out[key] = _require_float(out.get(key))
    for key in ("cik", "investorName"):
        out[key] = _text(out.get(key))
    return out


class ConvexvalueHolderPerformanceFetcher(
    Fetcher[ConvexvalueHolderPerformanceQueryParams, list[ConvexvalueHolderPerformanceData]]
):
    """Fetch one institution's holding-performance summaries through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueHolderPerformanceQueryParams:
        return ConvexvalueHolderPerformanceQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueHolderPerformanceQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows(
                "institutional-ownership/holder-performance-summary",
                cik=query.cik,
                page=query.page,
            )
        return _normalize_rows("institutional-ownership/holder-performance-summary", rows, _holder_performance_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueHolderPerformanceQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueHolderPerformanceData]]:
        del kwargs
        records = [ConvexvalueHolderPerformanceData.model_validate(row) for row in data]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda record: record.date,
            source=SOURCE_NAME,
            page=query.page,
        )


# --------------------------------------------------------------------------- #
# 3. holder industry breakdown (FMP institutional-ownership/holder-industry-breakdown)
# --------------------------------------------------------------------------- #


class ConvexvalueHolderIndustryBreakdownQueryParams(QueryParams):
    """One institution's industry breakdown for one 13F period (FMP
    ``institutional-ownership/holder-industry-breakdown``)."""

    cik: str = Field(description="Institution CIK (leading zeros kept).")
    year: int | None = Field(
        default=None,
        ge=1993,
        description="Calendar year of the 13F period. Give quarter too; both omitted = the latest ended UTC quarter. "
        "A lone year or quarter is a parameter error (the upstream requires a complete period).",
    )
    quarter: int | None = Field(
        default=None, ge=1, le=4, description="Calendar quarter of the 13F period, 1-4. Give year too."
    )
    limit: int | None = Field(default=None, ge=1, description="Max industries to return after the weight sort.")

    @field_validator("cik", mode="before", check_fields=False)
    @classmethod
    def _require_cik_text(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("cik must be a CIK string, not a bool")
        text = str(value).strip() if value is not None else ""
        if not text:
            raise ValueError("cik must be a non-blank CIK (leading zeros kept)")
        return text

    @model_validator(mode="after")
    def _complete_period(self) -> ConvexvalueHolderIndustryBreakdownQueryParams:
        if (self.year is None) != (self.quarter is None):
            raise ValueError("year and quarter must be given together")
        return self


class ConvexvalueHolderIndustryBreakdownData(Data):
    """One industry slice of one institution's portfolio for one 13F period;
    the weight fields are normalized fractions."""

    __alias_dict__ = {
        "investor_name": "investorName",
        "industry_title": "industryTitle",
        "weight_previous": "lastWeight",
        "change_in_weight": "changeInWeight",
        "change_in_weight_percent": "changeInWeightPercentage",
        "performance_percent": "performancePercentage",
        "performance_previous": "lastPerformance",
        "change_in_performance": "changeInPerformance",
    }

    date: dateType | None = Field(default=None, description="End of the 13F reporting period.")
    cik: str | None = Field(default=None, coerce_numbers_to_str=True, description="Institution CIK.")
    investor_name: str | None = Field(default=None, description="Investing entity.")
    industry_title: str | None = Field(default=None, description="Industry title of the slice.")
    weight: float | None = Field(
        default=None, description="Weight of the industry in the portfolio (normalized fraction)."
    )
    weight_previous: float | None = Field(default=None, description="Previous period's weight (normalized fraction).")
    change_in_weight: float | None = Field(default=None, description="Weight change (normalized fraction).")
    change_in_weight_percent: float | None = Field(default=None, description="Relative change (normalized fraction).")
    performance: float | None = Field(default=None)
    performance_percent: float | None = Field(default=None, description="Normalized fraction.")
    performance_previous: float | None = Field(default=None)
    change_in_performance: float | None = Field(default=None)
    source: str = Field(default="convexvalue", description="Data source.")

    @field_validator(
        "weight",
        "weight_previous",
        "change_in_weight",
        "change_in_weight_percent",
        "performance_percent",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def _normalize_percent(cls, value: Any) -> Any:
        return _fraction(value)


def _industry_breakdown_row(row: dict[str, Any]) -> dict[str, Any]:
    """One industry-breakdown row: the date becomes a day and every numeric
    field (the plain numbers and the weight/percentage points the model's
    validators later divide by 100) is type-checked."""
    out = {**row}
    out["date"] = as_date(out.get("date"))
    for key in (
        "performance",
        "lastPerformance",
        "changeInPerformance",
        "weight",
        "lastWeight",
        "changeInWeight",
        "changeInWeightPercentage",
        "performancePercentage",
    ):
        out[key] = _require_float(out.get(key))
    for key in ("cik", "investorName", "industryTitle"):
        out[key] = _text(out.get(key))
    return out


class ConvexvalueHolderIndustryBreakdownFetcher(
    Fetcher[ConvexvalueHolderIndustryBreakdownQueryParams, list[ConvexvalueHolderIndustryBreakdownData]]
):
    """Fetch one institution's industry breakdown through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueHolderIndustryBreakdownQueryParams:
        return ConvexvalueHolderIndustryBreakdownQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueHolderIndustryBreakdownQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        year, quarter = (query.year, query.quarter) if query.year is not None else latest_ended_quarter()
        with command_scope(credentials):
            rows = await fetch_fmp_rows(
                "institutional-ownership/holder-industry-breakdown",
                cik=query.cik,
                year=year,
                quarter=quarter,
            )
        return _normalize_rows("institutional-ownership/holder-industry-breakdown", rows, _industry_breakdown_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueHolderIndustryBreakdownQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueHolderIndustryBreakdownData]]:
        del kwargs
        records = [ConvexvalueHolderIndustryBreakdownData.model_validate(row) for row in data]
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.weight, source=SOURCE_NAME)


# --------------------------------------------------------------------------- #
# 4. industry summary (FMP institutional-ownership/industry-summary)
# --------------------------------------------------------------------------- #


class ConvexvalueIndustrySummaryQueryParams(QueryParams):
    """The market-wide industry summary for one 13F period (FMP
    ``institutional-ownership/industry-summary``)."""

    year: int | None = Field(
        default=None,
        ge=1993,
        description="Calendar year of the 13F period. Give quarter too; both omitted = the latest ended UTC quarter. "
        "A lone year or quarter is a parameter error (the upstream requires a complete period).",
    )
    quarter: int | None = Field(
        default=None, ge=1, le=4, description="Calendar quarter of the 13F period, 1-4. Give year too."
    )
    limit: int | None = Field(default=None, ge=1, description="Max industries to return after the value sort.")

    @model_validator(mode="after")
    def _complete_period(self) -> ConvexvalueIndustrySummaryQueryParams:
        if (self.year is None) != (self.quarter is None):
            raise ValueError("year and quarter must be given together")
        return self


class ConvexvalueIndustrySummaryData(Data):
    """One industry's aggregate invested value across the market for one 13F
    period."""

    __alias_dict__ = {
        "industry_title": "industryTitle",
        "industry_value": "industryValue",
    }

    industry_title: str | None = Field(default=None, description="Industry title.")
    industry_value: float | None = Field(default=None, description="Aggregate invested value (USD).")
    date: dateType | None = Field(default=None, description="End of the 13F reporting period.")
    source: str = Field(default="convexvalue", description="Data source.")


def _industry_summary_row(row: dict[str, Any]) -> dict[str, Any]:
    """One industry-summary row: the title is cleaned, the value becomes a
    float and the period becomes a day."""
    out = {**row}
    out["industryTitle"] = _text(out.get("industryTitle"))
    out["industryValue"] = _require_float(out.get("industryValue"))
    out["date"] = as_date(out.get("date"))
    return out


class ConvexvalueIndustrySummaryFetcher(
    Fetcher[ConvexvalueIndustrySummaryQueryParams, list[ConvexvalueIndustrySummaryData]]
):
    """Fetch the market-wide industry summary through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueIndustrySummaryQueryParams:
        return ConvexvalueIndustrySummaryQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueIndustrySummaryQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        year, quarter = (query.year, query.quarter) if query.year is not None else latest_ended_quarter()
        with command_scope(credentials):
            rows = await fetch_fmp_rows("institutional-ownership/industry-summary", year=year, quarter=quarter)
        return _normalize_rows("institutional-ownership/industry-summary", rows, _industry_summary_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueIndustrySummaryQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueIndustrySummaryData]]:
        del kwargs
        records = [ConvexvalueIndustrySummaryData.model_validate(row) for row in data]
        return finalize_rows(
            records, limit=query.limit, sort_key=lambda record: record.industry_value, source=SOURCE_NAME
        )


# --------------------------------------------------------------------------- #
# 5. fund holders (FMP funds/disclosure-holders-latest)
# --------------------------------------------------------------------------- #


class ConvexvalueFundHoldersQueryParams(QueryParams):
    """Latest disclosed holders of one fund (FMP ``funds/disclosure-holders-latest``)."""

    symbol: str = Field(description="Ticker of the fund.")
    limit: int | None = Field(default=None, ge=1, description="Max holders to return after the shares sort.")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _require_symbol(cls, value: Any) -> Any:
        text = str(value).strip().upper() if value is not None else ""
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text


class ConvexvalueFundHoldersData(Data):
    """One disclosed holding of one fund."""

    __alias_dict__ = {
        "security_cusip": "securityCusip",
        "date_reported": "dateReported",
        "weight_percent": "weightPercent",
    }

    cik: str | None = Field(default=None, coerce_numbers_to_str=True, description="Holder CIK (leading zeros kept).")
    holder: str | None = Field(default=None, description="Holding institution's name.")
    security_cusip: str | None = Field(
        default=None, coerce_numbers_to_str=True, description="Held security's CUSIP (leading zeros kept)."
    )
    shares: float | None = Field(default=None, description="Shares held.")
    date_reported: dateType | None = Field(default=None, description="The day the holding was reported.")
    change: float | None = Field(default=None, description="Share change over the period.")
    weight_percent: float | None = Field(
        default=None, description="Weight of the holding in the fund (normalized fraction, 0.034 = 3.4%)."
    )
    source: str = Field(default="convexvalue", description="Data source.")

    @field_validator("weight_percent", mode="before", check_fields=False)
    @classmethod
    def _normalize_percent(cls, value: Any) -> Any:
        return _fraction(value)


def _fund_holders_row(row: dict[str, Any]) -> dict[str, Any]:
    """One fund-holders row: identifiers keep their leading zeros, the date
    becomes a day and every numeric field (``weightPercent`` included — it is
    type-checked here and normalized by the model's validator) is checked."""
    out = {**row}
    out["dateReported"] = as_date(out.get("dateReported"))
    for key in ("shares", "change", "weightPercent"):
        out[key] = _require_float(out.get(key))
    for key in ("cik", "holder", "securityCusip"):
        out[key] = _text(out.get(key))
    return out


class ConvexvalueFundHoldersFetcher(Fetcher[ConvexvalueFundHoldersQueryParams, list[ConvexvalueFundHoldersData]]):
    """Fetch one fund's latest disclosed holders through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueFundHoldersQueryParams:
        return ConvexvalueFundHoldersQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueFundHoldersQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        symbol = to_fmp_symbol(query.symbol)
        with command_scope(credentials):
            rows = await fetch_fmp_rows("funds/disclosure-holders-latest", symbol=symbol)
        return _normalize_rows("funds/disclosure-holders-latest", rows, _fund_holders_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueFundHoldersQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueFundHoldersData]]:
        del kwargs
        records = [ConvexvalueFundHoldersData.model_validate(row) for row in data]
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.shares, source=SOURCE_NAME)


# --------------------------------------------------------------------------- #
# 6. fund holders search (FMP funds/disclosure-holders-search)
# --------------------------------------------------------------------------- #


class ConvexvalueFundHoldersSearchQueryParams(QueryParams):
    """Fund-entity search by name (FMP ``funds/disclosure-holders-search``)."""

    name: str = Field(description="Fund family or company name to search.")
    limit: int | None = Field(default=None, ge=1, description="Max entities to return.")

    @field_validator("name", mode="before", check_fields=False)
    @classmethod
    def _require_name(cls, value: Any) -> Any:
        text = str(value).strip() if value is not None else ""
        if not text:
            raise ValueError("name must contain a fund family or company name")
        return text


class ConvexvalueFundHoldersSearchData(Data):
    """One fund entity (class / series identifiers and address) matching the
    searched name."""

    __alias_dict__ = {
        "entity_name": "entityName",
        "entity_org_type": "entityOrgType",
        "series_name": "seriesName",
        "class_name": "className",
        "reporting_file_number": "reportingFileNumber",
    }

    symbol: str | None = Field(default=None, description="Fund ticker.")
    cik: str | None = Field(default=None, coerce_numbers_to_str=True, description="Entity CIK.")
    class_id: str | None = Field(default=None, description="Fund class ID.")
    series_id: str | None = Field(default=None, description="Fund series ID.")
    entity_name: str | None = Field(default=None, description="Entity name.")
    entity_org_type: str | None = Field(default=None, description="Entity organization type.")
    series_name: str | None = Field(default=None, description="Series name.")
    class_name: str | None = Field(default=None, description="Class name.")
    reporting_file_number: str | None = Field(default=None, description="SEC reporting file number (802-...).")
    address: str | None = Field(default=None)
    city: str | None = Field(default=None)
    zip_code: str | None = Field(default=None, coerce_numbers_to_str=True)
    state: str | None = Field(default=None)
    source: str = Field(default="convexvalue", description="Data source.")


def _fund_holders_search_row(row: dict[str, Any]) -> dict[str, Any]:
    """One fund-entity row: every field of this directory record is textual."""
    return {key: _text(value) for key, value in row.items()}


class ConvexvalueFundHoldersSearchFetcher(
    Fetcher[ConvexvalueFundHoldersSearchQueryParams, list[ConvexvalueFundHoldersSearchData]]
):
    """Search fund entities by name through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueFundHoldersSearchQueryParams:
        return ConvexvalueFundHoldersSearchQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueFundHoldersSearchQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("funds/disclosure-holders-search", name=query.name)
        return _normalize_rows("funds/disclosure-holders-search", rows, _fund_holders_search_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueFundHoldersSearchQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueFundHoldersSearchData]]:
        del kwargs
        records = [ConvexvalueFundHoldersSearchData.model_validate(row) for row in data]
        return finalize_rows(records, limit=query.limit, source=SOURCE_NAME)


__all__ = [
    "ConvexvalueBeneficialOwnershipData",
    "ConvexvalueBeneficialOwnershipFetcher",
    "ConvexvalueBeneficialOwnershipQueryParams",
    "ConvexvalueFundHoldersData",
    "ConvexvalueFundHoldersFetcher",
    "ConvexvalueFundHoldersQueryParams",
    "ConvexvalueFundHoldersSearchData",
    "ConvexvalueFundHoldersSearchFetcher",
    "ConvexvalueFundHoldersSearchQueryParams",
    "ConvexvalueHolderIndustryBreakdownData",
    "ConvexvalueHolderIndustryBreakdownFetcher",
    "ConvexvalueHolderIndustryBreakdownQueryParams",
    "ConvexvalueHolderPerformanceData",
    "ConvexvalueHolderPerformanceFetcher",
    "ConvexvalueHolderPerformanceQueryParams",
    "ConvexvalueIndustrySummaryData",
    "ConvexvalueIndustrySummaryFetcher",
    "ConvexvalueIndustrySummaryQueryParams",
]
