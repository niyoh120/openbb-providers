"""Equity search (FMP keyword search or the full stock-list directory) and the
FMP ``company-screener``, read as single sources through the ConvexValue proxy.

| fetcher | standard model | FMP stable endpoint |
|---|---|---|
| ``ConvexvalueEquitySearchFetcher`` | ``EquitySearch`` | ``search-symbol`` / ``search-name`` / ``stock-list`` |
| ``ConvexvalueEquityScreenerFetcher`` | ``EquityScreener`` | ``company-screener`` |

Search modes (``mode``):

- ``search`` (default): the server-side keyword endpoints. A blank keyword is
  an empty success without a request (the endpoints answer the whole directory
  for it). One page is read at the upstream cap (``SEARCH_PAGE_SIZE``) and
  ``offset`` / ``limit`` slice it locally, so a full page has an unknown total
  (``total=None`` in the metadata) — the snapshot may continue beyond the cap.
  ``exchange`` narrows the search server-side.
- ``directory``: the whole ``stock-list`` snapshot fetched once, filtered
  locally on the keyword (``is_symbol``: symbol prefix, which subsumes an
  exact match; otherwise a case-insensitive substring on symbol or name; a
  blank keyword keeps every row), sorted by symbol then name and paged with
  ``offset`` / ``limit`` (``limit=None`` reads to the end).

The screener forwards only the filters that were set — an unset filter stays
out of the request body, so another provider's same-named command fields never
leak into the call (the official ``EquityScreener`` standard model has no
fields, so every parameter here is a provider extra in a multi-provider merge).

Shared boundaries: an empty upstream list is a legal empty success
(``result=[]``); an FMP error payload or a malformed (non-list) body raises
:class:`ConvexValueError`. FMP prints missing values as ``""`` / ``"NA"`` /
``"N/A"`` — those read as ``None`` while a real ``0`` / ``False`` is kept.
"""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.equity_screener import (
    EquityScreenerData,
    EquityScreenerQueryParams,
)
from openbb_core.provider.standard_models.equity_search import (
    EquitySearchData,
    EquitySearchQueryParams,
)
from pydantic import Field

from ..fmp import as_float, as_int, clean_text, fetch_fmp_rows, finalize_rows
from ..transport import command_scope
from .strict_text import strict_str_validator

#: ``search-symbol`` / ``search-name`` cap one page at 500 rows (live, 2026-11-30);
#: a full page has an unknown total.
SEARCH_PAGE_SIZE = 500

#: FMP prints missing values as these markers (see ``_clean_row``).
_MISSING_MARKERS = frozenset({"", "NA", "N/A"})


# --------------------------------------------------------------------------- #
# equity_search (FMP search-symbol / search-name / stock-list)
# --------------------------------------------------------------------------- #


class ConvexvalueEquitySearchQueryParams(EquitySearchQueryParams):
    """Equity search query: the keyword endpoints or the full stock-list directory."""

    mode: Literal["search", "directory"] = Field(
        default="search",
        description=(
            "search (default) reads the server-side keyword endpoints; directory reads the whole stock-list "
            "snapshot once and filters, sorts and pages it locally."
        ),
    )
    limit: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Max records. directory: applied after the symbol/name sort (None = to the end); search: applied "
            "to the upstream page's relevance order."
        ),
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="Rows to skip (directory: after sorting; search: within the upstream page's order).",
    )
    exchange: str | None = Field(
        default=None,
        description="Filter the keyword name search by exchange (e.g. NASDAQ). Search mode only: the directory "
        "snapshot carries no exchange.",
    )

    # Strict str-only keyword: the CLI's ast.literal_eval types a bare pure-digit
    # token, which must be quoted, never stringified — see ``strict_text``.
    _strict_query = strict_str_validator("query")


class ConvexvalueEquitySearchData(EquitySearchData):
    """One matched listing (the standard ``EquitySearch`` symbol/name pair)."""


def _listing_row(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize one search/directory row to the standard pair: FMP prints the
    company name as ``name`` on most endpoints and ``companyName`` on others."""
    return {
        "symbol": clean_text(row.get("symbol")),
        "name": clean_text(row.get("name") or row.get("companyName")),
    }


def _filter_directory(
    rows: list[dict[str, Any]],
    keyword: str,
    *,
    is_symbol: bool,
) -> list[dict[str, Any]]:
    """Keep the keyword matches and sort them: symbol, then name (both
    case-insensitive). A blank keyword keeps the whole snapshot."""
    text = str(keyword or "").strip().casefold()
    if not text:
        kept = list(rows)
    elif is_symbol:
        kept = [row for row in rows if str(row.get("symbol") or "").casefold().startswith(text)]
    else:
        kept = [
            row
            for row in rows
            if text in str(row.get("symbol") or "").casefold() or text in str(row.get("name") or "").casefold()
        ]
    kept.sort(key=lambda row: (str(row.get("symbol") or "").upper(), str(row.get("name") or "").casefold()))
    return kept


def _page(rows: list[dict[str, Any]], *, offset: int, limit: int | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Slice ``[offset, offset + limit)`` (``limit=None`` reads to the end; an
    offset past the end is an empty window, never an error) and describe the
    window in metadata."""
    total = len(rows)
    start = min(offset, total)
    end = total if limit is None else min(total, start + limit)
    return rows[start:end], {
        "offset": offset,
        "limit": limit,
        "returned": end - start,
        "total": total,
        "truncated": end < total,
    }


def _search_page(rows: list[dict[str, Any]], *, offset: int, limit: int | None) -> dict[str, Any]:
    """One keyword-search page: a page at the upstream cap has an unknown total
    (``total=None``) — only ``upstream_cap`` tells that a cap was hit."""
    page, meta = _page(rows, offset=offset, limit=limit)
    capped = len(rows) >= SEARCH_PAGE_SIZE
    if capped:
        meta["total"] = None
    meta["upstream_cap"] = SEARCH_PAGE_SIZE if capped else None
    return {"rows": page, "meta": meta}


class ConvexvalueEquitySearchFetcher(Fetcher[ConvexvalueEquitySearchQueryParams, list[ConvexvalueEquitySearchData]]):
    """Fetch equities through ConvexValue: FMP keyword search or the stock-list directory."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEquitySearchQueryParams:
        return ConvexvalueEquitySearchQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEquitySearchQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del kwargs
        with command_scope(credentials):
            if query.mode == "directory":
                rows = [_listing_row(row) for row in await fetch_fmp_rows("stock-list")]
                kept = _filter_directory(rows, query.query, is_symbol=query.is_symbol)
                page, meta = _page(kept, offset=query.offset, limit=query.limit)
                return {"rows": page, "meta": meta}
            text = query.query.strip()
            if not text:
                # The keyword endpoints answer the whole directory for a blank
                # keyword: skip the request and answer an empty page instead.
                page, meta = _page([], offset=query.offset, limit=query.limit)
                meta["total"] = None  # nothing was asked, so the total is unknown
                return {"rows": page, "meta": meta}
            if query.is_symbol:
                rows = await fetch_fmp_rows("search-symbol", query=text, limit=SEARCH_PAGE_SIZE)
            else:
                rows = await fetch_fmp_rows("search-name", query=text, exchange=query.exchange, limit=SEARCH_PAGE_SIZE)
            return _search_page([_listing_row(row) for row in rows], offset=query.offset, limit=query.limit)

    @staticmethod
    def transform_data(
        query: ConvexvalueEquitySearchQueryParams,
        data: dict[str, Any],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEquitySearchData]]:
        del query, kwargs  # the offset/limit window was already applied to the rows
        records = [ConvexvalueEquitySearchData.model_validate(row) for row in data["rows"]]
        return AnnotatedResult(result=records, metadata=dict(data["meta"]))


# --------------------------------------------------------------------------- #
# equity_screener (FMP company-screener)
# --------------------------------------------------------------------------- #


class ConvexvalueEquityScreenerQueryParams(EquityScreenerQueryParams):
    """FMP ``company-screener`` query: every filter is optional and only the
    set ones travel in the request body."""

    mktcap_min: int | None = Field(default=None, description="Filter by market cap greater than this value.")
    mktcap_max: int | None = Field(default=None, description="Filter by market cap less than this value.")
    price_min: float | None = Field(default=None, description="Filter by price greater than this value.")
    price_max: float | None = Field(default=None, description="Filter by price less than this value.")
    beta_min: float | None = Field(default=None, description="Filter by a beta greater than this value.")
    beta_max: float | None = Field(default=None, description="Filter by a beta less than this value.")
    volume_min: int | None = Field(default=None, description="Filter by volume greater than this value.")
    volume_max: int | None = Field(default=None, description="Filter by volume less than this value.")
    dividend_min: float | None = Field(
        default=None, description="Filter by the last annual dividend amount greater than this value."
    )
    dividend_max: float | None = Field(
        default=None, description="Filter by the last annual dividend amount less than this value."
    )
    sector: str | None = Field(default=None, description="Filter by sector (e.g. Technology).")
    industry: str | None = Field(default=None, description="Filter by industry (e.g. Consumer Electronics).")
    country: str | None = Field(default=None, description="Filter by country (two-letter code, e.g. US).")
    exchange: str | None = Field(default=None, description="Filter by exchange short name (e.g. NASDAQ).")
    is_etf: bool | None = Field(default=None, description="If true, includes ETFs.")
    is_fund: bool | None = Field(default=None, description="If true, includes funds.")
    is_actively_trading: bool | None = Field(default=None, description="If false, returns only inactive tickers.")
    limit: int | None = Field(
        default=100, ge=1, description="Limit the number of results to return (applied server-side)."
    )


class ConvexvalueEquityScreenerData(EquityScreenerData):
    """One screened ticker: the standard ``EquityScreener`` pair plus the FMP
    ``company-screener`` figures."""

    market_cap: int | float | None = Field(default=None, description="The market cap of the ticker.")
    sector: str | None = Field(default=None, description="The sector the ticker belongs to.")
    industry: str | None = Field(default=None, description="The industry the ticker belongs to.")
    beta: float | None = Field(default=None, description="The beta of the ticker.")
    price: float | None = Field(default=None, description="The current price.")
    last_annual_dividend: float | None = Field(default=None, description="The last annual dividend amount paid.")
    volume: int | None = Field(default=None, description="The current trading volume.")
    exchange: str | None = Field(default=None, description="The exchange the asset trades on, as reported.")
    exchange_short_name: str | None = Field(default=None, description="The exchange short name (e.g. NASDAQ).")
    country: str | None = Field(default=None, description="The two-letter country code of the head office.")
    is_etf: bool | None = Field(default=None, description="Whether the ticker is an ETF.")
    is_fund: bool | None = Field(default=None, description="Whether the ticker is a fund.")
    is_actively_trading: bool | None = Field(default=None, description="Whether the ticker is actively trading.")


def _clean_row(row: dict[str, Any]) -> dict[str, Any]:
    """Read FMP's missing-value prints (``""`` / ``"NA"`` / ``"N/A"``) as null.

    A real ``0`` / ``False`` stays: only blank or placeholder text is missing.
    """
    return {
        key: (None if isinstance(value, str) and value.strip().upper() in _MISSING_MARKERS else value)
        for key, value in row.items()
    }


def _screener_row(row: dict[str, Any]) -> dict[str, Any]:
    """Pre-resolve the FMP keys onto the data fields so the cleaned values win."""
    out = _clean_row(row)
    return {
        "symbol": clean_text(out.get("symbol")),
        "name": clean_text(out.get("name") or out.get("companyName")),
        "market_cap": as_float(out.get("marketCap")),
        "sector": clean_text(out.get("sector")),
        "industry": clean_text(out.get("industry")),
        "beta": as_float(out.get("beta")),
        "price": as_float(out.get("price")),
        "last_annual_dividend": as_float(out.get("lastAnnualDividend")),
        "volume": as_int(out.get("volume")),
        "exchange": clean_text(out.get("exchange")),
        "exchange_short_name": clean_text(out.get("exchangeShortName")),
        "country": clean_text(out.get("country")),
        "is_etf": out.get("isEtf"),
        "is_fund": out.get("isFund"),
        "is_actively_trading": out.get("isActivelyTrading"),
    }


def _screener_params(query: ConvexvalueEquityScreenerQueryParams) -> dict[str, Any]:
    """The request body: only the set filters travel, mapped to the FMP names.

    Numeric and boolean filters are sent when explicitly given (a real ``0``
    or ``False`` is a filter); text filters must be non-blank.
    """
    params: dict[str, Any] = {}
    for attr, key in (
        ("mktcap_min", "marketCapMoreThan"),
        ("mktcap_max", "marketCapLowerThan"),
        ("price_min", "priceMoreThan"),
        ("price_max", "priceLowerThan"),
        ("beta_min", "betaMoreThan"),
        ("beta_max", "betaLowerThan"),
        ("volume_min", "volumeMoreThan"),
        ("volume_max", "volumeLowerThan"),
        ("dividend_min", "dividendMoreThan"),
        ("dividend_max", "dividendLowerThan"),
    ):
        value = getattr(query, attr)
        if value is not None:
            params[key] = value
    for attr in ("sector", "industry", "country", "exchange"):
        value = getattr(query, attr)
        if value:
            params[attr] = value
    for attr, key in (
        ("is_etf", "isEtf"),
        ("is_fund", "isFund"),
        ("is_actively_trading", "isActivelyTrading"),
    ):
        value = getattr(query, attr)
        if value is not None:
            params[key] = value
    if query.limit is not None:
        params["limit"] = query.limit
    return params


class ConvexvalueEquityScreenerFetcher(
    Fetcher[ConvexvalueEquityScreenerQueryParams, list[ConvexvalueEquityScreenerData]]
):
    """Screen equities through ConvexValue (FMP ``company-screener``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEquityScreenerQueryParams:
        return ConvexvalueEquityScreenerQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEquityScreenerQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            return await fetch_fmp_rows("company-screener", **_screener_params(query))

    @staticmethod
    def transform_data(
        query: ConvexvalueEquityScreenerQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEquityScreenerData]]:
        del kwargs
        records = [ConvexvalueEquityScreenerData.model_validate(_screener_row(row)) for row in data]
        # The limit is applied server-side; keep the upstream relevance order.
        return finalize_rows(records, limit=query.limit)


__all__ = [
    "SEARCH_PAGE_SIZE",
    "ConvexvalueEquityScreenerData",
    "ConvexvalueEquityScreenerFetcher",
    "ConvexvalueEquityScreenerQueryParams",
    "ConvexvalueEquitySearchData",
    "ConvexvalueEquitySearchFetcher",
    "ConvexvalueEquitySearchQueryParams",
]
