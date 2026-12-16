"""ETF reference, N-PORT disclosure and index constituents through the CV ``fmp/stable`` proxy.

One official OpenBB standard model per fetcher, read as a single source:

| fetcher | standard model | FMP stable endpoint |
|---|---|---|
| ``ConvexvalueEtfInfoFetcher`` | ``EtfInfo`` | ``etf/info`` (one ticker or a comma-separated list) |
| ``ConvexvalueEtfHoldingsFetcher`` | ``EtfHoldings`` | ``etf/holdings`` (limit applied locally) |
| ``ConvexvalueEtfSectorsFetcher`` | ``EtfSectors`` | ``etf/sector-weightings`` |
| ``ConvexvalueEtfCountriesFetcher`` | ``EtfCountries`` | ``etf/country-weightings`` |
| ``ConvexvalueEtfExposureFetcher`` | ``EtfEquityExposure`` | ``etf/asset-exposure`` |
| ``ConvexvalueNportDisclosureFetcher`` | ``NportDisclosure`` | ``funds/disclosure`` (+ ``funds/disclosure-dates``) |
| ``ConvexvalueEtfSearchFetcher`` | ``EtfSearch`` | ``etf-list`` (filtered locally) |
| ``ConvexvalueIndexConstituentsFetcher`` | ``IndexConstituents`` | ``[historical-]*-constituent`` |
| ``ConvexvalueAvailableIndicesFetcher`` | ``AvailableIndices`` | ``index-list`` |
| ``ConvexvalueIndexSnapshotsFetcher`` | ``IndexSnapshots`` | ``batch-index-quotes`` |
| ``ConvexvalueIndexSearchFetcher`` | ``IndexSearch`` | ``index-list`` (filtered locally) |

Shared conventions: FMP prints weights as percentage points while the official standard models
document normalized percents, so every weight is divided by 100 (a real ``0`` stays ``0.0``, a
missing print reads as ``None``). The directory endpoints (``etf-list``, ``index-list``,
``funds/disclosure-dates``) answer whole snapshots and are filtered, sorted and truncated
locally. ``NportDisclosure`` resolves a missing ``year``/``quarter`` from the disclosure-dates
directory (latest entry matching the given dimension) and index constituents accept the
``gspc``/``^gspc``, ``ndx``/``nasdaq100``/``^ndx`` and ``dji``/``^dji`` aliases.

Boundaries: an empty upstream list is a legal empty success; an FMP error payload or a malformed
(non-list) body raises :class:`ConvexValueError`. Upstream rows that cannot fill the standard
model's required fields are malformed and dropped — when an upstream answer carried rows but none
survived, the read fails loudly instead of reporting an empty success.
"""

from __future__ import annotations

from datetime import date as dateType
from datetime import datetime
from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.available_indices import (
    AvailableIndicesData,
    AvailableIndicesQueryParams,
)
from openbb_core.provider.standard_models.etf_countries import EtfCountriesData, EtfCountriesQueryParams
from openbb_core.provider.standard_models.etf_equity_exposure import (
    EtfEquityExposureData,
    EtfEquityExposureQueryParams,
)
from openbb_core.provider.standard_models.etf_holdings import EtfHoldingsData, EtfHoldingsQueryParams
from openbb_core.provider.standard_models.etf_info import EtfInfoData, EtfInfoQueryParams
from openbb_core.provider.standard_models.etf_search import EtfSearchData, EtfSearchQueryParams
from openbb_core.provider.standard_models.etf_sectors import EtfSectorsData, EtfSectorsQueryParams
from openbb_core.provider.standard_models.index_constituents import (
    IndexConstituentsData,
    IndexConstituentsQueryParams,
)
from openbb_core.provider.standard_models.index_search import (
    IndexSearchData,
    IndexSearchQueryParams,
)
from openbb_core.provider.standard_models.index_snapshots import (
    IndexSnapshotsData,
    IndexSnapshotsQueryParams,
)
from openbb_core.provider.standard_models.nport_disclosure import NportDisclosureData, NportDisclosureQueryParams
from pydantic import Field, field_validator

from ..errors import ConvexValueError
from ..fmp import as_date, as_float, as_int, clean_text, fetch_fmp_rows, finalize_rows, to_fmp_symbol
from ..transport import command_scope
from ..window import to_utc
from .strict_text import strict_str_validator

#: FMP prints missing text as ``"NA"`` / ``"N/A"`` (``""`` handled by :func:`clean_text`).
_MISSING_MARKERS = frozenset({"NA", "N/A"})

# --------------------------------------------------------------------------- #
# shared row normalization
# --------------------------------------------------------------------------- #


def _text(value: Any) -> str | None:
    """Stripped text; FMP's missing prints (``""`` / ``"NA"`` / ``"N/A"``) read as ``None``."""
    text = clean_text(value)
    return None if text is not None and text.upper() in _MISSING_MARKERS else text


def _fraction(value: Any) -> float | None:
    """FMP percentage points -> the official normalized fraction (6.21 -> 0.0621); missing -> ``None``."""
    percent = as_float(value)
    return None if percent is None else percent / 100.0


def _utc_instant(value: Any) -> datetime | None:
    """Parse an FMP timestamp into an aware UTC instant (offset-free stamps read as UTC)."""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        return None
    return to_utc(parsed)


def _require_usable(rows: list[dict[str, Any]], prepared: list[dict[str, Any]], endpoint: str) -> list[dict[str, Any]]:
    """Fail loudly when an upstream answer carried rows but none filled the standard model."""
    if rows and not prepared:
        raise ConvexValueError(f"FMP endpoint {endpoint} returned no usable row in {len(rows)} row(s)")
    return prepared


# --------------------------------------------------------------------------- #
# etf_info (FMP etf/info)
# --------------------------------------------------------------------------- #


class ConvexvalueEtfInfoQueryParams(EtfInfoQueryParams):
    """ETF profile query (one ticker or a comma-separated list, passed through to FMP)."""


class ConvexvalueEtfInfoData(EtfInfoData):
    """ETF profile: the standard ``EtfInfo`` field set plus the FMP ``etf/info`` extras."""

    cusip: str | None = Field(default=None, description="CUSIP of the fund.")
    isin: str | None = Field(default=None, description="ISIN of the fund.")
    asset_class: str | None = Field(default=None, description="Asset class of the fund.")
    currency: str | None = Field(default=None, description="Currency of the net asset value.")
    holdings_count: int | None = Field(default=None, description="Number of reported holdings.")
    aum: float | None = Field(default=None, description="Assets under management.")
    expense_ratio: float | None = Field(default=None, description="Expense ratio, in percent points, as published.")
    nav: float | None = Field(default=None, description="Net asset value.")
    volume_avg: int | float | None = Field(default=None, description="Average traded volume.")
    updated: datetime | None = Field(default=None, description="When FMP last refreshed the profile (UTC).")


def _info_row(row: dict[str, Any], *, fallback_symbol: str) -> dict[str, Any] | None:
    """One ``etf/info`` row -> the standard record; a row without a fund name is malformed."""
    name = _text(row.get("name"))
    if name is None:
        return None
    return {
        "symbol": _text(row.get("symbol")) or fallback_symbol,
        "name": name,
        "issuer": _text(row.get("etfCompany")),
        "domicile": _text(row.get("domicile")),
        "website": _text(row.get("website")),
        "description": _text(row.get("description")),
        "inception_date": as_date(row.get("inceptionDate")),
        "cusip": _text(row.get("securityCusip")),
        "isin": _text(row.get("isin")),
        "asset_class": _text(row.get("assetClass")),
        "currency": _text(row.get("navCurrency")),
        "holdings_count": as_int(row.get("holdingsCount")),
        "aum": as_float(row.get("assetsUnderManagement")),
        "expense_ratio": as_float(row.get("expenseRatio")),
        "nav": as_float(row.get("netAssetValue")),
        "volume_avg": as_float(row.get("avgVolume")),
        "updated": _utc_instant(row.get("updatedAt")),
    }


class ConvexvalueEtfInfoFetcher(Fetcher[ConvexvalueEtfInfoQueryParams, list[ConvexvalueEtfInfoData]]):
    """Fetch ETF profiles through ConvexValue (FMP ``etf/info``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEtfInfoQueryParams:
        return ConvexvalueEtfInfoQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEtfInfoQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("etf/info", symbol=to_fmp_symbol(query.symbol))
        prepared = [row for row in (_info_row(row, fallback_symbol=query.symbol) for row in rows) if row is not None]
        return _require_usable(rows, prepared, "etf/info")

    @staticmethod
    def transform_data(
        query: ConvexvalueEtfInfoQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEtfInfoData]]:
        del query, kwargs
        records = [ConvexvalueEtfInfoData.model_validate(row) for row in data]
        return finalize_rows(records)


# --------------------------------------------------------------------------- #
# etf_holdings (FMP etf/holdings)
# --------------------------------------------------------------------------- #


class ConvexvalueEtfHoldingsQueryParams(EtfHoldingsQueryParams):
    """ETF holdings query."""

    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max holdings to return. The endpoint answers its whole list, so the limit is applied locally.",
    )


class ConvexvalueEtfHoldingsData(EtfHoldingsData):
    """One holding of the fund: the standard fields plus the FMP position details."""

    cusip: str | None = Field(default=None, description="CUSIP of the holding.")
    isin: str | None = Field(default=None, description="ISIN of the holding.")
    asset: str | None = Field(default=None, description="Underlying asset ticker.")
    shares_number: float | None = Field(default=None, description="Shares of the holding held by the fund.")
    market_value: float | None = Field(default=None, description="Market value of the position.")
    weight: float | None = Field(
        default=None,
        description="Weight of the holding in the fund, as a normalized fraction (6.21% -> 0.0621).",
        json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100},
    )
    updated_at: datetime | None = Field(default=None, description="When FMP last refreshed the position (UTC).")


def _holding_row(row: dict[str, Any]) -> dict[str, Any]:
    """One ``etf/holdings`` row -> the standard record (weight normalized to a fraction)."""
    return {
        "symbol": _text(row.get("symbol")),
        "name": _text(row.get("name")),
        "cusip": _text(row.get("securityCusip")),
        "isin": _text(row.get("isin")),
        "asset": _text(row.get("asset")),
        "shares_number": as_float(row.get("sharesNumber")),
        "market_value": as_float(row.get("marketValue")),
        "weight": _fraction(row.get("weightPercentage")),
        "updated_at": _utc_instant(row.get("updatedAt")),
    }


class ConvexvalueEtfHoldingsFetcher(Fetcher[ConvexvalueEtfHoldingsQueryParams, list[ConvexvalueEtfHoldingsData]]):
    """Fetch the fund's holdings through ConvexValue (FMP ``etf/holdings``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEtfHoldingsQueryParams:
        return ConvexvalueEtfHoldingsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEtfHoldingsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        # The endpoint ignores ``limit`` upstream: read everything, truncate in transform_data.
        with command_scope(credentials):
            rows = await fetch_fmp_rows("etf/holdings", symbol=to_fmp_symbol(query.symbol))
        return [_holding_row(row) for row in rows]

    @staticmethod
    def transform_data(
        query: ConvexvalueEtfHoldingsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEtfHoldingsData]]:
        del kwargs
        records = [ConvexvalueEtfHoldingsData.model_validate(row) for row in data]
        # ``limit`` alone keeps the first N rows in upstream (weight-descending) order.
        return finalize_rows(records, limit=query.limit)


# --------------------------------------------------------------------------- #
# etf_sectors (FMP etf/sector-weightings)
# --------------------------------------------------------------------------- #


class ConvexvalueEtfSectorsQueryParams(EtfSectorsQueryParams):
    """ETF sector weightings query."""


class ConvexvalueEtfSectorsData(EtfSectorsData):
    """One sector weighting of the fund."""


def _sector_row(row: dict[str, Any], *, queried_symbol: str) -> dict[str, Any] | None:
    """One weighting row -> the standard record; a row without a sector or a weight is malformed."""
    sector = _text(row.get("sector"))
    weight = _fraction(row.get("weightPercentage"))
    if sector is None or weight is None:
        return None
    return {"symbol": queried_symbol, "sector": sector, "weight": weight}


class ConvexvalueEtfSectorsFetcher(Fetcher[ConvexvalueEtfSectorsQueryParams, list[ConvexvalueEtfSectorsData]]):
    """Fetch the fund's sector weightings through ConvexValue (FMP ``etf/sector-weightings``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEtfSectorsQueryParams:
        return ConvexvalueEtfSectorsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEtfSectorsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("etf/sector-weightings", symbol=to_fmp_symbol(query.symbol))
        prepared = [row for row in (_sector_row(row, queried_symbol=query.symbol) for row in rows) if row is not None]
        return _require_usable(rows, prepared, "etf/sector-weightings")

    @staticmethod
    def transform_data(
        query: ConvexvalueEtfSectorsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEtfSectorsData]]:
        del query, kwargs
        records = [ConvexvalueEtfSectorsData.model_validate(row) for row in data]
        return finalize_rows(records)


# --------------------------------------------------------------------------- #
# etf_countries (FMP etf/country-weightings)
# --------------------------------------------------------------------------- #


class ConvexvalueEtfCountriesQueryParams(EtfCountriesQueryParams):
    """ETF country weightings query."""


class ConvexvalueEtfCountriesData(EtfCountriesData):
    """One country weighting of the fund."""


def _country_row(row: dict[str, Any], *, queried_symbol: str) -> dict[str, Any] | None:
    """One weighting row -> the standard record; a row without a country or a weight is malformed."""
    country = _text(row.get("country"))
    weight = _fraction(row.get("weightPercentage"))
    if country is None or weight is None:
        return None
    return {"symbol": queried_symbol, "country": country, "weight": weight}


class ConvexvalueEtfCountriesFetcher(Fetcher[ConvexvalueEtfCountriesQueryParams, list[ConvexvalueEtfCountriesData]]):
    """Fetch the fund's country weightings through ConvexValue (FMP ``etf/country-weightings``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEtfCountriesQueryParams:
        return ConvexvalueEtfCountriesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEtfCountriesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("etf/country-weightings", symbol=to_fmp_symbol(query.symbol))
        prepared = [row for row in (_country_row(row, queried_symbol=query.symbol) for row in rows) if row is not None]
        return _require_usable(rows, prepared, "etf/country-weightings")

    @staticmethod
    def transform_data(
        query: ConvexvalueEtfCountriesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEtfCountriesData]]:
        del query, kwargs
        records = [ConvexvalueEtfCountriesData.model_validate(row) for row in data]
        return finalize_rows(records)


# --------------------------------------------------------------------------- #
# etf_equity_exposure (FMP etf/asset-exposure)
# --------------------------------------------------------------------------- #


class ConvexvalueEtfExposureQueryParams(EtfEquityExposureQueryParams):
    """ETF equity exposure query (input an equity, output the ETFs that hold it)."""

    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max ETFs to return after the weight sort. Default is all.",
    )


class ConvexvalueEtfExposureData(EtfEquityExposureData):
    """One ETF's exposure to the requested equity."""


def _exposure_row(row: dict[str, Any], *, queried_symbol: str) -> dict[str, Any] | None:
    """One ``etf/asset-exposure`` row -> the standard record; a row without an ETF symbol is malformed."""
    etf_symbol = _text(row.get("symbol"))
    if etf_symbol is None:
        return None
    return {
        "equity_symbol": _text(row.get("asset")) or queried_symbol,
        "etf_symbol": etf_symbol,
        "weight": _fraction(row.get("weightPercentage")),
        "market_value": as_float(row.get("marketValue")),
        "shares": as_float(row.get("sharesNumber")),
    }


class ConvexvalueEtfExposureFetcher(Fetcher[ConvexvalueEtfExposureQueryParams, list[ConvexvalueEtfExposureData]]):
    """Fetch the ETFs holding one equity through ConvexValue (FMP ``etf/asset-exposure``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEtfExposureQueryParams:
        return ConvexvalueEtfExposureQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEtfExposureQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            rows = await fetch_fmp_rows("etf/asset-exposure", symbol=to_fmp_symbol(query.symbol))
        prepared = [row for row in (_exposure_row(row, queried_symbol=query.symbol) for row in rows) if row is not None]
        return _require_usable(rows, prepared, "etf/asset-exposure")

    @staticmethod
    def transform_data(
        query: ConvexvalueEtfExposureQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEtfExposureData]]:
        del kwargs
        records = [ConvexvalueEtfExposureData.model_validate(row) for row in data]
        # Largest exposure first; a holding without a weight sorts last.
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.weight)


# --------------------------------------------------------------------------- #
# nport_disclosure (FMP funds/disclosure)
# --------------------------------------------------------------------------- #


class ConvexvalueNportDisclosureQueryParams(NportDisclosureQueryParams):
    """N-PORT disclosure query (missing ``year``/``quarter`` resolve from the disclosure-dates directory)."""

    quarter: int | None = Field(default=None, ge=1, le=4, description="Reporting quarter of the filing, one of 1-4.")
    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max holdings to return after the weight sort. Default is all.",
    )


class ConvexvalueNportDisclosureData(NportDisclosureData):
    """One N-PORT holding with the filing provenance."""

    as_of: dateType | None = Field(default=None, description="Report period end of the filing (``date``).")
    fund_cik: str | None = Field(default=None, description="CIK of the filing fund.")
    accepted_date: datetime | None = Field(default=None, description="Filing acceptance instant (UTC).")


def _period_entry(row: dict[str, Any]) -> tuple[int, int] | None:
    """The ``(year, quarter)`` a ``funds/disclosure-dates`` entry names, or ``None``.

    Strict integers only (a bool, a float or a blank is not a period), the year positive and the
    quarter one of 1-4: an invalid entry can never be dispatched upstream.
    """
    year_value, quarter_value = row.get("year"), row.get("quarter")
    if isinstance(year_value, bool) or isinstance(quarter_value, bool):
        return None
    if not isinstance(year_value, (int, str)) or not isinstance(quarter_value, (int, str)):
        return None
    try:
        year, quarter = int(year_value), int(quarter_value)
    except (TypeError, ValueError):
        return None
    if year < 1 or quarter not in (1, 2, 3, 4):
        return None
    return year, quarter


def _nport_row(row: dict[str, Any]) -> dict[str, Any]:
    """One ``funds/disclosure`` row -> the standard record (weight normalized to a fraction)."""
    return {
        "symbol": _text(row.get("symbol")),
        "name": _text(row.get("name")),
        "title": _text(row.get("title")),
        "cusip": _text(row.get("cusip")),
        "lei": _text(row.get("lei")),
        "isin": _text(row.get("isin")),
        "other_id": _text(row.get("otherId")),
        "is_restricted": _text(row.get("isRestrictedSec")),
        "fair_value_level": as_int(row.get("fairValLevel")),
        "is_cash_collateral": _text(row.get("isCashCollateral")),
        "is_non_cash_collateral": _text(row.get("isNonCashCollateral")),
        "is_loan_by_fund": _text(row.get("isLoanByFund")),
        "loan_value": as_float(row.get("loanValue")),
        "issuer_conditional": _text(row.get("issuerConditional")),
        "asset_conditional": _text(row.get("assetConditional")),
        "payoff_profile": _text(row.get("payoffProfile")),
        "asset_category": _text(row.get("assetCat")),
        "issuer_category": _text(row.get("issuerCat")),
        "country": _text(row.get("invCountry")),
        "balance": as_float(row.get("balance")),
        "units": row.get("units"),
        "currency": _text(row.get("cur_cd")),
        "value": as_float(row.get("valUsd")),
        "weight": _fraction(row.get("pctVal")),
        "as_of": as_date(row.get("date")),
        "fund_cik": _text(row.get("cik")),
        "accepted_date": _utc_instant(row.get("acceptedDate")),
    }


class ConvexvalueNportDisclosureFetcher(
    Fetcher[ConvexvalueNportDisclosureQueryParams, list[ConvexvalueNportDisclosureData]]
):
    """Fetch N-PORT holdings through ConvexValue (FMP ``funds/disclosure``).

    With ``year`` and ``quarter`` both given the holdings are read directly; missing either, the
    ``funds/disclosure-dates`` directory is read once and the latest entry matching the given
    dimension is used. An empty directory or no match is an empty success; a directory whose
    entries name no valid period is a failed read.
    """

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueNportDisclosureQueryParams:
        return ConvexvalueNportDisclosureQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueNportDisclosureQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            # A numeric symbol is a CIK: the directory and the body both key on it.
            fixed = {"cik": query.symbol} if query.symbol.strip().isdigit() else {"symbol": to_fmp_symbol(query.symbol)}
            year, quarter = query.year, query.quarter
            if year is None or quarter is None:
                directory = await fetch_fmp_rows("funds/disclosure-dates", **fixed)
                entries = [period for period in map(_period_entry, directory) if period is not None]
                if directory and not entries:
                    raise ConvexValueError("FMP endpoint funds/disclosure-dates returned no valid period entry")
                matching = [
                    period
                    for period in entries
                    if (year is None or period[0] == year) and (quarter is None or period[1] == quarter)
                ]
                if not matching:
                    return []  # nothing filed along the given dimension: an empty success
                year, quarter = max(matching)
            rows = await fetch_fmp_rows("funds/disclosure", **fixed, year=year, quarter=quarter)
        return [_nport_row(row) for row in rows]

    @staticmethod
    def transform_data(
        query: ConvexvalueNportDisclosureQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueNportDisclosureData]]:
        del kwargs
        records = [ConvexvalueNportDisclosureData.model_validate(row) for row in data]
        # Largest holding first; a holding without a weight sorts last.
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.weight)


# --------------------------------------------------------------------------- #
# etf_search (FMP etf-list)
# --------------------------------------------------------------------------- #


class ConvexvalueEtfSearchQueryParams(EtfSearchQueryParams):
    """ETF directory search (the whole ``etf-list`` snapshot fetched once, filtered locally)."""

    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max records after the symbol/name sort. Default is all.",
    )

    # Strict str-only keyword (see ``strict_text``): the CLI's ast.literal_eval
    # types a bare pure-digit token, which must be quoted, never stringified.
    _strict_query = strict_str_validator("query")


class ConvexvalueEtfSearchData(EtfSearchData):
    """One ETF of the directory."""


def _search_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """One ``etf-list`` entry -> the standard record; an entry without a symbol is malformed."""
    symbol = clean_text(row.get("symbol"))
    if symbol is None:
        return None
    return {"symbol": symbol, "name": _text(row.get("name")) or _text(row.get("companyName"))}


class ConvexvalueEtfSearchFetcher(Fetcher[ConvexvalueEtfSearchQueryParams, list[ConvexvalueEtfSearchData]]):
    """Search the ETF directory through ConvexValue (FMP ``etf-list``, filtered locally)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEtfSearchQueryParams:
        return ConvexvalueEtfSearchQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEtfSearchQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs, query
        with command_scope(credentials):
            return await fetch_fmp_rows("etf-list")

    @staticmethod
    def transform_data(
        query: ConvexvalueEtfSearchQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEtfSearchData]]:
        del kwargs
        usable = [row for row in (_search_row(row) for row in data) if row is not None]
        _require_usable(data, usable, "etf-list")
        needle = (query.query or "").strip().casefold()
        if needle:
            # Case-insensitive substring on the symbol or the name; an empty query keeps everything.
            usable = [
                row for row in usable if needle in row["symbol"].casefold() or needle in (row["name"] or "").casefold()
            ]
        usable.sort(key=lambda row: (row["symbol"].upper(), (row["name"] or "").casefold()))
        records = [ConvexvalueEtfSearchData.model_validate(row) for row in usable]
        return finalize_rows(records, limit=query.limit)


# --------------------------------------------------------------------------- #
# index_constituents (FMP {sp500,nasdaq,dowjones}-constituent)
# --------------------------------------------------------------------------- #

#: Library index aliases -> the canonical name the FMP endpoint expects.
INDEX_ALIASES: dict[str, str] = {
    "SP500": "sp500",
    "GSPC": "sp500",
    "^GSPC": "sp500",
    "NASDAQ": "nasdaq",
    "NDX": "nasdaq",
    "NASDAQ100": "nasdaq",
    "^NDX": "nasdaq",
    "DOWJONES": "dowjones",
    "DJI": "dowjones",
    "^DJI": "dowjones",
}


class ConvexvalueIndexConstituentsQueryParams(IndexConstituentsQueryParams):
    """Index constituents query (``sp500``/``gspc``/``^gspc``, ``nasdaq``/``ndx``/``nasdaq100``/``^ndx``
    or ``dowjones``/``dji``/``^dji``; an unknown index is a parameter error)."""

    historical: bool = Field(
        default=False,
        description="When true, retrieve historical constituent additions and removals (historical-*-constituent).",
    )


class ConvexvalueIndexConstituentsData(IndexConstituentsData):
    """One constituent (or historical change) of the index with FMP profile extras."""

    symbol: str | None = Field(
        default=None,
        description="Constituent symbol (may be null on historical removal-only rows).",
    )
    sector: str | None = Field(default=None, description="Sector of the constituent.")
    industry: str | None = Field(default=None, description="Sub-sector as published (``subSector``).")
    headquarter: str | None = Field(default=None, description="Headquarters location.")
    date_added: dateType | str | None = Field(
        default=None,
        description="Date the constituent was first added to the index (distinct from the historical ``date``, "
        "the effective day of a constituent change).",
    )
    cik: str | None = Field(default=None, description="SEC CIK of the constituent.")
    founded: dateType | str | None = Field(default=None, description="Founding date, as published.")
    removed_symbol: str | None = Field(default=None, description="Symbol removed from the index (historical mode).")
    removed_name: str | None = Field(default=None, description="Company name removed from the index (historical mode).")
    reason: str | None = Field(default=None, description="Reason for the constituent change (historical mode).")
    date: dateType | None = Field(
        default=None,
        description="Effective date of the constituent change (historical mode); distinct from ``date_added``, "
        "the day the constituent first joined the index.",
    )


def _constituent_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """One constituent row -> the standard record; a row without any ticker is malformed."""
    symbol = _text(row.get("symbol"))
    if symbol is None:
        return None
    founded = row.get("founded")
    if isinstance(founded, str) and not founded.strip():
        founded = None
    return {
        "symbol": symbol,
        "name": _text(row.get("name")),
        "sector": _text(row.get("sector")),
        "industry": _text(row.get("subSector")),
        "headquarter": _text(row.get("headQuarter")),
        "date_added": as_date(row.get("dateFirstAdded")),
        "cik": _text(row.get("cik")),
        "founded": founded,
    }


def _historical_constituent_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """One historical constituent change row -> record; requires at least an added or removed symbol."""
    symbol = _text(row.get("addedTicker")) or _text(row.get("symbol"))
    removed_symbol = _text(row.get("removedTicker"))
    if symbol is None and removed_symbol is None:
        return None
    raw_date_added = row.get("dateAdded")
    date_added: dateType | str | None = as_date(raw_date_added) or _text(raw_date_added)
    return {
        "symbol": symbol,
        "name": _text(row.get("addedSecurity")),
        "removed_symbol": removed_symbol,
        "removed_name": _text(row.get("removedSecurity")),
        "date": as_date(row.get("date")),
        "date_added": date_added,
        "reason": _text(row.get("reason")),
    }


class ConvexvalueIndexConstituentsFetcher(
    Fetcher[ConvexvalueIndexConstituentsQueryParams, list[ConvexvalueIndexConstituentsData]]
):
    """Fetch the index constituents through ConvexValue (FMP constituent endpoints)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueIndexConstituentsQueryParams:
        params = dict(params)
        raw = str(params.get("symbol") or "").strip().upper()
        canonical = INDEX_ALIASES.get(raw)
        if canonical is None:
            # Before pydantic: a raised ValueError inside transform_query surfaces as-is to the
            # caller (the task's parameter-layer rejection), with the offending value named.
            raise ValueError(
                "symbol must be an alias of sp500, nasdaq or dowjones "
                f"(gspc/^gspc, ndx/nasdaq100/^ndx, dji/^dji); got {params.get('symbol')!r}"
            )
        params["symbol"] = canonical
        return ConvexvalueIndexConstituentsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueIndexConstituentsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        endpoint = (
            f"historical-{query.symbol.lower()}-constituent"
            if query.historical
            else f"{query.symbol.lower()}-constituent"
        )
        with command_scope(credentials):
            rows = await fetch_fmp_rows(endpoint)
        mapper = _historical_constituent_row if query.historical else _constituent_row
        prepared = [row for row in (mapper(row) for row in rows) if row is not None]
        return _require_usable(rows, prepared, endpoint)

    @staticmethod
    def transform_data(
        query: ConvexvalueIndexConstituentsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueIndexConstituentsData]]:
        del kwargs
        records = [ConvexvalueIndexConstituentsData.model_validate(row) for row in data]
        if query.historical:
            return finalize_rows(records, sort_key=lambda record: record.date, reverse=True)
        return finalize_rows(records)


# --------------------------------------------------------------------------- #
# available_indices (FMP index-list)
# --------------------------------------------------------------------------- #


class ConvexvalueAvailableIndicesQueryParams(AvailableIndicesQueryParams):
    """Available indices query (the whole ``index-list`` snapshot, sorted by symbol)."""

    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max indices after the symbol sort. Default is all.",
    )


class ConvexvalueAvailableIndicesData(AvailableIndicesData):
    """One available index of the directory."""


def _index_list_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """One ``index-list`` entry -> the standard record; an entry without a symbol is malformed."""
    symbol = _text(row.get("symbol"))
    if symbol is None:
        return None
    return {
        "symbol": symbol,
        "name": _text(row.get("name")),
        "exchange": _text(row.get("exchange")),
        "currency": _text(row.get("currency")),
    }


class ConvexvalueAvailableIndicesFetcher(
    Fetcher[ConvexvalueAvailableIndicesQueryParams, list[ConvexvalueAvailableIndicesData]]
):
    """Fetch the available index directory through ConvexValue (FMP ``index-list``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueAvailableIndicesQueryParams:
        return ConvexvalueAvailableIndicesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueAvailableIndicesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs, query
        with command_scope(credentials):
            rows = await fetch_fmp_rows("index-list")
        prepared = [row for row in (_index_list_row(row) for row in rows) if row is not None]
        return _require_usable(rows, prepared, "index-list")

    @staticmethod
    def transform_data(
        query: ConvexvalueAvailableIndicesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueAvailableIndicesData]]:
        del kwargs
        records = [ConvexvalueAvailableIndicesData.model_validate(row) for row in data]
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.symbol, reverse=False)


# --------------------------------------------------------------------------- #
# index_snapshots (FMP batch-index-quotes)
# --------------------------------------------------------------------------- #


class ConvexvalueIndexSnapshotsQueryParams(IndexSnapshotsQueryParams):
    """Index snapshots query (FMP ``batch-index-quotes`` with ``short=false``)."""

    __json_schema_extra__ = {"symbol": {"multiple_items_allowed": True}}

    region: str = Field(
        default="us",
        description="Standard region parameter (ignored by ConvexValue; FMP batch-index-quotes returns global "
        "indices — use symbol to filter).",
    )
    symbol: str | None = Field(
        default=None,
        description="Optional comma-separated index symbols to filter locally (e.g. ^GSPC,^NDX).",
    )
    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max index snapshots after the symbol sort. Default is all.",
    )

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def _validate_symbol(cls, value: Any) -> str | None:
        """Boundary check before any request: ``None`` keeps the full snapshot list;
        a given ``symbol`` must be a non-empty string whose comma-separated items are
        all non-blank (upper-cased). Bad values fail here instead of silently
        degrading the filter to the unfiltered upstream list."""
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ValueError("symbol must be a non-empty string")
        items = [part.strip() for part in value.split(",")]
        if any(not item for item in items):
            raise ValueError("symbol list contains a blank item")
        return ",".join(item.upper() for item in items)


class ConvexvalueIndexSnapshotsData(IndexSnapshotsData):
    """One index snapshot row."""

    exchange: str | None = Field(default=None, description="Exchange code.")
    year_high: float | None = Field(default=None, description="52-week high.")
    year_low: float | None = Field(default=None, description="52-week low.")
    ma50: float | None = Field(default=None, description="50-day moving average.")
    ma200: float | None = Field(default=None, description="200-day moving average.")
    timestamp: int | None = Field(default=None, description="Quote epoch timestamp (seconds).")


def _index_snapshot_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """One ``batch-index-quotes`` row -> standard record; missing symbol is malformed."""
    symbol = _text(row.get("symbol"))
    if symbol is None:
        return None
    return {
        "symbol": symbol,
        "name": _text(row.get("name")),
        "currency": _text(row.get("currency")),
        "price": as_float(row.get("price")),
        "open": as_float(row.get("open")),
        "high": as_float(row.get("dayHigh")),
        "low": as_float(row.get("dayLow")),
        "close": as_float(row.get("close")),
        "volume": as_int(row.get("volume")),
        "prev_close": as_float(row.get("previousClose")),
        "change": as_float(row.get("change")),
        "change_percent": _fraction(row.get("changePercentage")),
        "exchange": _text(row.get("exchange")),
        "year_high": as_float(row.get("yearHigh")),
        "year_low": as_float(row.get("yearLow")),
        "ma50": as_float(row.get("priceAvg50")),
        "ma200": as_float(row.get("priceAvg200")),
        "timestamp": as_int(row.get("timestamp")),
    }


class ConvexvalueIndexSnapshotsFetcher(
    Fetcher[ConvexvalueIndexSnapshotsQueryParams, list[ConvexvalueIndexSnapshotsData]]
):
    """Fetch index quote snapshots through ConvexValue (FMP ``batch-index-quotes``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueIndexSnapshotsQueryParams:
        return ConvexvalueIndexSnapshotsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueIndexSnapshotsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs, query
        with command_scope(credentials):
            rows = await fetch_fmp_rows("batch-index-quotes", short=False)
        prepared = [row for row in (_index_snapshot_row(row) for row in rows) if row is not None]
        return _require_usable(rows, prepared, "batch-index-quotes")

    @staticmethod
    def transform_data(
        query: ConvexvalueIndexSnapshotsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueIndexSnapshotsData]]:
        del kwargs
        filtered = data
        if query.symbol:
            wanted = {item for item in query.symbol.split(",") if item}
            filtered = [row for row in data if str(row.get("symbol") or "").upper() in wanted]
        records = [ConvexvalueIndexSnapshotsData.model_validate(row) for row in filtered]
        return finalize_rows(records, limit=query.limit, sort_key=lambda record: record.symbol, reverse=False)


# --------------------------------------------------------------------------- #
# index_search (FMP index-list, filtered locally)
# --------------------------------------------------------------------------- #


class ConvexvalueIndexSearchQueryParams(IndexSearchQueryParams):
    """Index search query (local filter over FMP ``index-list``)."""

    limit: int | None = Field(
        default=None,
        ge=1,
        description="Max matching indices after the symbol sort. Default is all.",
    )


class ConvexvalueIndexSearchData(IndexSearchData):
    """One matching index from ``index-list``."""

    exchange: str | None = Field(default=None, description="Exchange code.")
    currency: str | None = Field(default=None, description="Index currency.")


def _index_search_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """One ``index-list`` entry -> standard ``IndexSearchData`` record."""
    entry = _index_list_row(row)
    if entry is None:
        return None
    entry["name"] = entry["name"] or entry["symbol"]
    return entry


class ConvexvalueIndexSearchFetcher(Fetcher[ConvexvalueIndexSearchQueryParams, list[ConvexvalueIndexSearchData]]):
    """Search available indices through ConvexValue (FMP ``index-list``, filtered locally)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueIndexSearchQueryParams:
        return ConvexvalueIndexSearchQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueIndexSearchQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs, query
        with command_scope(credentials):
            return await fetch_fmp_rows("index-list")

    @staticmethod
    def transform_data(
        query: ConvexvalueIndexSearchQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueIndexSearchData]]:
        del kwargs
        usable = [row for row in (_index_search_row(row) for row in data) if row is not None]
        _require_usable(data, usable, "index-list")
        needle = (query.query or "").strip().casefold()
        if needle:
            if query.is_symbol:
                usable = [row for row in usable if needle in row["symbol"].casefold()]
            else:
                usable = [
                    row for row in usable if needle in row["symbol"].casefold() or needle in row["name"].casefold()
                ]
        usable.sort(key=lambda row: (row["symbol"].upper(), row["name"].casefold()))
        records = [ConvexvalueIndexSearchData.model_validate(row) for row in usable]
        return finalize_rows(records, limit=query.limit)


__all__ = [
    "ConvexvalueAvailableIndicesData",
    "ConvexvalueAvailableIndicesFetcher",
    "ConvexvalueAvailableIndicesQueryParams",
    "ConvexvalueEtfCountriesData",
    "ConvexvalueEtfCountriesFetcher",
    "ConvexvalueEtfCountriesQueryParams",
    "ConvexvalueEtfExposureData",
    "ConvexvalueEtfExposureFetcher",
    "ConvexvalueEtfExposureQueryParams",
    "ConvexvalueEtfHoldingsData",
    "ConvexvalueEtfHoldingsFetcher",
    "ConvexvalueEtfHoldingsQueryParams",
    "ConvexvalueEtfInfoData",
    "ConvexvalueEtfInfoFetcher",
    "ConvexvalueEtfInfoQueryParams",
    "ConvexvalueEtfSearchData",
    "ConvexvalueEtfSearchFetcher",
    "ConvexvalueEtfSearchQueryParams",
    "ConvexvalueEtfSectorsData",
    "ConvexvalueEtfSectorsFetcher",
    "ConvexvalueEtfSectorsQueryParams",
    "ConvexvalueIndexConstituentsData",
    "ConvexvalueIndexConstituentsFetcher",
    "ConvexvalueIndexConstituentsQueryParams",
    "ConvexvalueIndexSearchData",
    "ConvexvalueIndexSearchFetcher",
    "ConvexvalueIndexSearchQueryParams",
    "ConvexvalueIndexSnapshotsData",
    "ConvexvalueIndexSnapshotsFetcher",
    "ConvexvalueIndexSnapshotsQueryParams",
    "ConvexvalueNportDisclosureData",
    "ConvexvalueNportDisclosureFetcher",
    "ConvexvalueNportDisclosureQueryParams",
    "INDEX_ALIASES",
]
