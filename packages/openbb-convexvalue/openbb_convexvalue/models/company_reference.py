"""Company profile and basic reference information (FMP stable through CV).

One official OpenBB standard model per command, read as a single source
through the CV ``fmp/stable`` proxy:

| fetcher | standard model | FMP stable endpoint |
|---|---|---|
| ``ConvexvalueEquityInfoFetcher`` | ``EquityInfo`` | ``profile`` |
| ``ConvexvalueEquityPeersFetcher`` | ``EquityPeers`` | ``stock-peers`` |
| ``ConvexvalueKeyExecutivesFetcher`` | ``KeyExecutives`` | ``key-executives`` |
| ``ConvexvalueExecutiveCompensationFetcher`` | ``ExecutiveCompensation`` | ``governance-executive-compensation`` |
| ``ConvexvalueHistoricalEmployeesFetcher`` | ``HistoricalEmployees`` | ``historical-employee-count`` |
| ``ConvexvalueHistoricalMarketCapFetcher`` | ``HistoricalMarketCap`` | ``historical-market-capitalization`` |
| ``ConvexvalueShareStatisticsFetcher`` | ``ShareStatistics`` | ``shares-float`` |

plus the CV-only ``ConvexvalueEquityLookupFetcher`` answering exactly one of
``cik`` / ``cusip`` / ``isin`` / ``symbol`` through the matching
``search-{cik,cusip,isin,exchange-variants}`` endpoint.

Shared boundaries: an empty upstream list is a legal empty success
(``result=[]``); an FMP error payload or a malformed (non-list) body raises
:class:`ConvexValueError`. FMP prints missing values as ``""`` / ``"NA"`` /
``"N/A"`` — those read as ``None`` while a real ``0`` / ``False`` is kept.
Symbols travel through :func:`to_fmp_symbol` (``BRK.B`` -> ``BRK-B``).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from openbb_core.provider.standard_models.equity_info import (
    EquityInfoData,
    EquityInfoQueryParams,
)
from openbb_core.provider.standard_models.equity_peers import (
    EquityPeersData,
    EquityPeersQueryParams,
)
from openbb_core.provider.standard_models.equity_search import EquitySearchData
from openbb_core.provider.standard_models.executive_compensation import (
    ExecutiveCompensationData,
    ExecutiveCompensationQueryParams,
)
from openbb_core.provider.standard_models.historical_employees import (
    HistoricalEmployeesData,
    HistoricalEmployeesQueryParams,
)
from openbb_core.provider.standard_models.historical_market_cap import (
    HistoricalMarketCapData,
    HistoricalMarketCapQueryParams,
)
from openbb_core.provider.standard_models.key_executives import (
    KeyExecutivesData,
    KeyExecutivesQueryParams,
)
from openbb_core.provider.standard_models.share_statistics import (
    ShareStatisticsData,
    ShareStatisticsQueryParams,
)
from pydantic import Field, model_validator

from ..fmp import (
    as_date,
    as_int,
    clean_text,
    day_segments,
    fetch_fmp_rows,
    finalize_rows,
    to_fmp_symbol,
)
from ..transport import command_scope
from ..window import utc_today
from .strict_text import strict_str_validator, strict_upper_symbol_validator

#: Default lookback of the market-cap history when no date is given: the last
#: 365 days ending today (upstream would otherwise return its whole archive).
MARKET_CAP_DEFAULT_DAYS = 365

#: Longest span (days) asked of historical-market-capitalization per request.
MARKET_CAP_SEGMENT_DAYS = 1825

_MISSING_MARKERS = frozenset({"", "NA", "N/A"})


def _clean_row(row: dict[str, Any]) -> dict[str, Any]:
    """Read FMP's missing-value prints (``""`` / ``"NA"`` / ``"N/A"``) as null.

    A real ``0`` / ``False`` stays: only blank or placeholder text is missing.
    """
    return {
        key: (None if isinstance(value, str) and value.strip().upper() in _MISSING_MARKERS else value)
        for key, value in row.items()
    }


# --------------------------------------------------------------------------- #
# equity_info (FMP profile)
# --------------------------------------------------------------------------- #


class ConvexvalueEquityInfoQueryParams(EquityInfoQueryParams):
    """Company profile query (FMP ``profile``)."""

    to_upper = strict_upper_symbol_validator()


class ConvexvalueEquityInfoData(EquityInfoData):
    """Company profile: the standard ``EquityInfo`` field set plus the FMP
    ``profile`` extras (price, beta, market cap, ETF/fund flags)."""

    __alias_dict__ = {
        "name": "companyName",
        "stock_exchange": "exchange",
        "company_url": "website",
        "business_phone_no": "phone",
        "hq_address1": "address",
        "hq_address_city": "city",
        "hq_address_postal_code": "zip",
        "hq_state": "state",
        "hq_country": "country",
        "employees": "fullTimeEmployees",
        "industry_category": "industry",
        "long_description": "description",
        "first_stock_price_date": "ipoDate",
    }

    cik: str | None = Field(default=None, coerce_numbers_to_str=True)
    cusip: str | None = Field(default=None, coerce_numbers_to_str=True)
    isin: str | None = Field(default=None, coerce_numbers_to_str=True)
    exchange_full_name: str | None = Field(default=None)
    currency: str | None = Field(default=None)
    market_cap: int | float | None = Field(default=None)
    price: float | None = Field(default=None)
    beta: float | None = Field(default=None)
    is_etf: bool | None = Field(default=None)
    is_actively_trading: bool | None = Field(default=None)
    is_adr: bool | None = Field(default=None)
    is_fund: bool | None = Field(default=None)
    image: str | None = Field(default=None)
    sector: str | None = Field(default=None)


class ConvexvalueEquityInfoFetcher(Fetcher[ConvexvalueEquityInfoQueryParams, list[ConvexvalueEquityInfoData]]):
    """Fetch the company profile through ConvexValue (FMP ``profile``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEquityInfoQueryParams:
        return ConvexvalueEquityInfoQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEquityInfoQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("profile", symbol=to_fmp_symbol(query.symbol))
        return [_clean_row(row) for row in rows]

    @staticmethod
    def transform_data(
        query: ConvexvalueEquityInfoQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEquityInfoData]]:
        del query, kwargs
        records = [ConvexvalueEquityInfoData.model_validate(row) for row in data]
        return finalize_rows(records)


# --------------------------------------------------------------------------- #
# equity_peers (FMP stock-peers)
# --------------------------------------------------------------------------- #


class ConvexvalueEquityPeersQueryParams(EquityPeersQueryParams):
    """Equity peers query (FMP ``stock-peers``)."""

    to_upper = strict_upper_symbol_validator()


class ConvexvalueEquityPeersData(EquityPeersData):
    """One peer of the requested company (one row per peer ``symbol``)."""

    __alias_dict__ = {
        "name": "companyName",
        "market_cap": "mktCap",
    }

    name: str | None = Field(default=None)
    price: float | None = Field(default=None)
    market_cap: int | float | None = Field(default=None)


class ConvexvalueEquityPeersFetcher(Fetcher[ConvexvalueEquityPeersQueryParams, list[ConvexvalueEquityPeersData]]):
    """Fetch the peer companies through ConvexValue (FMP ``stock-peers``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEquityPeersQueryParams:
        return ConvexvalueEquityPeersQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEquityPeersQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("stock-peers", symbol=to_fmp_symbol(query.symbol))
        return [_clean_row(row) for row in rows]

    @staticmethod
    def transform_data(
        query: ConvexvalueEquityPeersQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEquityPeersData]]:
        del query, kwargs
        records = [ConvexvalueEquityPeersData.model_validate(row) for row in data]
        # Peers are presented largest first; rows without a market cap go last.
        return finalize_rows(records, sort_key=lambda record: record.market_cap, reverse=True)


# --------------------------------------------------------------------------- #
# key_executives (FMP key-executives)
# --------------------------------------------------------------------------- #


class ConvexvalueKeyExecutivesQueryParams(KeyExecutivesQueryParams):
    """Key executives query (FMP ``key-executives``)."""

    to_upper = strict_upper_symbol_validator()


class ConvexvalueKeyExecutivesData(KeyExecutivesData):
    """One key executive (``title`` and ``name`` are required upstream fields)."""


class ConvexvalueKeyExecutivesFetcher(Fetcher[ConvexvalueKeyExecutivesQueryParams, list[ConvexvalueKeyExecutivesData]]):
    """Fetch the executive roster through ConvexValue (FMP ``key-executives``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueKeyExecutivesQueryParams:
        return ConvexvalueKeyExecutivesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueKeyExecutivesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("key-executives", symbol=to_fmp_symbol(query.symbol))
        return [_clean_row(row) for row in rows]

    @staticmethod
    def transform_data(
        query: ConvexvalueKeyExecutivesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueKeyExecutivesData]]:
        del query, kwargs
        records = [ConvexvalueKeyExecutivesData.model_validate(row) for row in data]
        return finalize_rows(records)


# --------------------------------------------------------------------------- #
# executive_compensation (FMP governance-executive-compensation)
# --------------------------------------------------------------------------- #


class ConvexvalueExecutiveCompensationQueryParams(ExecutiveCompensationQueryParams):
    """Executive compensation query (FMP ``governance-executive-compensation``)."""

    to_upper = strict_upper_symbol_validator()


class ConvexvalueExecutiveCompensationData(ExecutiveCompensationData):
    """One compensation record with the filing provenance the SEC source adds."""

    __alias_dict__ = {
        "executive": "nameAndPosition",
        "url": "link",
    }

    cik: str | None = Field(default=None, coerce_numbers_to_str=True)
    filing_date: date | None = Field(default=None, description="Filing date of the compensating 10-K/DEF 14A.")
    accepted_date: datetime | None = Field(default=None, description="Acceptance instant of the filing.")
    name_and_position: str | None = Field(default=None, description="Executive name and position, as published.")
    url: str | None = Field(default=None, description="Filing document URL.")


def _compensation_row(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize one governance row: clean missing markers, derive the fields
    the alias map consumes so both spellings of the executive stay filled."""
    out = _clean_row(row)
    out["name_and_position"] = clean_text(out.get("nameAndPosition"))
    out["filing_date"] = as_date(out.get("filingDate"))
    return out


class ConvexvalueExecutiveCompensationFetcher(
    Fetcher[ConvexvalueExecutiveCompensationQueryParams, list[ConvexvalueExecutiveCompensationData]]
):
    """Fetch compensation records through ConvexValue (FMP governance endpoint)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueExecutiveCompensationQueryParams:
        return ConvexvalueExecutiveCompensationQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueExecutiveCompensationQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows(
                "governance-executive-compensation",
                symbol=to_fmp_symbol(query.symbol),
            )
        return [_compensation_row(row) for row in rows]

    @staticmethod
    def transform_data(
        query: ConvexvalueExecutiveCompensationQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueExecutiveCompensationData]]:
        del query, kwargs
        records = [ConvexvalueExecutiveCompensationData.model_validate(row) for row in data]
        return finalize_rows(records, sort_key=lambda record: record.year, reverse=True)


# --------------------------------------------------------------------------- #
# historical_employees (FMP historical-employee-count)
# --------------------------------------------------------------------------- #


class ConvexvalueHistoricalEmployeesQueryParams(HistoricalEmployeesQueryParams):
    """Historical employee count query (FMP ``historical-employee-count``)."""

    to_upper = strict_upper_symbol_validator()

    @model_validator(mode="after")
    def validate_window(self) -> ConvexvalueHistoricalEmployeesQueryParams:
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            raise ValueError(f"start_date {self.start_date.isoformat()} is after end_date {self.end_date.isoformat()}")
        return self


class ConvexvalueHistoricalEmployeesData(HistoricalEmployeesData):
    """Reported employee count for one filing (``date``/``employees`` stay the
    required standard fields; the filing provenance rides along)."""

    __alias_dict__ = {
        "employees": "employeeCount",
        "company_name": "companyName",
        "source": "formType",
        "url": "source",
    }

    company_name: str | None = Field(default=None)
    source: str | None = Field(default=None, description="Form type the count comes from.")
    url: str | None = Field(default=None, description="Filing document URL.")
    filing_date: date | None = Field(default=None)
    accepted_date: datetime | None = Field(default=None)
    cik: str | None = Field(default=None, coerce_numbers_to_str=True)


def _employees_row(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize one employee-count row: the report period names ``date``
    (falling back to the filing date when the period is absent)."""
    out = _clean_row(row)
    out["date"] = as_date(out.get("periodOfReport")) or as_date(out.get("filingDate"))
    out["employees"] = as_int(out.get("employeeCount"))
    out["filing_date"] = as_date(out.get("filingDate"))
    return out


class ConvexvalueHistoricalEmployeesFetcher(
    Fetcher[ConvexvalueHistoricalEmployeesQueryParams, list[ConvexvalueHistoricalEmployeesData]]
):
    """Fetch the employee-count history through ConvexValue (FMP endpoint)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueHistoricalEmployeesQueryParams:
        return ConvexvalueHistoricalEmployeesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueHistoricalEmployeesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("historical-employee-count", symbol=to_fmp_symbol(query.symbol))
        prepared: list[dict[str, Any]] = []
        for raw in rows:
            row = _employees_row(raw)
            # ``date`` and ``employees`` are required by the standard model: a
            # row missing either is malformed and is dropped.
            if row["date"] is None or row["employees"] is None:
                continue
            if query.start_date is not None and row["date"] < query.start_date:
                continue
            if query.end_date is not None and row["date"] > query.end_date:
                continue
            prepared.append(row)
        return prepared

    @staticmethod
    def transform_data(
        query: ConvexvalueHistoricalEmployeesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueHistoricalEmployeesData]]:
        del query, kwargs
        records = [ConvexvalueHistoricalEmployeesData.model_validate(row) for row in data]
        return finalize_rows(records, sort_key=lambda record: record.date, reverse=True)


# --------------------------------------------------------------------------- #
# historical_market_cap (FMP historical-market-capitalization)
# --------------------------------------------------------------------------- #


class ConvexvalueHistoricalMarketCapQueryParams(HistoricalMarketCapQueryParams):
    """Historical market capitalization query (FMP ``historical-market-capitalization``).

    Without dates the window is the last 365 days ending today: the upstream
    endpoint would otherwise return its whole archive for the symbol.
    """

    to_upper = strict_upper_symbol_validator()

    @model_validator(mode="after")
    def validate_window(self) -> ConvexvalueHistoricalMarketCapQueryParams:
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            raise ValueError(f"start_date {self.start_date.isoformat()} is after end_date {self.end_date.isoformat()}")
        return self


class ConvexvalueHistoricalMarketCapData(HistoricalMarketCapData):
    """Market capitalization on one date (``date``/``symbol``/``market_cap``
    are the required standard fields)."""


class ConvexvalueHistoricalMarketCapFetcher(
    Fetcher[ConvexvalueHistoricalMarketCapQueryParams, list[ConvexvalueHistoricalMarketCapData]]
):
    """Fetch the market-cap history through ConvexValue, reading windows of at
    most 1,825 days per request and de-duplicating the shared segment days."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueHistoricalMarketCapQueryParams:
        return ConvexvalueHistoricalMarketCapQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueHistoricalMarketCapQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        end = query.end_date or utc_today()
        start = query.start_date or (end - timedelta(days=MARKET_CAP_DEFAULT_DAYS - 1))
        symbol = to_fmp_symbol(query.symbol)
        raw_rows: list[dict[str, Any]] = []
        with command_scope(credentials):
            for seg_start, seg_end in day_segments(start, end, MARKET_CAP_SEGMENT_DAYS):
                raw_rows.extend(
                    await fetch_fmp_rows(
                        "historical-market-capitalization",
                        symbol=symbol,
                        **{"from": seg_start.isoformat(), "to": seg_end.isoformat()},
                    )
                )
        prepared: list[dict[str, Any]] = []
        seen: set[date] = set()
        for raw in raw_rows:
            row = _clean_row(raw)
            row["date"] = as_date(row.get("date"))
            # Both standard fields are required: a row missing one is malformed.
            if row["date"] is None or row.get("marketCap") is None:
                continue
            # A row outside the requested window is an upstream overrun; a date
            # already seen is a shared segment boundary answered twice.
            if row["date"] < start or row["date"] > end or row["date"] in seen:
                continue
            seen.add(row["date"])
            prepared.append(row)
        return prepared

    @staticmethod
    def transform_data(
        query: ConvexvalueHistoricalMarketCapQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueHistoricalMarketCapData]]:
        del kwargs
        records = [ConvexvalueHistoricalMarketCapData.model_validate(row) for row in data]
        return finalize_rows(records, sort_key=lambda record: record.date, reverse=True)


# --------------------------------------------------------------------------- #
# share_statistics (FMP shares-float)
# --------------------------------------------------------------------------- #


class ConvexvalueShareStatisticsQueryParams(ShareStatisticsQueryParams):
    """Share statistics query (FMP ``shares-float``)."""

    to_upper = strict_upper_symbol_validator()


class ConvexvalueShareStatisticsData(ShareStatisticsData):
    """Share statistics snapshot with the upstream source document URL."""

    source: str | None = Field(default=None, description="Source document URL.")


class ConvexvalueShareStatisticsFetcher(
    Fetcher[ConvexvalueShareStatisticsQueryParams, list[ConvexvalueShareStatisticsData]]
):
    """Fetch the shares-float snapshot through ConvexValue (FMP endpoint)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueShareStatisticsQueryParams:
        return ConvexvalueShareStatisticsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueShareStatisticsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("shares-float", symbol=to_fmp_symbol(query.symbol))
        prepared = []
        for raw in rows:
            row = _clean_row(raw)
            row["date"] = as_date(row.get("date"))
            prepared.append(row)
        return prepared

    @staticmethod
    def transform_data(
        query: ConvexvalueShareStatisticsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueShareStatisticsData]]:
        del query, kwargs
        records = [ConvexvalueShareStatisticsData.model_validate(row) for row in data]
        return finalize_rows(records)


# --------------------------------------------------------------------------- #
# equity lookup (FMP search-*), the CV-only command
# --------------------------------------------------------------------------- #

_LOOKUP_ENDPOINTS: dict[str, str] = {
    "cik": "search-cik",
    "cusip": "search-cusip",
    "isin": "search-isin",
    "symbol": "search-exchange-variants",
}


class ConvexvalueEquityLookupQueryParams(QueryParams):
    """Security lookup query: exactly one of ``cik`` / ``cusip`` / ``isin`` /
    ``symbol`` names the search endpoint to read."""

    cik: str | None = Field(default=None, description="CIK (leading zeros kept).")
    cusip: str | None = Field(default=None, description="CUSIP.")
    isin: str | None = Field(default=None, description="ISIN.")
    symbol: str | None = Field(
        default=None, description="Security code (exchange variants: every listing of the company)."
    )
    limit: int | None = Field(default=None, ge=1, description="Max records after sorting.")

    # Strict str-only identifiers (see ``strict_text``): a bare CLI int must be
    # quoted, not stringified — a CIK/CUSIP's leading zeros would be lost.
    _strict_cik = strict_str_validator("cik")
    _strict_cusip = strict_str_validator("cusip")
    _strict_isin = strict_str_validator("isin")
    _strict_symbol = strict_str_validator("symbol")

    @model_validator(mode="after")
    def validate_exactly_one(self) -> ConvexvalueEquityLookupQueryParams:
        if sum(1 for value in (self.cik, self.cusip, self.isin, self.symbol) if value) != 1:
            raise ValueError("exactly one of cik, cusip, isin or symbol is required")
        return self


class ConvexvalueEquityLookupData(EquitySearchData):
    """A listing identified by CIK / CUSIP / ISIN / exchange variant."""

    __alias_dict__ = {
        "name": "companyName",
        "stock_exchange": "exchange",
    }

    cik: str | None = Field(default=None, coerce_numbers_to_str=True)
    cusip: str | None = Field(default=None, coerce_numbers_to_str=True)
    isin: str | None = Field(default=None, coerce_numbers_to_str=True)
    stock_exchange: str | None = Field(default=None, description="Exchange short name (e.g. NASDAQ).")
    exchange_full_name: str | None = Field(default=None)
    currency: str | None = Field(default=None)
    market_cap: int | float | None = Field(default=None)
    price: float | None = Field(default=None)
    beta: float | None = Field(default=None)
    exchange_variants: str | None = Field(default=None, description="Other listings of the same company.")


def _lookup_row(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize one search row: pre-resolve the fields whose upstream keys the
    alias map would translate, so the cleaned values win."""
    out = _clean_row(row)
    out["name"] = clean_text(out.get("name") or out.get("companyName"))
    out["stock_exchange"] = clean_text(out.get("stock_exchange") or out.get("exchange"))
    out["exchange_full_name"] = clean_text(out.get("exchange_full_name") or out.get("exchangeFullName"))
    for raw_key in ("companyName", "exchange", "exchangeFullName"):
        out.pop(raw_key, None)
    return out


class ConvexvalueEquityLookupFetcher(Fetcher[ConvexvalueEquityLookupQueryParams, list[ConvexvalueEquityLookupData]]):
    """Look a listing up by exactly one identifier through the matching FMP
    ``search-*`` endpoint."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEquityLookupQueryParams:
        return ConvexvalueEquityLookupQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEquityLookupQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        key = next(k for k in _LOOKUP_ENDPOINTS if getattr(query, k))
        value = to_fmp_symbol(query.symbol) if key == "symbol" else getattr(query, key)
        with command_scope(credentials):
            rows = await fetch_fmp_rows(_LOOKUP_ENDPOINTS[key], **{key: value})
        return [_lookup_row(row) for row in rows]

    @staticmethod
    def transform_data(
        query: ConvexvalueEquityLookupQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEquityLookupData]]:
        del kwargs
        records = [ConvexvalueEquityLookupData.model_validate(row) for row in data]
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.symbol, reverse=False)


__all__ = [
    "ConvexvalueEquityInfoData",
    "ConvexvalueEquityInfoFetcher",
    "ConvexvalueEquityInfoQueryParams",
    "ConvexvalueEquityLookupData",
    "ConvexvalueEquityLookupFetcher",
    "ConvexvalueEquityLookupQueryParams",
    "ConvexvalueEquityPeersData",
    "ConvexvalueEquityPeersFetcher",
    "ConvexvalueEquityPeersQueryParams",
    "ConvexvalueExecutiveCompensationData",
    "ConvexvalueExecutiveCompensationFetcher",
    "ConvexvalueExecutiveCompensationQueryParams",
    "ConvexvalueHistoricalEmployeesData",
    "ConvexvalueHistoricalEmployeesFetcher",
    "ConvexvalueHistoricalEmployeesQueryParams",
    "ConvexvalueHistoricalMarketCapData",
    "ConvexvalueHistoricalMarketCapFetcher",
    "ConvexvalueHistoricalMarketCapQueryParams",
    "ConvexvalueKeyExecutivesData",
    "ConvexvalueKeyExecutivesFetcher",
    "ConvexvalueKeyExecutivesQueryParams",
    "ConvexvalueShareStatisticsData",
    "ConvexvalueShareStatisticsFetcher",
    "ConvexvalueShareStatisticsQueryParams",
]
