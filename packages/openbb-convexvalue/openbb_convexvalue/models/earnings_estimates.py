"""Historical EPS, earnings-call transcripts and analyst estimates.

FMP ``/stable`` endpoints read through the ConvexValue proxy as
``POST /api/data/fmp/stable/<endpoint>`` with a JSON body:

- ``earnings`` -> the official ``HistoricalEps`` model. The endpoint pages
  (``page`` + ``limit``, newest first); pages are read until the last one and
  only the *disclosed* records are kept: a report date on/before UTC today
  with at least one valid actual (an EPS of ``0`` is a value). Rows with
  estimates only, or a future report date, belong to the earnings calendar
  and are filtered before the sort/truncate, so ``limit=1`` is the latest
  disclosure. A figure that is missing, non-finite or unparseable becomes
  ``None``; the row keeps its other valid figures.
- ``earning-call-transcript`` -> the official ``EarningsCallTranscript``
  model. With ``year`` and ``quarter`` both given the transcript is read
  directly; otherwise the ``earning-call-transcript-dates`` directory is read
  once and the latest period matching the given dimension is fetched (one
  transcript per call, so omitting both answers the latest call). A directory
  with entries that name no valid period, or a body whose rows all lack a
  usable text, is an error; an empty directory (nothing filed) and a body
  that is an empty list are empty successes.
- ``analyst-estimates`` -> the official ``AnalystEstimates`` model: the FMP
  row is aliased onto the standard fields, figures cleaned (missing ->
  ``None``, a real ``0`` kept) and rows sorted by ``date`` descending.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.analyst_estimates import (
    AnalystEstimatesData,
    AnalystEstimatesQueryParams,
)
from openbb_core.provider.standard_models.earnings_call_transcript import (
    EarningsCallTranscriptData,
    EarningsCallTranscriptQueryParams,
)
from openbb_core.provider.standard_models.forward_ebitda_estimates import (
    ForwardEbitdaEstimatesData,
    ForwardEbitdaEstimatesQueryParams,
)
from openbb_core.provider.standard_models.forward_eps_estimates import (
    ForwardEpsEstimatesData,
    ForwardEpsEstimatesQueryParams,
)
from openbb_core.provider.standard_models.forward_sales_estimates import (
    ForwardSalesEstimatesData,
    ForwardSalesEstimatesQueryParams,
)
from openbb_core.provider.standard_models.historical_eps import (
    HistoricalEpsData,
    HistoricalEpsQueryParams,
)
from pydantic import Field, field_validator

from ..errors import ConvexValueError
from ..fmp import (
    SOURCE_NAME,
    as_date,
    as_float,
    as_int,
    clean_text,
    fetch_fmp_rows,
    finalize_rows,
    snake_keys,
    to_fmp_symbol,
)
from ..transport import command_scope
from .strict_text import strict_upper_symbol_validator


def _utc_today() -> date:
    """The current UTC day: the disclosure filter's "already reported" boundary."""
    return datetime.now(timezone.utc).date()


# --------------------------------------------------------------------------- #
# historical EPS
# --------------------------------------------------------------------------- #

#: Request size of the ``earnings`` pages (the endpoint's hard cap is 1000; 100 keeps each answer small).
EARNINGS_PAGE_SIZE = 100
#: Upper bound of automatic paging; a full history beyond this many pages is treated as exhausted.
EARNINGS_MAX_PAGES = 40

#: The numeric fields of an ``earnings`` row: a non-finite or unparseable figure is normalized to
#: ``None`` before the row is judged, so a valid revenue keeps the row when the EPS text is garbage.
_EARNINGS_NUMERIC_FIELDS = (
    "eps_actual",
    "eps_estimated",
    "revenue_actual",
    "revenue_estimated",
    "eps_prior",
    "revenue_prior",
    "eps_surprise",
    "revenue_surprise",
)


def _normalize_earnings_row(row: dict[str, Any], *, fallback_symbol: str) -> dict[str, Any]:
    """Snake-cased row with figures cleaned (garbage -> ``None``, a real ``0`` kept) and dates parsed."""
    out = snake_keys(row)
    for name in _EARNINGS_NUMERIC_FIELDS:
        if name in out:
            out[name] = as_float(out[name])
    out["date"] = as_date(out.get("date"))
    updated = as_date(out.pop("last_updated", None))
    if updated is not None:
        out["updated"] = updated
    out["symbol"] = clean_text(out.get("symbol")) or fallback_symbol
    return out


def _is_disclosed(row: dict[str, Any], today: date) -> bool:
    """Report date on/before *today* with at least one valid actual (an EPS of ``0`` is a value)."""
    report_day = row.get("date")
    if report_day is None or report_day > today:
        return False
    return row.get("eps_actual") is not None or row.get("revenue_actual") is not None


class ConvexvalueHistoricalEpsQueryParams(HistoricalEpsQueryParams):
    """Historical EPS query."""

    to_upper = strict_upper_symbol_validator()

    limit: int | None = Field(
        default=None,
        ge=1,
        description="The number of observations to return, most recent first. Default is all.",
    )


class ConvexvalueHistoricalEpsData(HistoricalEpsData):
    """A disclosed earnings record: actuals as reported, estimates as the consensus before the report."""

    __alias_dict__ = {
        "revenue_actual": "revenueActual",
        "revenue_estimated": "revenueEstimated",
        "updated": "lastUpdated",
    }

    revenue_actual: int | float | None = Field(default=None, description="The actual reported revenue.")
    revenue_estimated: int | float | None = Field(
        default=None, description="The consensus revenue estimate for the reporting period."
    )
    updated: date | None = Field(default=None, description="The date the provider last refreshed the row.")


class ConvexvalueHistoricalEpsFetcher(Fetcher[ConvexvalueHistoricalEpsQueryParams, list[ConvexvalueHistoricalEpsData]]):
    """Fetch the disclosed earnings history of one symbol through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueHistoricalEpsQueryParams:
        return ConvexvalueHistoricalEpsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueHistoricalEpsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            today = _utc_today()
            symbol = to_fmp_symbol(query.symbol)
            disclosed: list[dict[str, Any]] = []
            # The endpoint pages newest first and the disclosure filter keeps a prefix of that order:
            # a short page marks the end of the history.
            for page in range(EARNINGS_MAX_PAGES + 1):
                rows = await fetch_fmp_rows("earnings", symbol=symbol, page=page, limit=EARNINGS_PAGE_SIZE)
                disclosed.extend(
                    row
                    for row in (_normalize_earnings_row(raw, fallback_symbol=query.symbol) for raw in rows)
                    if _is_disclosed(row, today)
                )
                if len(rows) < EARNINGS_PAGE_SIZE:
                    break
            return disclosed

    @staticmethod
    def transform_data(
        query: ConvexvalueHistoricalEpsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueHistoricalEpsData]]:
        del kwargs
        records = [ConvexvalueHistoricalEpsData.model_validate(row) for row in data]
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.date, source=SOURCE_NAME)


# --------------------------------------------------------------------------- #
# earnings call transcript
# --------------------------------------------------------------------------- #


class ConvexvalueEarningsTranscriptQueryParams(EarningsCallTranscriptQueryParams):
    """Earnings call transcript query (``year``/``quarter`` optional: the latest call is the default)."""

    to_upper = strict_upper_symbol_validator()


class ConvexvalueEarningsTranscriptData(EarningsCallTranscriptData):
    """One earnings call transcript."""

    __alias_dict__ = {"quarter": "period"}


def _strict_period(row: dict[str, Any]) -> tuple[int, int] | None:
    """The ``(fiscalYear, quarter)`` a directory entry names, or ``None`` when it names none.

    Strict integers only (a bool, a float, a numeric string or a blank is not a period), the year
    positive and the quarter 1-4: an invalid entry can never be dispatched upstream.
    """
    year_value, quarter_value = row.get("fiscalYear"), row.get("quarter")
    if isinstance(year_value, bool) or isinstance(quarter_value, bool):
        return None
    if not isinstance(year_value, int) or not isinstance(quarter_value, int):
        return None
    if year_value < 1 or quarter_value not in (1, 2, 3, 4):
        return None
    return year_value, quarter_value


def _normalize_transcript_row(row: dict[str, Any], *, symbol: str, year: int, quarter: int) -> dict[str, Any]:
    """The model-ready row: the text from ``content``/``transcript``, the period as filed.

    The body is the record: the caller drops the row when the text or the call date is missing.
    """
    out = snake_keys(row)
    content = clean_text(out.get("content")) or clean_text(out.pop("transcript", None))
    out.pop("transcript", None)
    out["content"] = content
    out["date"] = as_date(out.get("date"))
    parsed_year = as_int(out.get("year"))
    out["year"] = year if parsed_year is None else parsed_year
    period = clean_text(out.pop("period", None)) or clean_text(out.get("quarter"))
    if period in {"1", "2", "3", "4"}:
        period = f"Q{period}"
    out["quarter"] = period or f"Q{quarter}"
    out["symbol"] = clean_text(out.get("symbol")) or symbol
    return out


class ConvexvalueEarningsTranscriptFetcher(
    Fetcher[ConvexvalueEarningsTranscriptQueryParams, list[ConvexvalueEarningsTranscriptData]]
):
    """Fetch earnings-call transcripts through ConvexValue (the latest call when the period is omitted)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEarningsTranscriptQueryParams:
        return ConvexvalueEarningsTranscriptQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEarningsTranscriptQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        symbol = to_fmp_symbol(query.symbol)
        with command_scope(credentials):
            year, quarter = query.year, query.quarter
            if year is None or quarter is None:
                # The directory answers which periods exist: read once, take the latest entry along the
                # given dimension. Entries that name no valid period at all are a malformed answer,
                # never "nothing filed"; no entry along the dimension is an empty success and the body
                # endpoint is never asked.
                directory = await fetch_fmp_rows("earning-call-transcript-dates", symbol=symbol)
                entries = [period for period in map(_strict_period, directory) if period is not None]
                if directory and not entries:
                    raise ConvexValueError("FMP endpoint earning-call-transcript-dates returned no valid period entry")
                matching = [
                    period
                    for period in entries
                    if (year is None or period[0] == year) and (quarter is None or period[1] == quarter)
                ]
                if matching:
                    year, quarter = max(matching)
                else:
                    return []
            rows = await fetch_fmp_rows("earning-call-transcript", symbol=symbol, year=year, quarter=quarter)
            valid = [
                row
                for row in (
                    _normalize_transcript_row(raw, symbol=query.symbol, year=year, quarter=quarter) for raw in rows
                )
                if row["content"] is not None and row["date"] is not None
            ]
            if rows and not valid:
                raise ConvexValueError(
                    f"FMP endpoint earning-call-transcript returned no usable transcript for {symbol} {year} Q{quarter}"
                )
            return valid

    @staticmethod
    def transform_data(
        query: ConvexvalueEarningsTranscriptQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEarningsTranscriptData]]:
        del query, kwargs
        records = [ConvexvalueEarningsTranscriptData.model_validate(row) for row in data]
        return finalize_rows(records, source=SOURCE_NAME)


# --------------------------------------------------------------------------- #
# analyst estimates
# --------------------------------------------------------------------------- #


class ConvexvalueAnalystEstimatesQueryParams(AnalystEstimatesQueryParams):
    """Analyst estimates query."""

    to_upper = strict_upper_symbol_validator()

    period: Literal["annual", "quarter"] = Field(
        default="annual", description="Reporting period of the estimates: annual or quarter."
    )
    limit: int | None = Field(
        default=30,
        ge=1,
        description="The number of observations to return, most recent first.",
    )


class ConvexvalueAnalystEstimatesData(AnalystEstimatesData):
    """Analyst estimates row: the FMP stable fields aliased onto the standard model."""

    __alias_dict__ = {
        "estimated_revenue_low": "revenueLow",
        "estimated_revenue_high": "revenueHigh",
        "estimated_revenue_avg": "revenueAvg",
        "estimated_sga_expense_low": "sgaExpenseLow",
        "estimated_sga_expense_high": "sgaExpenseHigh",
        "estimated_sga_expense_avg": "sgaExpenseAvg",
        "estimated_ebitda_low": "ebitdaLow",
        "estimated_ebitda_high": "ebitdaHigh",
        "estimated_ebitda_avg": "ebitdaAvg",
        "estimated_ebit_low": "ebitLow",
        "estimated_ebit_high": "ebitHigh",
        "estimated_ebit_avg": "ebitAvg",
        "estimated_net_income_low": "netIncomeLow",
        "estimated_net_income_high": "netIncomeHigh",
        "estimated_net_income_avg": "netIncomeAvg",
        "estimated_eps_low": "epsLow",
        "estimated_eps_high": "epsHigh",
        "estimated_eps_avg": "epsAvg",
        "number_analyst_estimated_revenue": "numAnalystsRevenue",
        "number_analysts_estimated_eps": "numAnalystsEps",
    }


#: The ForceInt fields (revenue/expense figures and analyst counts) and the float fields (EPS).
_ESTIMATES_INT_FIELDS = (
    "estimated_revenue_low",
    "estimated_revenue_high",
    "estimated_revenue_avg",
    "estimated_sga_expense_low",
    "estimated_sga_expense_high",
    "estimated_sga_expense_avg",
    "estimated_ebitda_low",
    "estimated_ebitda_high",
    "estimated_ebitda_avg",
    "estimated_ebit_low",
    "estimated_ebit_high",
    "estimated_ebit_avg",
    "estimated_net_income_low",
    "estimated_net_income_high",
    "estimated_net_income_avg",
    "number_analyst_estimated_revenue",
    "number_analysts_estimated_eps",
)
_ESTIMATES_FLOAT_FIELDS = ("estimated_eps_low", "estimated_eps_high", "estimated_eps_avg")

#: FMP stable row keys (after ``snake_keys``) -> the standard field name, each target's sources in
#: priority order: the endpoint prints the bare figure names, some rows carry the
#: ``estimated``-prefixed variant, and the standard model prefixes the estimate fields and renames
#: the analyst counts.
_ESTIMATES_SOURCES: dict[str, tuple[str, ...]] = {
    "estimated_revenue_low": ("revenue_low", "estimated_revenue_low"),
    "estimated_revenue_high": ("revenue_high", "estimated_revenue_high"),
    "estimated_revenue_avg": ("revenue_avg", "estimated_revenue_avg"),
    "estimated_sga_expense_low": ("sga_expense_low", "estimated_sga_expense_low"),
    "estimated_sga_expense_high": ("sga_expense_high", "estimated_sga_expense_high"),
    "estimated_sga_expense_avg": ("sga_expense_avg", "estimated_sga_expense_avg"),
    "estimated_ebitda_low": ("ebitda_low", "estimated_ebitda_low"),
    "estimated_ebitda_high": ("ebitda_high", "estimated_ebitda_high"),
    "estimated_ebitda_avg": ("ebitda_avg", "estimated_ebitda_avg"),
    "estimated_ebit_low": ("ebit_low", "estimated_ebit_low"),
    "estimated_ebit_high": ("ebit_high", "estimated_ebit_high"),
    "estimated_ebit_avg": ("ebit_avg", "estimated_ebit_avg"),
    "estimated_net_income_low": ("net_income_low", "estimated_net_income_low"),
    "estimated_net_income_high": ("net_income_high", "estimated_net_income_high"),
    "estimated_net_income_avg": ("net_income_avg", "estimated_net_income_avg"),
    "estimated_eps_low": ("eps_low", "estimated_eps_low"),
    "estimated_eps_high": ("eps_high", "estimated_eps_high"),
    "estimated_eps_avg": ("eps_avg", "estimated_eps_avg"),
    "number_analyst_estimated_revenue": ("num_analysts_revenue", "number_analyst_estimated_revenue"),
    "number_analysts_estimated_eps": ("num_analysts_eps", "number_analysts_estimated_eps"),
}


def _normalize_estimates_row(row: dict[str, Any], *, fallback_symbol: str) -> dict[str, Any]:
    """Standard-named row with figures cleaned (missing -> ``None``, a real ``0`` kept) and the date parsed."""
    out = snake_keys(row)
    for target, sources in _ESTIMATES_SOURCES.items():
        present = [key for key in sources if key in out]
        if present:
            out[target] = out.pop(present[0])
            for key in present[1:]:
                out.pop(key, None)
    for name in _ESTIMATES_INT_FIELDS:
        if name in out:
            out[name] = as_int(out[name])
    for name in _ESTIMATES_FLOAT_FIELDS:
        if name in out:
            out[name] = as_float(out[name])
    out["date"] = as_date(out.get("date"))
    out["symbol"] = clean_text(out.get("symbol")) or fallback_symbol
    return out


class ConvexvalueAnalystEstimatesFetcher(
    Fetcher[ConvexvalueAnalystEstimatesQueryParams, list[ConvexvalueAnalystEstimatesData]]
):
    """Fetch analyst estimates through ConvexValue (one request per call, sorted by date descending)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueAnalystEstimatesQueryParams:
        return ConvexvalueAnalystEstimatesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueAnalystEstimatesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows(
                "analyst-estimates",
                symbol=to_fmp_symbol(query.symbol),
                period=query.period,
                limit=query.limit,
            )
        kept = [
            row
            for row in (_normalize_estimates_row(raw, fallback_symbol=query.symbol) for raw in rows)
            if row["date"] is not None
        ]
        if rows and not kept:
            raise ConvexValueError("FMP endpoint analyst-estimates returned no row with a usable date")
        return kept

    @staticmethod
    def transform_data(
        query: ConvexvalueAnalystEstimatesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueAnalystEstimatesData]]:
        del kwargs
        records = [ConvexvalueAnalystEstimatesData.model_validate(row) for row in data]
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.date, source=SOURCE_NAME)


# --------------------------------------------------------------------------- #
# forward estimates (EPS / EBITDA / Sales via FMP analyst-estimates)
# --------------------------------------------------------------------------- #


def _parse_estimate_symbols(value: Any) -> list[str]:
    if not isinstance(value, str):
        raise ValueError("symbol must be a non-empty string")
    symbols = [item.strip().upper() for item in value.split(",") if item.strip()]
    if not symbols:
        raise ValueError("symbol is required")
    return list(dict.fromkeys(symbols))


class ConvexvalueForwardEpsEstimatesQueryParams(ForwardEpsEstimatesQueryParams):
    """Forward EPS estimates query (FMP ``analyst-estimates``)."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    symbol: str = Field(description="Ticker symbol (or comma-separated list of symbols).")
    fiscal_period: Literal["annual", "quarter"] = Field(
        default="annual",
        description="Fiscal period ('annual' or 'quarter').",
    )
    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max estimate periods returned, applied locally after the forward-period filter "
        "(the full upstream list is read first unless include_historical is true).",
    )
    include_historical: bool = Field(
        default=False,
        description="When true, include past periods (date year < current UTC year).",
    )

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _validate_symbol(cls, value: Any) -> str:
        return ",".join(_parse_estimate_symbols(value))


class ConvexvalueForwardEpsEstimatesData(ForwardEpsEstimatesData):
    """One forward EPS estimate row."""


class ConvexvalueForwardEbitdaEstimatesQueryParams(ForwardEbitdaEstimatesQueryParams):
    """Forward EBITDA estimates query (FMP ``analyst-estimates``)."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    symbol: str = Field(description="Ticker symbol (or comma-separated list of symbols).")
    fiscal_period: Literal["annual", "quarter"] = Field(
        default="annual",
        description="Fiscal period ('annual' or 'quarter').",
    )
    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max estimate periods returned, applied locally after the forward-period filter "
        "(the full upstream list is read first unless include_historical is true).",
    )
    include_historical: bool = Field(
        default=False,
        description="When true, include past periods (date year < current UTC year).",
    )

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _validate_symbol(cls, value: Any) -> str:
        return ",".join(_parse_estimate_symbols(value))


class ConvexvalueForwardEbitdaEstimatesData(ForwardEbitdaEstimatesData):
    """One forward EBITDA estimate row."""


class ConvexvalueForwardSalesEstimatesQueryParams(ForwardSalesEstimatesQueryParams):
    """Forward sales/revenue estimates query (FMP ``analyst-estimates``)."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    symbol: str = Field(description="Ticker symbol (or comma-separated list of symbols).")
    fiscal_period: Literal["annual", "quarter"] = Field(
        default="annual",
        description="Fiscal period ('annual' or 'quarter').",
    )
    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max estimate periods returned, applied locally after the forward-period filter "
        "(the full upstream list is read first unless include_historical is true).",
    )
    include_historical: bool = Field(
        default=False,
        description="When true, include past periods (date year < current UTC year).",
    )

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _validate_symbol(cls, value: Any) -> str:
        return ",".join(_parse_estimate_symbols(value))


class ConvexvalueForwardSalesEstimatesData(ForwardSalesEstimatesData):
    """One forward sales/revenue estimate row."""


async def _fetch_forward_estimates(
    query: Any,
    credentials: dict[str, str] | None,
) -> list[dict[str, Any]]:
    symbols = _parse_estimate_symbols(query.symbol)
    all_rows: list[dict[str, Any]] = []
    # When filtering locally to forward periods only, avoid truncating upstream before filtering.
    upstream_limit = query.limit if query.include_historical else None
    with command_scope(credentials):
        for sym in symbols:
            rows = await fetch_fmp_rows(
                "analyst-estimates",
                symbol=to_fmp_symbol(sym),
                period=query.fiscal_period,
                limit=upstream_limit,
            )
            kept = [
                row
                for row in (_normalize_estimates_row(raw, fallback_symbol=sym) for raw in rows)
                if row["date"] is not None
            ]
            if rows and not kept:
                raise ConvexValueError("FMP endpoint analyst-estimates returned no row with a usable date")
            all_rows.extend(kept)
    return all_rows


def _filter_and_sort_forward(
    query: Any,
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    symbols = _parse_estimate_symbols(query.symbol)
    order = {sym: idx for idx, sym in enumerate(symbols)}
    current_year = _utc_today().year
    filtered = [
        row
        for row in rows
        if row.get("date") is not None and (query.include_historical or row["date"].year >= current_year)
    ]
    filtered.sort(
        key=lambda row: (
            order.get(str(row.get("symbol") or "").upper(), len(order)),
            row["date"],
        )
    )
    return filtered


class ConvexvalueForwardEpsEstimatesFetcher(
    Fetcher[ConvexvalueForwardEpsEstimatesQueryParams, list[ConvexvalueForwardEpsEstimatesData]]
):
    """Fetch forward EPS estimates through ConvexValue (FMP ``analyst-estimates``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueForwardEpsEstimatesQueryParams:
        return ConvexvalueForwardEpsEstimatesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueForwardEpsEstimatesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_forward_estimates(query, credentials)

    @staticmethod
    def transform_data(
        query: ConvexvalueForwardEpsEstimatesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueForwardEpsEstimatesData]]:
        del kwargs
        ordered = _filter_and_sort_forward(query, data)
        records = [
            ConvexvalueForwardEpsEstimatesData.model_validate(
                {
                    "symbol": row["symbol"],
                    "date": row["date"],
                    "low_estimate": row.get("estimated_eps_low"),
                    "high_estimate": row.get("estimated_eps_high"),
                    "mean": row.get("estimated_eps_avg"),
                    "number_of_analysts": row.get("number_analysts_estimated_eps"),
                }
            )
            for row in ordered
        ]
        return finalize_rows(records, limit=query.limit, source=SOURCE_NAME)


class ConvexvalueForwardEbitdaEstimatesFetcher(
    Fetcher[ConvexvalueForwardEbitdaEstimatesQueryParams, list[ConvexvalueForwardEbitdaEstimatesData]]
):
    """Fetch forward EBITDA estimates through ConvexValue (FMP ``analyst-estimates``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueForwardEbitdaEstimatesQueryParams:
        return ConvexvalueForwardEbitdaEstimatesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueForwardEbitdaEstimatesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_forward_estimates(query, credentials)

    @staticmethod
    def transform_data(
        query: ConvexvalueForwardEbitdaEstimatesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueForwardEbitdaEstimatesData]]:
        del kwargs
        ordered = _filter_and_sort_forward(query, data)
        records = [
            ConvexvalueForwardEbitdaEstimatesData.model_validate(
                {
                    "symbol": row["symbol"],
                    "period_ending": row["date"],
                    "low_estimate": row.get("estimated_ebitda_low"),
                    "high_estimate": row.get("estimated_ebitda_high"),
                    "mean": row.get("estimated_ebitda_avg"),
                }
            )
            for row in ordered
        ]
        return finalize_rows(records, limit=query.limit, source=SOURCE_NAME)


class ConvexvalueForwardSalesEstimatesFetcher(
    Fetcher[ConvexvalueForwardSalesEstimatesQueryParams, list[ConvexvalueForwardSalesEstimatesData]]
):
    """Fetch forward sales/revenue estimates through ConvexValue (FMP ``analyst-estimates``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueForwardSalesEstimatesQueryParams:
        return ConvexvalueForwardSalesEstimatesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueForwardSalesEstimatesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        return await _fetch_forward_estimates(query, credentials)

    @staticmethod
    def transform_data(
        query: ConvexvalueForwardSalesEstimatesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueForwardSalesEstimatesData]]:
        del kwargs
        ordered = _filter_and_sort_forward(query, data)
        records = [
            ConvexvalueForwardSalesEstimatesData.model_validate(
                {
                    "symbol": row["symbol"],
                    "date": row["date"],
                    "low_estimate": row.get("estimated_revenue_low"),
                    "high_estimate": row.get("estimated_revenue_high"),
                    "mean": row.get("estimated_revenue_avg"),
                    "number_of_analysts": row.get("number_analyst_estimated_revenue"),
                }
            )
            for row in ordered
        ]
        return finalize_rows(records, limit=query.limit, source=SOURCE_NAME)


__all__ = [
    "ConvexvalueAnalystEstimatesData",
    "ConvexvalueAnalystEstimatesFetcher",
    "ConvexvalueAnalystEstimatesQueryParams",
    "ConvexvalueEarningsTranscriptData",
    "ConvexvalueEarningsTranscriptFetcher",
    "ConvexvalueEarningsTranscriptQueryParams",
    "ConvexvalueForwardEbitdaEstimatesData",
    "ConvexvalueForwardEbitdaEstimatesFetcher",
    "ConvexvalueForwardEbitdaEstimatesQueryParams",
    "ConvexvalueForwardEpsEstimatesData",
    "ConvexvalueForwardEpsEstimatesFetcher",
    "ConvexvalueForwardEpsEstimatesQueryParams",
    "ConvexvalueForwardSalesEstimatesData",
    "ConvexvalueForwardSalesEstimatesFetcher",
    "ConvexvalueForwardSalesEstimatesQueryParams",
    "ConvexvalueHistoricalEpsData",
    "ConvexvalueHistoricalEpsFetcher",
    "ConvexvalueHistoricalEpsQueryParams",
]
