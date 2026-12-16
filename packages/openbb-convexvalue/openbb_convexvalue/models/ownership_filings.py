"""Ownership, 13F, insider, congressional and SEC-filing fetchers (FMP stable through CV).

Eight fetchers over the ``fmp/stable`` proxy, seven of them bound to official
OpenBB standard models and one CV-only:

| fetcher | standard model | FMP stable endpoint |
|---|---|---|
| ``ConvexvalueInstitutionalOwnershipFetcher`` | ``InstitutionalOwnership`` | ``symbol-positions-summary`` |
| ``ConvexvalueForm13FFetcher`` | ``Form13FHR`` | ``extract`` (+ ``dates``) |
| ``ConvexvalueInsiderTradingFetcher`` | ``InsiderTrading`` | ``insider-trading/{search,latest,statistics}`` |
| ``ConvexvalueGovernmentTradesFetcher`` | ``GovernmentTrades`` | ``senate``/``house`` ``-trades`` / ``-latest`` |
| ``ConvexvalueCompanyFilingsFetcher`` | ``CompanyFilings`` | ``sec-filings-search/{cik,symbol,form-type}`` / ``8k`` |
| ``ConvexvalueDiscoveryFilingsFetcher`` | ``DiscoveryFilings`` | ``sec-filings-financials`` / ``form-type`` |
| ``ConvexvalueEquityOwnershipFetcher`` | ``EquityOwnership`` | ``extract-analytics/holder`` |
| ``ConvexvalueOwnershipFilingsFetcher`` | CV-only | ``latest`` (+ ``dates``) |

Period selection follows the upstream's own contract: the stock-keyed
``symbol-positions-summary`` / ``extract-analytics/holder`` endpoints require
a **complete** ``year`` + ``quarter`` (a half-specified period is a parameter
error) and both-missing resolves to the most recent ended UTC quarter — the
``dates`` directory is CIK-keyed and cannot resolve a symbol query. The
CIK-keyed ``extract`` endpoint resolves any missing part (both missing, a lone
year or a lone quarter) through the institution's ``dates`` directory; the
first entry of that directory is the institution's latest filing period.
Without a period, the ``latest`` feed (``institutional-ownership/latest``,
``insider-trading/latest``, ``senate-latest`` / ``house-latest``,
``sec-filings-8k``) is read instead.

Shared boundaries (the package-wide contract): FMP answering an empty list is
a legitimate empty success (``result=[]``); an error payload or a malformed
(non-list) body raises :class:`ConvexValueError`. Missing values read as
``None`` while real ``0`` / ``False`` survive. Symbols travel through
:func:`to_fmp_symbol` (``BRK.B`` -> ``BRK-B``). Upstream percentages are
points; the models document normalized fractions, so ``66.49`` becomes
``0.6649`` — ``0`` stays ``0.0``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date as dateType
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from dateutil import parser as dateutil_parser
from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from openbb_core.provider.standard_models.company_filings import (
    CompanyFilingsData,
    CompanyFilingsQueryParams,
)
from openbb_core.provider.standard_models.discovery_filings import (
    DiscoveryFilingsData,
    DiscoveryFilingsQueryParams,
)
from openbb_core.provider.standard_models.equity_ownership import (
    EquityOwnershipData,
    EquityOwnershipQueryParams,
)
from openbb_core.provider.standard_models.form_13FHR import Form13FHRData, Form13FHRQueryParams
from openbb_core.provider.standard_models.government_trades import (
    GovernmentTradesData,
    GovernmentTradesQueryParams,
)
from openbb_core.provider.standard_models.insider_trading import InsiderTradingData, InsiderTradingQueryParams
from openbb_core.provider.standard_models.institutional_ownership import (
    InstitutionalOwnershipData,
    InstitutionalOwnershipQueryParams,
)
from pydantic import Field, field_validator, model_validator

from ..errors import ConvexValueError
from ..fmp import (
    SOURCE_NAME,
    as_date,
    clean_text,
    fetch_fmp_rows,
    finalize_rows,
    to_fmp_symbol,
)
from ..transport import command_scope
from ..window import utc_today
from .strict_text import strict_str_validator, strict_upper_symbol_validator

#: Largest page one automatic paging chain reads before treating the feed as exhausted.
MAX_AUTO_PAGES = 100

#: Request size of the paged feeds (the endpoints' own page cap is 1000; FMP
#: answers up to the requested number of rows per page).
TRADES_PAGE_SIZE = 100
LATEST_TRADES_PAGE_SIZE = 250
ENTITY_PAGE_SIZE = 100
SEC_PAGE_SIZE = 200
EXTRACT_PAGE_SIZE = 30
HOLDERS_PAGE_SIZE = 100

#: Default window (days) of the filings reads: the near-past ending today,
#: so no query pulls the endpoint's whole archive.
FILINGS_DEFAULT_DAYS = 90

#: Largest acceptance-day span (``end - start``) the market-wide discovery feed
#: may read. The endpoint pages its whole archive, so a wider window would
#: pull years of filings page by page; it is rejected before any request.
DISCOVERY_MAX_WINDOW_DAYS = 90

_MISSING_MARKERS = frozenset({"", "NA", "N/A", "-", "--"})

_ABSENT_TOKENS = frozenset({None, ""})


def _is_missing(value: Any) -> bool:
    """True when a raw upstream value is an absence (``None`` or a blank /
    placeholder text). A real ``0`` / ``False`` is a value."""
    if value is None:
        return True
    return isinstance(value, str) and value.strip().upper() in _MISSING_MARKERS


def _percent(value: Any) -> float | None:
    """Upstream percentage points -> the model's normalized fraction.

    ``66.49`` becomes ``0.6649``; ``0`` stays ``0.0``; a missing marker is
    ``None``; a value that will not parse (garbage text, a container) raises —
    the row is malformed rather than silently nulled.
    """
    if _is_missing(value):
        return None
    if isinstance(value, bool):
        raise ValueError(f"percentage is a bool: {value!r}")
    return float(value) / 100.0


def _require_number(value: Any) -> float:
    """The raw value of a numeric field: a number (or numeric text), never a
    container or a bool. ``ValueError`` marks the row malformed."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"number expected, got {type(value).__name__}: {value!r}")
    return float(value)


def _strict_period(row: dict[str, Any]) -> tuple[int, int] | None:
    """The ``(year, quarter)`` a ``dates`` directory entry names, or ``None``.

    Strict integers only (a bool, a float, a numeric string or a blank is
    a malformed entry), the year positive and the quarter 1-4.
    """
    year, quarter = row.get("year"), row.get("quarter")
    if isinstance(year, bool) or isinstance(quarter, bool):
        return None
    if not isinstance(year, int) or not isinstance(quarter, int):
        return None
    if year < 1 or quarter not in (1, 2, 3, 4):
        return None
    return year, quarter


def latest_ended_quarter(now: datetime | None = None) -> tuple[int, int]:
    """The most recent UTC calendar quarter that has ended (2026-11-30 -> 2026 Q3)."""
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    year, quarter = current.year, (current.month - 1) // 3 + 1
    if current.month in (1, 2, 3):
        return year - 1, 4
    return year, quarter - 1


def _accept_stamp(value: Any) -> datetime | None:
    """A filing acceptance stamp as an aware UTC datetime; a date-only print
    carries no instant and reads ``None``. A value that will not parse raises:
    the row is malformed rather than silently nulled."""
    if value in _ABSENT_TOKENS:
        return None
    text = str(value).strip()
    try:
        parsed = dateutil_parser.isoparse(text)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"acceptance stamp does not parse: {value!r}") from exc
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _sort_with_none_last(rows: list[Any], key: Callable[[Any], Any], *, reverse: bool) -> list[Any]:
    """Stable sort of already-built records; records whose key is ``None`` go last."""
    valued = [row for row in rows if key(row) is not None]
    unvalued = [row for row in rows if key(row) is None]
    valued.sort(key=key, reverse=reverse)
    return valued + unvalued


def _clean_missing(row: dict[str, Any]) -> dict[str, Any]:
    """Read FMP's missing-value prints (``""`` / ``"NA"`` / ``"N/A"``) as null;
    a real ``0`` / ``False`` stays."""
    return {
        key: (None if isinstance(value, str) and value.strip().upper() in _MISSING_MARKERS else value)
        for key, value in row.items()
    }


def _keep_normalized(
    rows: list[dict[str, Any]],
    transform: Callable[[dict[str, Any]], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Normalize every row of a page through *transform*; a row whose values
    will not normalize (a container under a numeric key, an unparseable date)
    is malformed and is dropped — like the package's other per-row boundaries
    — while a clean page's rows pass through unchanged."""
    kept: list[dict[str, Any]] = []
    for row in rows:
        try:
            kept.append(transform(row))
        except (ValueError, TypeError):
            continue
    return kept


# --------------------------------------------------------------------------- #
# 1. institutional ownership (FMP symbol-positions-summary)
# --------------------------------------------------------------------------- #


class ConvexvalueInstitutionalOwnershipQueryParams(InstitutionalOwnershipQueryParams):
    """Institutional ownership totals query (FMP ``symbol-positions-summary``)."""

    to_upper = strict_upper_symbol_validator()

    year: int | None = Field(
        default=None,
        ge=1993,
        description="Calendar year of the 13F period. Give quarter too; both omitted = the latest ended UTC quarter. "
        "A lone year or quarter is a parameter error (the upstream requires a complete period).",
    )
    quarter: int | None = Field(
        default=None, ge=1, le=4, description="Calendar quarter of the 13F period, 1-4. Give year too."
    )

    @model_validator(mode="after")
    def _complete_period(self) -> ConvexvalueInstitutionalOwnershipQueryParams:
        if (self.year is None) != (self.quarter is None):
            raise ValueError("year and quarter must be given together")
        return self


class ConvexvalueInstitutionalOwnershipData(InstitutionalOwnershipData):
    """Per-stock institutional ownership totals for one 13F period."""

    __alias_dict__ = {
        "number_of_13f_shares": "numberOf13Fshares",
        "last_number_of_13f_shares": "lastNumberOf13Fshares",
        "number_of_13f_shares_change": "numberOf13FsharesChange",
        "ownership_percent": "ownershipPercent",
        "last_ownership_percent": "lastOwnershipPercent",
        "ownership_percent_change": "changeInOwnershipPercentage",
    }

    date: dateType | None = Field(default=None, description="End of the 13F reporting period.")
    cik: str | None = Field(default=None, coerce_numbers_to_str=True)
    investors_holding: int | None = Field(default=None)
    last_investors_holding: int | None = Field(default=None)
    investors_holding_change: int | None = Field(default=None)
    number_of_13f_shares: int | float | None = Field(default=None)
    last_number_of_13f_shares: int | float | None = Field(default=None)
    number_of_13f_shares_change: int | float | None = Field(default=None)
    total_invested: int | float | None = Field(default=None)
    last_total_invested: int | float | None = Field(default=None)
    total_invested_change: int | float | None = Field(default=None)
    ownership_percent: float | None = Field(
        default=None, description="Institutional ownership as a normalized fraction (0.66 = 66%)."
    )
    last_ownership_percent: float | None = Field(default=None)
    ownership_percent_change: float | None = Field(default=None)
    new_positions: int | None = Field(default=None)
    last_new_positions: int | None = Field(default=None)
    new_positions_change: int | None = Field(default=None)
    increased_positions: int | None = Field(default=None)
    last_increased_positions: int | None = Field(default=None)
    increased_positions_change: int | None = Field(default=None)
    closed_positions: int | None = Field(default=None)
    last_closed_positions: int | None = Field(default=None)
    closed_positions_change: int | None = Field(default=None)
    reduced_positions: int | None = Field(default=None)
    last_reduced_positions: int | None = Field(default=None)
    reduced_positions_change: int | None = Field(default=None)
    total_calls: int | None = Field(default=None)
    last_total_calls: int | None = Field(default=None)
    total_calls_change: int | None = Field(default=None)
    total_puts: int | None = Field(default=None)
    last_total_puts: int | None = Field(default=None)
    total_puts_change: int | None = Field(default=None)
    put_call_ratio: float | None = Field(default=None)
    last_put_call_ratio: float | None = Field(default=None)
    put_call_ratio_change: float | None = Field(default=None)
    ownership_points_change: float | None = Field(
        default=None,
        description="Absolute ownership change over the period in percentage points "
        "(upstream ``changeInOwnership``; distinct from ``ownership_percent_change``, the relative change).",
    )

    @field_validator(
        "ownership_percent", "last_ownership_percent", "ownership_percent_change", mode="before", check_fields=False
    )
    @classmethod
    def _normalize_percent(cls, value: Any) -> Any:
        return _percent(value)


def _positions_row(row: dict[str, Any]) -> dict[str, Any]:
    """Map the summary row onto the model's validation aliases.

    The upstream prints ``ownership`` where the model validates
    ``ownershipPercent`` (``lastOwnership`` / ``changeInOwnership`` likewise)
    and ``numberOf13Fshares`` with a lower-case F the auto-camel alias misses;
    every group is type-checked here so a list or object under a numeric key
    is a malformed row, never a silent ``None``.
    """
    out = _clean_missing(row)
    groups: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("ownershipPercent", ("ownership",)),
        ("lastOwnershipPercent", ("lastOwnership",)),
        ("changeInOwnershipPercentage", ()),
        ("changeInOwnership", ("ownershipPointsChange",)),
        ("numberOf13Fshares", ()),
        ("lastNumberOf13Fshares", ()),
        ("numberOf13FsharesChange", ()),
    )
    for target, extras in groups:
        keys = (target, *extras)
        values = [out.pop(key) for key in keys if key in out]
        kept = [_require_number(value) for value in values if not _is_missing(value)]
        if len({type(value) for value in kept}) > 1 or any(value != kept[0] for value in kept[1:]):
            raise ValueError(f"conflicting values for {target}: {values}")
        if kept:
            out[target] = kept[0]
    # the points-change group's upstream name (``changeInOwnership``) differs from the
    # model's validation alias (``ownershipPointsChange``): rename the surviving value
    if "changeInOwnership" in out:
        out["ownershipPointsChange"] = out.pop("changeInOwnership")
    return out


class ConvexvalueInstitutionalOwnershipFetcher(
    Fetcher[ConvexvalueInstitutionalOwnershipQueryParams, list[ConvexvalueInstitutionalOwnershipData]]
):
    """Fetch per-stock institutional ownership totals through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueInstitutionalOwnershipQueryParams:
        return ConvexvalueInstitutionalOwnershipQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueInstitutionalOwnershipQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        year, quarter = (query.year, query.quarter) if query.year is not None else latest_ended_quarter()
        symbol = to_fmp_symbol(query.symbol)
        with command_scope(credentials):
            rows = await fetch_fmp_rows(
                "institutional-ownership/symbol-positions-summary",
                symbol=symbol,
                year=year,
                quarter=quarter,
            )
        return _keep_normalized(rows, _positions_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueInstitutionalOwnershipQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueInstitutionalOwnershipData]]:
        del kwargs
        records = [ConvexvalueInstitutionalOwnershipData.model_validate(row) for row in data]
        return finalize_rows(
            records,
            sort_key=lambda record: record.date,
            source=SOURCE_NAME,
            period=(query.year, query.quarter),
        )


# --------------------------------------------------------------------------- #
# 2. form 13F-HR (FMP institutional-ownership/extract)
# --------------------------------------------------------------------------- #


class ConvexvalueForm13FQueryParams(Form13FHRQueryParams):
    """One institution's 13F-HR holdings query (FMP ``extract``).

    The institution names ``symbol`` (ticker) or ``cik``. Without a period the
    CIK's ``institutional-ownership/dates`` directory picks its latest filing
    period; a complete ``date`` / ``year`` + ``quarter`` is used as given.
    """

    symbol: str | None = Field(default=None, description="Institution ticker. One of symbol / cik is required.")
    cik: str | None = Field(default=None, description="Institution CIK (leading zeros kept).")
    year: int | None = Field(
        default=None,
        ge=1993,
        description="Calendar year of the reporting period. With quarter: the period as given. Alone or with "
        "quarter alone: resolved through the institution's dates directory (its latest match).",
    )
    quarter: int | None = Field(default=None, ge=1, le=4, description="Calendar quarter of the reporting period, 1-4.")
    limit: int | None = Field(default=None, ge=1, description="Max holdings to return; default is all.")

    # Strict str-only CIK: a bare CLI int must be quoted, not stringified
    # (a CIK's leading zeros would be lost) — see ``strict_text``.
    _strict_cik = strict_str_validator("cik", blank_message="cik must be a non-blank CIK (leading zeros kept)")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Override the standard model's ``str(v).upper()`` coercion (which
        would stringify ``None`` into ``'NONE'``): a non-string (the CLI's
        typed bare token) is a parameter error with the pure-digit quoting
        hint, a blank string is absent and a ticker upper-cases."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a ticker string, got "
                f"{type(value).__name__}: {value!r}. On the CLI, quote pure digits like "
                "--symbol '\"123456\"' (or pass it through --batch)"
            )
        text = value.strip().upper()
        return text or None

    @model_validator(mode="after")
    def _validate_selection(self) -> ConvexvalueForm13FQueryParams:
        if not self.symbol and not self.cik:
            raise ValueError("one of symbol or cik is required")
        if self.symbol and self.cik:
            raise ValueError("symbol and cik are mutually exclusive")
        if self.date is not None and (self.year is not None or self.quarter is not None):
            raise ValueError("date and year/quarter are mutually exclusive")
        if self.cik is None and (self.year is not None) != (self.quarter is not None):
            # A lone year / quarter keys the CIK's dates directory; a ticker has no directory.
            raise ValueError("year and quarter must be given together")
        return self


class ConvexvalueForm13FData(Form13FHRData):
    """One holding of one 13F-HR filing, as the CV extract row prints it."""

    __alias_dict__ = {
        "period_ending": "date",
        "issuer": "nameOfIssuer",
        "cusip": "securityCusip",
        "asset_class": "titleOfClass",
        "principal_amount": "shares",
        "security_type": "sharesType",
        "option_type": "putCallShare",
    }

    # the official required set (period, issuer, CUSIP, asset class, shares, value) stays required
    symbol: str | None = Field(default=None)
    filing_date: dateType | None = Field(default=None)
    accepted_date: datetime | None = Field(default=None, description="Filing acceptance instant (UTC).")
    filing_url: str | None = Field(default=None, description="Filing index page.")
    document_url: str | None = Field(default=None, description="Main document.")
    institution_cik: str | None = Field(default=None, coerce_numbers_to_str=True)
    institution_name: str | None = Field(default=None)

    @field_validator("accepted_date", mode="before", check_fields=False)
    @classmethod
    def _keep_instant(cls, value: Any) -> Any:
        return _accept_stamp(value)


def _form13f_row(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize one extract row onto the model's validation aliases.

    The upstream names the institution ``cik`` / ``name`` where the model
    reads ``institutionCik`` / ``institutionName``, its index page ``link``
    where the model reads ``filingUrl`` and its main document ``finalLink``
    where the model reads ``documentUrl``; the consumed raw keys are removed
    so no alias survives as an unvalidated extra. ``sharesType`` upper-cases
    for the model's literal; a CIK becomes its text spelling so both
    spellings validate to the same value. A malformed type (a list under a
    numeric key, a container CIK) raises: the row is malformed.
    """
    out = _clean_missing(row)
    for key in ("cik", "institution_cik", "institutionCik"):
        value = out.get(key)
        if isinstance(value, (list, dict, bool)):
            raise ValueError(f"{key} is not an id: {value!r}")
        if value not in _ABSENT_TOKENS:
            out["institutionCik"] = str(value)
    out.pop("cik", None)
    if out.get("institutionName") in _ABSENT_TOKENS and out.get("name") not in _ABSENT_TOKENS:
        out["institutionName"] = out["name"]
    out.pop("name", None)
    if out.get("filingUrl") in _ABSENT_TOKENS and out.get("link") not in _ABSENT_TOKENS:
        out["filingUrl"] = out["link"]
    out.pop("link", None)
    if out.get("documentUrl") in _ABSENT_TOKENS and out.get("finalLink") not in _ABSENT_TOKENS:
        out["documentUrl"] = out["finalLink"]
    out.pop("finalLink", None)
    shares_type = out.get("sharesType")
    if isinstance(shares_type, str) and shares_type.strip():
        out["sharesType"] = shares_type.strip().upper()
    if out.get("securityType") in _ABSENT_TOKENS and shares_type not in _ABSENT_TOKENS:
        out["securityType"] = out["sharesType"]
    out.pop("sharesType", None)
    put_call = out.get("putCallShare")
    if put_call not in _ABSENT_TOKENS:
        out["optionType"] = str(put_call).strip().lower()
    return out


class ConvexvalueForm13FFetcher(Fetcher[ConvexvalueForm13FQueryParams, list[ConvexvalueForm13FData]]):
    """Fetch one institution's 13F-HR holdings through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueForm13FQueryParams:
        return ConvexvalueForm13FQueryParams(**params)

    @staticmethod
    async def _resolve_period(
        query: ConvexvalueForm13FQueryParams,
    ) -> tuple[int, int]:
        """The reporting period to read: as given, or the CIK's ``dates``
        directory's latest match along the given dimension(s) (a lone year
        keeps its quarters, a lone quarter its years, none takes the
        institution's latest filed period)."""
        if query.year is not None and query.quarter is not None:
            return query.year, query.quarter
        cik = query.cik or query.symbol
        directory = await fetch_fmp_rows("institutional-ownership/dates", cik=cik)
        periods = [period for row in directory if (period := _strict_period(row)) is not None]
        periods = [
            period
            for period in periods
            if (query.year is None or period[0] == query.year) and (query.quarter is None or period[1] == query.quarter)
        ]
        if not periods:
            raise ConvexValueError(f"institutional-ownership/dates returned no filing period for CIK {cik}")
        return max(periods)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueForm13FQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            year, quarter = await ConvexvalueForm13FFetcher._resolve_period(query)
            identifier = {"cik": query.cik} if query.cik else {"cik": query.symbol}
            rows = await fetch_fmp_rows(
                "institutional-ownership/extract",
                **identifier,
                year=year,
                quarter=quarter,
                page=0,
                limit=EXTRACT_PAGE_SIZE,
            )
        return _keep_normalized(rows, _form13f_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueForm13FQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueForm13FData]]:
        del kwargs
        records = [ConvexvalueForm13FData.model_validate(row) for row in data]
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.value, source=SOURCE_NAME)


# --------------------------------------------------------------------------- #
# 3. insider trading (FMP insider-trading/search | insider-trading/latest)
# --------------------------------------------------------------------------- #


class ConvexvalueInsiderTradingQueryParams(InsiderTradingQueryParams):
    """Insider trading query (FMP ``insider-trading/search`` / ``latest`` / ``statistics``)."""

    symbol: str | None = Field(default=None, description="Ticker; omitted reads the cross-market latest feed.")
    transaction_type: str | None = Field(
        default=None,
        description="FMP transaction code filter, e.g. P-Purchase, S-Sale, G-Gift "
        "(passed to the search endpoint when a symbol is given).",
    )
    reporting_cik: str | None = Field(
        default=None, description="Reporting individual's CIK (search endpoint; leading zeros kept)."
    )
    statistics: bool = Field(
        default=False,
        description="When true, return quarterly insider-trading summary statistics (insider-trading/statistics) "
        "for the given symbol.",
    )
    page: int | None = Field(default=None, ge=0, description="Raw upstream page number (0-based).")
    limit: int | None = Field(default=None, ge=1, description="Max trades to return; default is all read.")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Override the standard model's ``to_upper`` (which calls ``v.upper()``
        and would crash ``None.upper()`` on the optional latest-feed read):
        a strict str-only check runs first — a non-string (the CLI's typed bare
        token) is a parameter error with the pure-digit quoting hint, a blank
        string is a parameter error and a ticker upper-cases."""
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a ticker string, got "
                f"{type(value).__name__}: {value!r}. On the CLI, quote pure digits like "
                "--symbol '\"123456\"' (or pass it through --batch)"
            )
        text = value.strip().upper()
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text

    @model_validator(mode="after")
    def _validate(self) -> ConvexvalueInsiderTradingQueryParams:
        if self.page is not None and self.page < 0:
            raise ValueError("page must be >= 0")
        if self.statistics:
            if not self.symbol:
                raise ValueError("symbol is required when statistics=True")
            # The statistics endpoint keys on the symbol alone: the search
            # filters would be silently ignored upstream, so they are rejected.
            excluded = [
                name for name in ("transaction_type", "reporting_cik", "page") if getattr(self, name) is not None
            ]
            if excluded:
                raise ValueError(f"the statistics read takes no {', '.join(excluded)} filter(s)")
        return self


class ConvexvalueInsiderTradingData(InsiderTradingData):
    """One insider trade row (the statistics fields ride along unused)."""

    __alias_dict__ = {
        "owner_cik": "reportingCik",
        "owner_name": "reportingName",
        "owner_title": "typeOfOwner",
        "ownership_type": "directOrIndirect",
        "security_type": "securityName",
        "transaction_price": "price",
        "acquisition_or_disposition": "acquisitionOrDisposition",
        "filing_url": "url",
        "transactions_ratio": "acquiredDisposedRatio",
        "company_cik": "companyCik",
    }

    form_type: str | None = Field(default=None)
    year: int | None = Field(default=None, description="Calendar year (statistics rows).")
    quarter: int | None = Field(default=None, ge=1, le=4, description="Calendar quarter (statistics rows).")
    acquired_transactions: int | None = Field(default=None)
    disposed_transactions: int | None = Field(default=None)
    transactions_ratio: float | None = Field(default=None)
    total_acquired: int | float | None = Field(default=None)
    total_disposed: int | float | None = Field(default=None)
    average_acquired: float | None = Field(default=None)
    average_disposed: float | None = Field(default=None)
    total_purchases: int | None = Field(default=None)
    total_sales: int | None = Field(default=None)


def _insider_row(row: dict[str, Any]) -> dict[str, Any]:
    """Map the ``link`` alternate onto the standard ``filing_url`` alias and
    normalize the CIK spellings (text; leading zeros preserved)."""
    out = _clean_missing(row)
    if out.get("url") is None and out.get("link") is not None:
        out["url"] = out["link"]
    if out.get("companyCik") is None and out.get("cik") is not None:
        value = out["cik"]
        out["companyCik"] = value if isinstance(value, str) else str(value)
    return out


class ConvexvalueInsiderTradingFetcher(
    Fetcher[ConvexvalueInsiderTradingQueryParams, list[ConvexvalueInsiderTradingData]]
):
    """Fetch insider trades through ConvexValue (search with a selector, latest without)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueInsiderTradingQueryParams:
        return ConvexvalueInsiderTradingQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueInsiderTradingQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        rows: list[dict[str, Any]] = []
        with command_scope(credentials):
            if query.statistics:
                batch = await fetch_fmp_rows("insider-trading/statistics", symbol=to_fmp_symbol(query.symbol or ""))
                return _keep_normalized(batch, _insider_row)
            if query.symbol or query.reporting_cik:
                endpoint = "insider-trading/search"
                fixed: dict[str, Any] = {}
                if query.symbol:
                    fixed["symbol"] = to_fmp_symbol(query.symbol)
                if query.reporting_cik:
                    fixed["reportingCik"] = query.reporting_cik
                if query.transaction_type:
                    fixed["transactionType"] = query.transaction_type
            else:
                endpoint = "insider-trading/latest"
                fixed = {}
            need = query.limit
            for page in range(query.page if query.page is not None else 0, MAX_AUTO_PAGES + 1):
                batch = await fetch_fmp_rows(endpoint, **fixed, page=page, limit=ENTITY_PAGE_SIZE)
                rows.extend(_keep_normalized(batch, _insider_row))
                if need is not None and len(rows) >= need:
                    break
                if len(batch) < ENTITY_PAGE_SIZE:
                    break
        return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueInsiderTradingQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueInsiderTradingData]]:
        del kwargs
        records = [ConvexvalueInsiderTradingData.model_validate(row) for row in data]
        if query.statistics:
            ordered = _sort_with_none_last(
                records,
                lambda record: (
                    (record.year, record.quarter) if record.year is not None and record.quarter is not None else None
                ),
                reverse=True,
            )
            endpoint = "insider-trading/statistics"
            page_meta = None
        else:
            ordered = _sort_with_none_last(records, lambda record: record.filing_date, reverse=True)
            endpoint = "insider-trading/search" if (query.symbol or query.reporting_cik) else "insider-trading/latest"
            page_meta = query.page
        limited = ordered[: query.limit] if query.limit is not None else ordered
        metadata = {
            "source": SOURCE_NAME,
            "endpoint": endpoint,
            "page": page_meta,
            "returned": len(limited),
            "total": len(ordered),
            "truncated": len(limited) < len(ordered),
        }
        return AnnotatedResult(result=limited, metadata=metadata)


# --------------------------------------------------------------------------- #
# 4. government trades (FMP senate/house trades & latest)
# --------------------------------------------------------------------------- #


class ConvexvalueGovernmentTradesQueryParams(GovernmentTradesQueryParams):
    """Congressional trades query (FMP ``*-trades`` with a symbol, ``*-latest`` without)."""

    chamber: Literal["house", "senate", "all"] = Field(default="all", description="Government chamber.")
    limit: int | None = Field(default=None, ge=1, description="Max trades to return; default is all read.")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _blank_symbol_is_absent(cls, value: Any) -> Any:
        """The optional symbol: ``None`` reads both chambers' latest feeds, a
        blank string is absent, and a non-string (the CLI's typed bare token)
        is a parameter error — never a silent ``str(value)``."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a ticker string, got "
                f"{type(value).__name__}: {value!r}. On the CLI, quote pure digits like "
                "--symbol '\"123456\"' (or pass it through --batch)"
            )
        text = value.strip().upper()
        return text or None


class ConvexvalueGovernmentTradesData(GovernmentTradesData):
    """Congressional trade row (the disclosure record's fields as extensions)."""

    __alias_dict__ = {
        "date": "transactionDate",
        "transaction_date": "transactionDate",
        "representative": "office",
        "capital_gains_over_200_usd": "capitalGainsOver200USD",
        "senate_id": "senateID",
        "asset_description": "assetDescription",
        "transaction_type": "type",
    }

    date: dateType | None = Field(default=None, description="Transaction day (the standard model key).")
    transaction_date: dateType | None = Field(default=None)
    first_name: str | None = Field(default=None)
    office: str | None = Field(default=None)
    district: str | None = Field(default=None)
    owner: str | None = Field(default=None)
    asset_description: str | None = Field(default=None)
    asset_type: str | None = Field(default=None)
    transaction_type: str | None = Field(default=None)
    amount: str | None = Field(default=None, description="Disclosed amount range.")
    capital_gains_over_200_usd: bool | None = Field(default=None)
    disclosure_date: dateType | None = Field(default=None)
    link: str | None = Field(default=None, description="Source disclosure URL.")
    senate_id: str | None = Field(default=None)
    comment: str | None = Field(default=None)
    chamber: str | None = Field(default=None, description="senate or house (the stream the row came from).")


def _trade_row(row: dict[str, Any], chamber: str) -> dict[str, Any]:
    """One upstream trade row: map the acronym keys the auto-camel generator
    cannot reach (``senateID``, ``capitalGainsOver200USD``, ``type``), stamp
    the chamber and name the standard fields. The transaction day fills both
    standard ``date`` and ``transaction_date`` (one fact, two fields)."""
    out = _clean_missing(row)
    out["chamber"] = chamber
    out["date"] = out["transactionDate"] = out.get("transactionDate")
    out["type"] = out.get("type") or out.get("transaction_type")
    out["office"] = out.get("office") or out.get("lastName")
    out["senateID"] = out.get("senateID") or out.get("senate_id") or out.get("id")
    return out


class ConvexvalueGovernmentTradesFetcher(
    Fetcher[ConvexvalueGovernmentTradesQueryParams, list[ConvexvalueGovernmentTradesData]]
):
    """Fetch congressional trades through ConvexValue (per-chamber feeds merged)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueGovernmentTradesQueryParams:
        return ConvexvalueGovernmentTradesQueryParams(**params)

    @staticmethod
    async def _read_chamber(
        query: ConvexvalueGovernmentTradesQueryParams,
        chamber: str,
    ) -> list[dict[str, Any]]:
        """One chamber's feed, paged to its short page (or the need), every
        row stamped with its chamber."""
        symbol = to_fmp_symbol(query.symbol) if query.symbol else None
        endpoint = f"{chamber}-trades" if symbol else f"{chamber}-latest"
        size = TRADES_PAGE_SIZE if symbol else LATEST_TRADES_PAGE_SIZE
        fixed: dict[str, Any] = {"symbol": symbol} if symbol else {}
        need = query.limit
        rows: list[dict[str, Any]] = []
        for page in range(MAX_AUTO_PAGES + 1):
            batch = await fetch_fmp_rows(endpoint, **fixed, page=page, limit=size)
            rows.extend(_keep_normalized(batch, lambda raw: _trade_row(raw, chamber)))
            if need is not None and len(rows) >= need:
                break
            if len(batch) < size:
                break
        return rows

    @staticmethod
    async def aextract_data(
        query: ConvexvalueGovernmentTradesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        chambers = {"senate": ("senate",), "house": ("house",), "all": ("senate", "house")}[query.chamber]
        rows: list[dict[str, Any]] = []
        seen: set[tuple[Any, ...]] = set()
        with command_scope(credentials):
            for chamber in chambers:
                for row in await ConvexvalueGovernmentTradesFetcher._read_chamber(query, chamber):
                    key = (
                        row.get("senateID"),
                        row.get("chamber"),
                        row.get("symbol"),
                        row.get("transactionDate"),
                        row.get("type"),
                        row.get("link"),
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    rows.append(row)
        return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueGovernmentTradesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueGovernmentTradesData]]:
        del kwargs
        records = [ConvexvalueGovernmentTradesData.model_validate(row) for row in data]
        ordered = _sort_with_none_last(records, lambda record: record.date, reverse=True)
        limited = ordered[: query.limit] if query.limit is not None else ordered
        metadata = {
            "source": SOURCE_NAME,
            "chambers": list(query.chamber.split()) or ["all"],
            "chamber": query.chamber,
            "returned": len(limited),
            "total": len(ordered),
            "truncated": len(limited) < len(ordered),
        }
        return AnnotatedResult(result=limited, metadata=metadata)


# --------------------------------------------------------------------------- #
# 5. company filings (FMP sec-filings-*)
# --------------------------------------------------------------------------- #


class ConvexvalueCompanyFilingsQueryParams(CompanyFilingsQueryParams):
    """SEC filings query (FMP ``sec-filings-search/cik`` / ``symbol`` with an entity selector,
    the market feeds without: ``form-type`` / ``8k``)."""

    cik: str | None = Field(
        default=None,
        description="SEC CIK (leading zeros kept). Overrides symbol and reads sec-filings-search/cik.",
    )
    form_type: str | None = Field(
        default=None,
        description="SEC form type. With symbol or cik: the entity endpoint is queried as given. "
        "Without symbol/cik: selects sec-filings-search/form-type.",
    )
    start_date: dateType | None = Field(
        default=None,
        description=f"Window start (YYYY-MM-DD, inclusive) on the acceptance day. Default: the last "
        f"{FILINGS_DEFAULT_DAYS} days ending end_date (or today).",
    )
    end_date: dateType | None = Field(
        default=None, description="Window end (YYYY-MM-DD, inclusive) on the acceptance day."
    )
    limit: int | None = Field(default=None, ge=1, description="Max filings to return; default is all read.")

    # Strict str-only identifiers (see ``strict_text``): the standard model's
    # ``to_upper`` would otherwise crash a bare CLI int with a raw AttributeError.
    _strict_cik = strict_str_validator("cik", blank_message="cik must be a non-blank CIK (leading zeros kept)")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Override the standard model's ``to_upper`` behind a strict str-only
        check: a non-string (the CLI's typed bare token) is a parameter error,
        a blank string is absent and a ticker upper-cases."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a ticker string, got "
                f"{type(value).__name__}: {value!r}. On the CLI, quote pure digits like "
                "--symbol '\"123456\"' (or pass it through --batch)"
            )
        text = value.strip().upper()
        return text or None

    @model_validator(mode="after")
    def _validate_window(self) -> ConvexvalueCompanyFilingsQueryParams:
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            raise ValueError(f"start_date {self.start_date.isoformat()} is after end_date {self.end_date.isoformat()}")
        return self


class ConvexvalueCompanyFilingsData(CompanyFilingsData):
    """One SEC filing row."""

    __alias_dict__ = {
        "filing_date": "filingDate",
        "report_type": "formType",
        "report_url": "finalLink",
    }

    accepted_date: dateType | None = Field(
        default=None, description="Acceptance day (the UTC day of the acceptance instant when a time is printed)."
    )
    accepted_at: datetime | None = Field(
        default=None,
        description="Full acceptance instant (UTC); null when the upstream prints a date only "
        "(an offset-free stamp reads as UTC).",
    )
    cik: str | None = Field(default=None, coerce_numbers_to_str=True)
    symbol: str | None = Field(default=None)
    link: str | None = Field(default=None, description="Filing index page.")
    has_financials: bool | None = Field(default=None)

    @field_validator("accepted_at", mode="before", check_fields=False)
    @classmethod
    def _keep_instant(cls, value: Any) -> Any:
        return _accept_stamp(value)


def _filings_endpoint(query: ConvexvalueCompanyFilingsQueryParams) -> tuple[str, dict[str, Any], bool]:
    """``(endpoint, fixed params, is_entity)`` of the selected route."""
    if query.cik:
        return "sec-filings-search/cik", {"cik": query.cik}, True
    if query.symbol:
        return "sec-filings-search/symbol", {"symbol": to_fmp_symbol(query.symbol)}, True
    if query.form_type:
        return "sec-filings-search/form-type", {"formType": query.form_type}, False
    return "sec-filings-8k", {}, False


def _filing_window(
    query: CompanyFilingsQueryParams | DiscoveryFilingsQueryParams,
) -> tuple[dateType, dateType]:
    """The closed acceptance-day window: as given, or the default
    ``FILINGS_DEFAULT_DAYS`` days ending end_date (or today)."""
    end = query.end_date or utc_today()
    start = query.start_date or (end - timedelta(days=FILINGS_DEFAULT_DAYS - 1))
    return start, end


def _sec_row(row: dict[str, Any]) -> dict[str, Any]:
    """One SEC filings row: derive the acceptance day/instant the model reads,
    the filing calendar day and the index link."""
    out = _clean_missing(row)
    accepted = out.get("acceptedDate")
    accepted_day = as_date(accepted)
    out["acceptedDate"] = accepted_day.isoformat() if accepted_day is not None else None
    out["accepted_at"] = _accept_stamp(accepted)
    out["accepted_day"] = accepted_day
    out["filingDate"] = as_date(out.get("filingDate"))
    out["link"] = clean_text(out.get("link"))
    return out


class ConvexvalueCompanyFilingsFetcher(
    Fetcher[ConvexvalueCompanyFilingsQueryParams, list[ConvexvalueCompanyFilingsData]]
):
    """Fetch SEC filings through ConvexValue (symbol feed, or the market feeds)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueCompanyFilingsQueryParams:
        return ConvexvalueCompanyFilingsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueCompanyFilingsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        endpoint, fixed, is_entity = _filings_endpoint(query)
        start, end = _filing_window(query)
        size = ENTITY_PAGE_SIZE if is_entity else SEC_PAGE_SIZE
        rows: list[dict[str, Any]] = []
        with command_scope(credentials):
            need = query.limit
            for page in range(MAX_AUTO_PAGES + 1):
                batch = await fetch_fmp_rows(
                    endpoint,
                    **fixed,
                    **{"from": start.isoformat(), "to": end.isoformat()},
                    page=page,
                    limit=size,
                )
                rows.extend(_keep_normalized(batch, _sec_row))
                if need is not None and len(rows) >= need:
                    break
                if len(batch) < size:
                    break
        # A row whose acceptance day is missing (or outside the window) cannot
        # answer the asked period: dropped, never a fabricated day.
        return [row for row in rows if row.get("accepted_day") is not None and row["accepted_day"] >= start]

    @staticmethod
    def transform_data(
        query: ConvexvalueCompanyFilingsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueCompanyFilingsData]]:
        del kwargs
        records = [
            ConvexvalueCompanyFilingsData.model_validate({k: v for k, v in row.items() if k != "accepted_day"})
            for row in data
        ]
        ordered = _sort_with_none_last(records, lambda record: record.accepted_date, reverse=True)
        limited = ordered[: query.limit] if query.limit is not None else ordered
        start, end = _filing_window(query)
        metadata = {
            "source": SOURCE_NAME,
            "endpoint": _filings_endpoint(query)[0],
            "window": {"from": start.isoformat(), "to": end.isoformat()},
            "returned": len(limited),
            "total": len(ordered),
            "truncated": len(limited) < len(ordered),
        }
        return AnnotatedResult(result=limited, metadata=metadata)


# --------------------------------------------------------------------------- #
# 6. discovery filings (official DiscoveryFilings; FMP sec-filings-financials / form-type)
# --------------------------------------------------------------------------- #


class ConvexvalueDiscoveryFilingsQueryParams(DiscoveryFilingsQueryParams):
    """Market-wide SEC filings discovery (FMP ``sec-filings-financials`` or ``sec-filings-search/form-type``).

    The read window is capped at ``DISCOVERY_MAX_WINDOW_DAYS`` days on the
    resolved ``(start, end)`` span (end_date defaults to today): a reversed
    range, a lone future ``start_date`` or any span past the cap is rejected
    before any upstream request, so no query pages through years of filings.
    """

    limit: int | None = Field(default=None, ge=1, description="Max filings to return; default is all read.")

    @model_validator(mode="after")
    def _validate_window(self) -> ConvexvalueDiscoveryFilingsQueryParams:
        start, end = _filing_window(self)
        if start > end:
            raise ValueError(
                f"start_date {start.isoformat()} is after end_date {end.isoformat()} "
                "(end_date defaults to today; a lone future start_date reads no filings)"
            )
        if end - start > timedelta(days=DISCOVERY_MAX_WINDOW_DAYS):
            raise ValueError(
                f"the discovery filings window is capped at {DISCOVERY_MAX_WINDOW_DAYS} days per read "
                f"(got {(end - start).days} days from {start.isoformat()} to {end.isoformat()})"
            )
        return self


class ConvexvalueDiscoveryFilingsData(DiscoveryFilingsData):
    """One market-wide SEC discovery filing row."""

    __alias_dict__ = {
        "filing_date": "filingDate",
        "accepted_date": "acceptedDate",
        "form_type": "formType",
        "final_link": "finalLink",
        "has_financials": "hasFinancials",
    }

    final_link: str | None = Field(default=None, description="Direct URL to the filing document.")
    has_financials: bool | None = Field(default=None, description="Whether the filing contains financial statements.")


def _discovery_endpoint(query: ConvexvalueDiscoveryFilingsQueryParams) -> tuple[str, dict[str, Any]]:
    if query.form_type:
        return "sec-filings-search/form-type", {"formType": query.form_type}
    return "sec-filings-financials", {}


def _discovery_row(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize one discovery filing row onto the required DiscoveryFilingsData fields."""
    out = _clean_missing(row)
    symbol = clean_text(out.get("symbol"))
    raw_cik = out.get("cik")
    if isinstance(raw_cik, (list, dict, bool)):
        raise ValueError(f"malformed cik: {raw_cik!r}")
    cik = clean_text(str(raw_cik)) if raw_cik is not None else None
    filing_day = as_date(out.get("filingDate"))
    accepted_raw = out.get("acceptedDate")
    accepted_day = as_date(accepted_raw)
    accepted_dt = _accept_stamp(accepted_raw)
    if accepted_dt is None and accepted_day is not None:
        accepted_dt = datetime(accepted_day.year, accepted_day.month, accepted_day.day, tzinfo=timezone.utc)
    form_type = clean_text(out.get("formType"))
    link = clean_text(out.get("link"))
    if not (symbol and cik and filing_day and accepted_dt and accepted_day and form_type and link):
        raise ValueError("missing required discovery filing field")
    out["symbol"] = symbol
    out["cik"] = cik
    out["filingDate"] = filing_day
    out["acceptedDate"] = accepted_dt
    out["accepted_day"] = accepted_day
    out["formType"] = form_type
    out["link"] = link
    out["finalLink"] = clean_text(out.get("finalLink"))
    return out


class ConvexvalueDiscoveryFilingsFetcher(
    Fetcher[ConvexvalueDiscoveryFilingsQueryParams, list[ConvexvalueDiscoveryFilingsData]]
):
    """Fetch market-wide SEC discovery filings through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueDiscoveryFilingsQueryParams:
        return ConvexvalueDiscoveryFilingsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueDiscoveryFilingsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> tuple[list[dict[str, Any]], int]:
        """The kept rows plus the number dropped along the way (malformed rows
        dropped by ``_keep_normalized`` and out-of-window rows dropped by the
        acceptance-day filter), so the metadata can report both."""
        del kwargs
        endpoint, fixed = _discovery_endpoint(query)
        start, end = _filing_window(query)
        raw_count = 0
        dropped = 0
        rows: list[dict[str, Any]] = []
        with command_scope(credentials):
            need = query.limit
            for page in range(MAX_AUTO_PAGES + 1):
                batch = await fetch_fmp_rows(
                    endpoint,
                    **fixed,
                    **{"from": start.isoformat(), "to": end.isoformat()},
                    page=page,
                    limit=SEC_PAGE_SIZE,
                )
                raw_count += len(batch)
                kept = _keep_normalized(batch, _discovery_row)
                dropped += len(batch) - len(kept)
                rows.extend(kept)
                if need is not None and len(rows) >= need:
                    break
                if len(batch) < SEC_PAGE_SIZE:
                    break
            else:
                # Every page came back full (SEC_PAGE_SIZE rows) without ever
                # hitting ``need`` or a short page: the read is not converging
                # on a bounded archive slice, so stop as a failure.
                raise ConvexValueError(
                    f"FMP endpoint {endpoint} exhausted the page budget ({MAX_AUTO_PAGES + 1} pages)"
                )
        if raw_count and not rows:
            raise ConvexValueError(f"FMP endpoint {endpoint} returned no usable row")
        # A row whose acceptance day is missing (or before the window start)
        # cannot answer the asked period: dropped, never a fabricated day.
        accepted = [row for row in rows if row.get("accepted_day") is not None and row["accepted_day"] >= start]
        dropped += len(rows) - len(accepted)
        return accepted, dropped

    @staticmethod
    def transform_data(
        query: ConvexvalueDiscoveryFilingsQueryParams,
        data: tuple[list[dict[str, Any]], int],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueDiscoveryFilingsData]]:
        del kwargs
        rows, dropped = data
        records = [
            ConvexvalueDiscoveryFilingsData.model_validate({k: v for k, v in row.items() if k != "accepted_day"})
            for row in rows
        ]
        ordered = _sort_with_none_last(records, lambda record: record.accepted_date, reverse=True)
        limited = ordered[: query.limit] if query.limit is not None else ordered
        start, end = _filing_window(query)
        metadata = {
            "source": SOURCE_NAME,
            "endpoint": _discovery_endpoint(query)[0],
            "window": {"from": start.isoformat(), "to": end.isoformat()},
            "returned": len(limited),
            "total": len(ordered),
            "truncated": len(limited) < len(ordered),
            "dropped": dropped,
        }
        return AnnotatedResult(result=limited, metadata=metadata)


# --------------------------------------------------------------------------- #
# 7. equity ownership / major holders (official EquityOwnership; FMP extract-analytics/holder)
# --------------------------------------------------------------------------- #


class ConvexvalueEquityOwnershipQueryParams(EquityOwnershipQueryParams):
    """Institutional holders query for one stock (FMP ``extract-analytics/holder``)."""

    year: int | None = Field(
        default=None,
        ge=1993,
        description="Calendar year of the 13F period. Give quarter too; both omitted = the latest ended UTC quarter. "
        "A lone year or quarter is a parameter error (the upstream requires a complete period).",
    )
    quarter: int | None = Field(
        default=None, ge=1, le=4, description="Calendar quarter of the 13F period, 1-4. Give year too."
    )
    limit: int | None = Field(default=None, ge=1, description="Max holders to return; default is all read.")
    page: int | None = Field(default=None, ge=0, description="Raw upstream page number (0-based).")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Override the standard model's ``to_upper`` (which calls ``v.upper()``
        and would crash on ``None``/blank input): a strict str-only check runs
        first — a non-string (the CLI's typed bare token) is a parameter error
        with the pure-digit quoting hint, a blank string is a parameter error
        and a ticker upper-cases."""
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a ticker string, got "
                f"{type(value).__name__}: {value!r}. On the CLI, quote pure digits like "
                """--symbol '"123456"' (or pass it through --batch)"""
            )
        text = value.strip().upper()
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text

    @model_validator(mode="after")
    def _complete_period(self) -> ConvexvalueEquityOwnershipQueryParams:
        if (self.year is None) != (self.quarter is None):
            raise ValueError("year and quarter must be given together")
        return self


class ConvexvalueEquityOwnershipData(EquityOwnershipData):
    """Per-holder analytics of one stock for one 13F period."""

    __alias_dict__ = {
        "filing_date": "filingDate",
        "period_ending": "periodEnding",
        "investor_name": "investorName",
        "holder_name": "holderName",
        "security_type": "typeOfSecurity",
        "security_cusip": "securityCusip",
        "shares_type": "sharesType",
        "put_call_share": "putCallShare",
        "investment_discretion": "investmentDiscretion",
        "sic_industry": "industryTitle",
        "weight_previous": "lastWeight",
        "weight_change": "changeInWeight",
        "weight_change_percent": "changeInWeightPercentage",
        "market_value_previous": "lastMarketValue",
        "market_value_change": "changeInMarketValue",
        "market_value_change_percent": "changeInMarketValuePercentage",
        "shares_previous": "lastSharesNumber",
        "shares_change": "changeInSharesNumber",
        "shares_change_percent": "changeInSharesNumberPercentage",
        "ownership_previous": "lastOwnership",
        "ownership_change": "changeInOwnership",
        "ownership_change_percent": "changeInOwnershipPercentage",
        "performance_percent": "performancePercentage",
        "performance_previous": "lastPerformance",
        "performance_change": "changeInPerformance",
        "quarter_end_price": "quarterEndPrice",
        "avg_price_paid": "avgPricePaid",
        "is_new": "isNew",
        "is_sold_out": "isSoldOut",
        "holding_period": "holdingPeriod",
        "first_added": "firstAdded",
        "is_counted_for_performance": "isCountedForPerformance",
    }

    investor_name: str | None = Field(default=None, description="Investing entity (the holder).")
    date: dateType | None = Field(default=None, description="End of the 13F reporting period (standard model key).")
    period_ending: dateType | None = Field(default=None, description="End of the 13F reporting period.")
    filing_date: dateType | None = Field(default=None, description="The day of the holder's 13F filing.")
    symbol: str | None = Field(default=None)
    cik: str | None = Field(default=None, coerce_numbers_to_str=True)
    security_name: str | None = Field(default=None)
    holder_name: str | None = Field(default=None, description="Holder name when the upstream prints one.")
    security_type: str | None = Field(default=None)
    security_cusip: str | None = Field(default=None, coerce_numbers_to_str=True)
    shares_type: str | None = Field(default=None)
    put_call_share: str | None = Field(default=None)
    investment_discretion: str | None = Field(default=None)
    sic_industry: str | None = Field(default=None)
    weight: float | None = Field(default=None, description="Weight in the holder's portfolio (normalized fraction).")
    weight_previous: float | None = Field(default=None)
    weight_change: float | None = Field(default=None)
    weight_change_percent: float | None = Field(default=None)
    market_value: int | float | None = Field(default=None)
    market_value_previous: int | float | None = Field(default=None)
    market_value_change: int | float | None = Field(default=None)
    market_value_change_percent: float | None = Field(default=None)
    shares_number: int | float | None = Field(default=None)
    shares_previous: int | float | None = Field(default=None)
    shares_change: int | float | None = Field(default=None)
    shares_change_percent: float | None = Field(default=None)
    quarter_end_price: float | None = Field(default=None)
    avg_price_paid: float | None = Field(default=None)
    is_new: bool | None = Field(default=None)
    is_sold_out: bool | None = Field(default=None)
    ownership: float | None = Field(default=None, description="Ownership stake (normalized fraction); 0 is kept.")
    ownership_previous: float | None = Field(default=None)
    ownership_change: float | None = Field(default=None)
    ownership_change_percent: float | None = Field(default=None)
    holding_period: int | None = Field(default=None)
    first_added: dateType | None = Field(default=None)
    performance: float | None = Field(default=None)
    performance_percent: float | None = Field(default=None)
    performance_previous: float | None = Field(default=None)
    performance_change: float | None = Field(default=None)
    is_counted_for_performance: bool | None = Field(default=None)

    @field_validator(
        "weight",
        "weight_previous",
        "weight_change",
        "weight_change_percent",
        "market_value_change_percent",
        "shares_change_percent",
        "ownership",
        "ownership_previous",
        "ownership_change",
        "ownership_change_percent",
        "performance_percent",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def _normalize_percent(cls, value: Any) -> Any:
        return _percent(value)


def _holders_row(row: dict[str, Any]) -> dict[str, Any]:
    """One holders analytics row -> the model's validation aliases.

    The feed names the holder's stake ``ownership`` where the model field is
    ``ownership`` too but the raw points value normalizes through the model's
    validator; ``holder`` / ``name`` backfill the name fields. The period is
    one fact: the analytics ``date`` and an explicit ``periodEnding`` agree
    (otherwise the row is malformed), and either fills both date keys.
    """
    out = _clean_missing(row)
    if out.get("holderName") in _ABSENT_TOKENS and out.get("holder") not in _ABSENT_TOKENS:
        out["holderName"] = out.get("holder")
    if out.get("investorName") in _ABSENT_TOKENS and out.get("name") not in _ABSENT_TOKENS:
        out["investorName"] = out.get("name")
    day, period = as_date(out.get("date")), as_date(out.get("periodEnding"))
    if day is None and period is None:
        raise ValueError("the holders row names no reporting period")
    if day is not None and period is not None and day != period:
        raise ValueError(f"conflicting periods: {out.get('date')!r} vs {out.get('periodEnding')!r}")
    resolved = day or period
    out["date"] = out["periodEnding"] = resolved.isoformat()
    if all(out.get(key) in _ABSENT_TOKENS for key in ("cik", "holderName", "investorName")):
        raise ValueError("the holders row names no holder (CIK and every name field are missing)")
    return out


class ConvexvalueEquityOwnershipFetcher(
    Fetcher[ConvexvalueEquityOwnershipQueryParams, list[ConvexvalueEquityOwnershipData]]
):
    """Fetch per-holder analytics for one stock through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEquityOwnershipQueryParams:
        return ConvexvalueEquityOwnershipQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEquityOwnershipQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        year, quarter = (query.year, query.quarter) if query.year is not None else latest_ended_quarter()
        symbol = to_fmp_symbol(query.symbol)
        rows: list[dict[str, Any]] = []
        with command_scope(credentials):
            need = query.limit
            first_page = query.page if query.page is not None else 0
            for offset in range(MAX_AUTO_PAGES + 1):
                page = first_page + offset
                batch = await fetch_fmp_rows(
                    "institutional-ownership/extract-analytics/holder",
                    symbol=symbol,
                    year=year,
                    quarter=quarter,
                    page=page,
                    limit=HOLDERS_PAGE_SIZE,
                )
                rows.extend(_keep_normalized(batch, _holders_row))
                if need is not None and len(rows) >= need:
                    break
                if len(batch) < HOLDERS_PAGE_SIZE:
                    break
        return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueEquityOwnershipQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEquityOwnershipData]]:
        del kwargs
        records = [ConvexvalueEquityOwnershipData.model_validate(row) for row in data]
        ordered = _sort_with_none_last(records, lambda record: record.filing_date, reverse=True)
        limited = ordered[: query.limit] if query.limit is not None else ordered
        metadata = {
            "source": SOURCE_NAME,
            "page": query.page,
            "returned": len(limited),
            "total": len(ordered),
            "truncated": len(limited) < len(ordered),
        }
        return AnnotatedResult(result=limited, metadata=metadata)


# --------------------------------------------------------------------------- #
# 7. ownership filings (CV-only; FMP institutional-ownership/latest)
# --------------------------------------------------------------------------- #


class ConvexvalueOwnershipFilingsQueryParams(QueryParams):
    """Latest 13F-HR filings query (FMP ``institutional-ownership/latest``)."""

    symbol: str | None = Field(
        default=None, description="Institution ticker; optional (the latest feed lists institutions without one)."
    )
    page: int | None = Field(default=None, ge=0, description="Raw upstream page number (0-based).")
    limit: int | None = Field(default=None, ge=1, description="Max filings to return; default is all read.")

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _upper_optional(cls, value: Any) -> Any:
        """``None`` reads the whole latest feed, a blank string is absent and a
        ticker upper-cases; a non-string (the CLI's typed bare token) is a
        parameter error — never a silent ``str(value)``."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a ticker string, got "
                f"{type(value).__name__}: {value!r}. On the CLI, quote pure digits like "
                "--symbol '\"123456\"' (or pass it through --batch)"
            )
        text = value.strip().upper()
        return text or None


class ConvexvalueOwnershipFilingsData(CompanyFilingsData):
    """One 13F-HR filing of the latest-filings feed (a filing list record:
    filing date, form type, report URL, plus the institution's identifiers)."""

    __alias_dict__ = {
        "filing_date": "filingDate",
        "report_type": "formType",
        "report_url": "finalLink",
        "period_ending": "date",
    }

    filing_date: dateType | None = Field(default=None, description="The day of the filing.")
    report_url: str | None = Field(default=None, description="URL to the actual report.")
    period_ending: dateType | None = Field(default=None, description="The 13F period the filing reports on.")
    accepted_at: datetime | None = Field(
        default=None, description="Filing acceptance instant (UTC); null on a date-only stamp."
    )
    cik: str | None = Field(default=None, coerce_numbers_to_str=True, description="Institution CIK.")
    symbol: str | None = Field(default=None, description="Institution ticker; null when the institution has none.")
    name: str | None = Field(default=None, description="Institution name.")
    filing_url: str | None = Field(default=None, description="Filing index page.")

    @field_validator("accepted_at", mode="before", check_fields=False)
    @classmethod
    def _keep_instant(cls, value: Any) -> Any:
        return _accept_stamp(value)


def _filing_row(row: dict[str, Any]) -> dict[str, Any]:
    """One latest-filings row: normalize the acceptance stamp (the full
    instant rides on ``accepted_at``, the day stays on the standard field's
    input) and keep the index link."""
    out = _clean_missing(row)
    out["filingDate"] = as_date(out.get("filingDate"))
    out["accepted_at"] = _accept_stamp(out.get("acceptedDate"))
    out["filing_url"] = clean_text(out.get("link"))
    return out


class ConvexvalueOwnershipFilingsFetcher(
    Fetcher[ConvexvalueOwnershipFilingsQueryParams, list[ConvexvalueOwnershipFilingsData]]
):
    """Fetch the latest 13F-HR filings through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueOwnershipFilingsQueryParams:
        return ConvexvalueOwnershipFilingsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueOwnershipFilingsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        fixed: dict[str, Any] = {"symbol": to_fmp_symbol(query.symbol)} if query.symbol else {}
        rows: list[dict[str, Any]] = []
        with command_scope(credentials):
            need = query.limit
            first_page = query.page if query.page is not None else 0
            for offset in range(MAX_AUTO_PAGES + 1):
                page = first_page + offset
                batch = await fetch_fmp_rows(
                    "institutional-ownership/latest", **fixed, page=page, limit=ENTITY_PAGE_SIZE
                )
                rows.extend(_keep_normalized(batch, _filing_row))
                if need is not None and len(rows) >= need:
                    break
                if len(batch) < ENTITY_PAGE_SIZE:
                    break
        return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueOwnershipFilingsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueOwnershipFilingsData]]:
        del kwargs
        records = [ConvexvalueOwnershipFilingsData.model_validate(row) for row in data]

        def sort_key(record: ConvexvalueOwnershipFilingsData) -> tuple[dateType, datetime, str] | None:
            if record.filing_date is None:
                return None
            instant = record.accepted_at or datetime(
                record.filing_date.year, record.filing_date.month, record.filing_date.day, tzinfo=timezone.utc
            )
            return (record.filing_date, instant, str(record.cik or ""))

        ordered = _sort_with_none_last(records, sort_key, reverse=True)
        limited = ordered[: query.limit] if query.limit is not None else ordered
        metadata = {
            "source": SOURCE_NAME,
            "page": query.page,
            "returned": len(limited),
            "total": len(ordered),
            "truncated": len(limited) < len(ordered),
        }
        return AnnotatedResult(result=limited, metadata=metadata)


__all__ = [
    "ConvexvalueCompanyFilingsData",
    "ConvexvalueCompanyFilingsFetcher",
    "ConvexvalueCompanyFilingsQueryParams",
    "ConvexvalueDiscoveryFilingsData",
    "ConvexvalueDiscoveryFilingsFetcher",
    "ConvexvalueDiscoveryFilingsQueryParams",
    "ConvexvalueEquityOwnershipData",
    "ConvexvalueEquityOwnershipFetcher",
    "ConvexvalueEquityOwnershipQueryParams",
    "ConvexvalueForm13FData",
    "ConvexvalueForm13FFetcher",
    "ConvexvalueForm13FQueryParams",
    "ConvexvalueGovernmentTradesData",
    "ConvexvalueGovernmentTradesFetcher",
    "ConvexvalueGovernmentTradesQueryParams",
    "ConvexvalueInsiderTradingData",
    "ConvexvalueInsiderTradingFetcher",
    "ConvexvalueInsiderTradingQueryParams",
    "ConvexvalueInstitutionalOwnershipData",
    "ConvexvalueInstitutionalOwnershipFetcher",
    "ConvexvalueInstitutionalOwnershipQueryParams",
    "ConvexvalueOwnershipFilingsData",
    "ConvexvalueOwnershipFilingsFetcher",
    "ConvexvalueOwnershipFilingsQueryParams",
]
