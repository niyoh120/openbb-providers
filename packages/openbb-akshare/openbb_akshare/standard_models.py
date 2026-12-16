"""OpenBB fetchers over the AKShare extension surface (search, futures, macro).

Standard-model identity: each fetcher registers under the shared official V5
standard model (``EquitySearch`` / ``FuturesHistorical`` /
``AvailableIndicators`` / ``EconomicIndicators`` / ``ConsumerPriceIndex`` /
``GdpNominal``), so the official router packages' ``equity.search``,
``derivatives.futures.historical``, ``economy.available_indicators``,
``economy.indicators``, ``economy.cpi`` and ``economy.gdp.nominal`` commands
answer with ``--provider akshare``.

Query params subclass the official standard models. The executor passes
``{**standard_params, **filtered_extra_params}`` to ``transform_query``, so a
subclass field is the only place an extra parameter may live, and every
official field the CLI passes must be accepted here. Rows subclass the official
``*Data`` models; extra columns (``source``, ``open_interest`` …) ride the
standard ``Data`` ``extra="allow"`` config.

Single-source routing (the package carries no fallback to another provider):

- ``EquitySearch`` scans the A-share directory always and the HK main board
  when the query names HK or can match an HK listing (blank query, ``.HK``
  suffix, CJK text, or a short numeric code);
- ``FuturesHistorical`` serves daily bars for the five domestic commodity /
  financial exchanges with a 90-day default lookback;
- the macro fetchers serve China only: a non-China ``country`` (where the
  standard model has the field) fails with the source's own error instead of
  answering with another country's data.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Literal

from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.available_indicators import (
    AvailableIndicatorsData,
    AvailableIndicesQueryParams,
)
from openbb_core.provider.standard_models.consumer_price_index import (
    ConsumerPriceIndexData,
    ConsumerPriceIndexQueryParams,
)
from openbb_core.provider.standard_models.economic_indicators import (
    EconomicIndicatorsData,
    EconomicIndicatorsQueryParams,
)
from openbb_core.provider.standard_models.equity_search import (
    EquitySearchData,
    EquitySearchQueryParams,
)
from openbb_core.provider.standard_models.futures_historical import (
    FuturesHistoricalData,
    FuturesHistoricalQueryParams,
)
from openbb_core.provider.standard_models.gdp_nominal import GdpNominalData, GdpNominalQueryParams
from pydantic import Field, field_validator, model_validator

from . import macro
from .adapter import SourceError
from .intraday import market_today
from .symbols_contract import query_or_error

#: Calendar-day lookback for ``derivatives.futures.historical`` when the caller
#: omits ``start_date`` (the sina endpoint prints the whole history otherwise).
FUTURES_DEFAULT_LOOKBACK_DAYS = 90


# --------------------------------------------------------------------- #
# equity.search
# --------------------------------------------------------------------- #


class AkshareEquitySearchQueryParams(EquitySearchQueryParams):
    """AKShare equity search query (standard ``query``/``is_symbol`` pair)."""

    @field_validator("query", mode="before")
    @classmethod
    def _query_string(cls, value: Any) -> Any:
        """Reject non-string queries with the CLI pure-digit quoting hint."""
        return query_or_error(value, field_name="query")


class AkshareEquitySearchData(EquitySearchData):
    """One matched listing; A-share codes are bare (``600519``), HK codes carry
    the ``.HK`` suffix (``00700.HK``)."""

    source: str | None = Field(default=None, description="Data source (this source's extra column).")


class AkshareEquitySearchFetcher(Fetcher[AkshareEquitySearchQueryParams, list[AkshareEquitySearchData]]):
    """Fetcher for ``equity.search`` (A-share board + HK main board directories)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> AkshareEquitySearchQueryParams:
        return AkshareEquitySearchQueryParams(**params)

    @staticmethod
    async def aextract_data(query: AkshareEquitySearchQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del credentials, kwargs
        return await macro.fetch_equity_search(query.query, query.is_symbol)

    @staticmethod
    def transform_data(
        query: AkshareEquitySearchQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[AkshareEquitySearchData]:
        del query, kwargs
        return [AkshareEquitySearchData.model_validate(row) for row in data]


# --------------------------------------------------------------------- #
# derivatives.futures.historical
# --------------------------------------------------------------------- #


class AkshareFuturesHistoricalQueryParams(FuturesHistoricalQueryParams):
    """AKShare futures daily-bars query (domestic exchanges only)."""

    interval: Literal["1d"] = Field(default="1d", description="Price interval; this source serves daily bars only.")

    @model_validator(mode="after")
    def validate_range(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("start_date comes after end_date")
        return self


class AkshareFuturesHistoricalData(FuturesHistoricalData):
    """One futures daily bar; a null OHLC cell keeps the rest of the row.

    The standard requires ``close``; sina prints the whole bar for a traded
    day, so a missing close stays a malformed upstream (never null)."""

    symbol: str | None = Field(default=None, description="Requested symbol (this source's extra column).")
    open_interest: float | None = Field(default=None, description="Open interest (sina ``hold``).")
    settlement: float | None = Field(default=None, description="Settlement price (sina ``settle``).")
    source: str | None = Field(default=None, description="Data source (this source's extra column).")


class AkshareFuturesHistoricalFetcher(Fetcher[AkshareFuturesHistoricalQueryParams, list[AkshareFuturesHistoricalData]]):
    """Fetcher for ``derivatives.futures.historical`` (sina daily bars)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> AkshareFuturesHistoricalQueryParams:
        updated = dict(params)
        if updated.get("start_date") is None:
            anchor: Any = None
            end_date = updated.get("end_date")
            if isinstance(end_date, datetime):
                anchor = end_date.date()
            elif isinstance(end_date, date):
                anchor = end_date
            elif isinstance(end_date, str):
                try:
                    anchor = date.fromisoformat(end_date[:10])
                except ValueError:
                    anchor = None
            if anchor is None:
                # The domestic exchanges share the Asia/Shanghai clock.
                anchor = market_today(str(updated.get("symbol")))
            updated["start_date"] = anchor - timedelta(days=FUTURES_DEFAULT_LOOKBACK_DAYS)
        return AkshareFuturesHistoricalQueryParams(**updated)

    @staticmethod
    async def aextract_data(query: AkshareFuturesHistoricalQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del credentials, kwargs
        return await macro.fetch_futures_price(
            query.symbol,
            interval=query.interval,
            expiration=query.expiration,
            start_date=query.start_date,
            end_date=query.end_date,
        )

    @staticmethod
    def transform_data(
        query: AkshareFuturesHistoricalQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[AkshareFuturesHistoricalData]:
        del query, kwargs
        return [AkshareFuturesHistoricalData.model_validate(row) for row in data]


# --------------------------------------------------------------------- #
# economy.available_indicators
# --------------------------------------------------------------------- #


class AkshareAvailableIndicatorsQueryParams(AvailableIndicesQueryParams):
    """Available China macro indicators query (the official query has no fields)."""


class AkshareAvailableIndicatorsData(AvailableIndicatorsData):
    """One catalogue entry: the symbol feeds ``economy.indicators`` on this provider."""

    currency: str | None = Field(default=None, description="The currency, or unit, the data is based in.")
    source: str | None = Field(default=None, description="Data source (this source's extra column).")


class AkshareAvailableIndicatorsFetcher(
    Fetcher[AkshareAvailableIndicatorsQueryParams, list[AkshareAvailableIndicatorsData]]
):
    """Fetcher for ``economy.available_indicators`` (static China catalogue)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> AkshareAvailableIndicatorsQueryParams:
        return AkshareAvailableIndicatorsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: AkshareAvailableIndicatorsQueryParams, credentials, **kwargs
    ) -> list[dict[str, Any]]:
        del query, credentials, kwargs
        return macro_catalogue_rows()

    @staticmethod
    def transform_data(
        query: AkshareAvailableIndicatorsQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[AkshareAvailableIndicatorsData]:
        del query, kwargs
        return [AkshareAvailableIndicatorsData.model_validate(row) for row in data]


def macro_catalogue_rows() -> list[dict[str, Any]]:
    """The static China indicator catalogue (one row per supported symbol)."""
    rows: list[dict[str, Any]] = []
    for symbol in sorted(macro.MACRO_SERIES):
        _function, _column, frequency = macro.MACRO_SERIES[symbol]
        rows.append(
            {
                "symbol_root": symbol.removeprefix("CN_").split("_")[0],
                "symbol": symbol,
                "country": "china",
                "iso": "CHN",
                "description": macro.MACRO_SERIES_DESCRIPTIONS[symbol],
                "frequency": frequency,
                "currency": "CNY",
                "source": "akshare",
            }
        )
    return rows


# --------------------------------------------------------------------- #
# economy.indicators
# --------------------------------------------------------------------- #


class AkshareEconomicIndicatorsQueryParams(EconomicIndicatorsQueryParams):
    """Economic indicators query: one China series symbol (``CN_GDP``, …)."""

    @model_validator(mode="after")
    def _validate_symbol_and_country(self):
        macro.macro_symbol_or_error(self.symbol)
        if self.country is not None and not macro.is_china(self.country):
            raise ValueError(
                "akshare serves China macro indicators only; pass provider=oecd/imf for other countries "
                f"(got country={self.country!r})"
            )
        return self


class AkshareEconomicIndicatorsData(EconomicIndicatorsData):
    """One observation of a China macro series."""

    source: str | None = Field(default=None, description="Data source (this source's extra column).")


class AkshareEconomicIndicatorsFetcher(
    Fetcher[AkshareEconomicIndicatorsQueryParams, list[AkshareEconomicIndicatorsData]]
):
    """Fetcher for ``economy.indicators`` (China macro series)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> AkshareEconomicIndicatorsQueryParams:
        updated = dict(params)
        symbol = updated.get("symbol")
        if isinstance(symbol, str):
            updated["symbol"] = symbol.strip() or None
        return AkshareEconomicIndicatorsQueryParams(**updated)

    @staticmethod
    async def aextract_data(query: AkshareEconomicIndicatorsQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del credentials, kwargs
        return await macro.fetch_macro_indicator(
            query.symbol,
            start_date=query.start_date.isoformat() if query.start_date else None,
            end_date=query.end_date.isoformat() if query.end_date else None,
        )

    @staticmethod
    def transform_data(
        query: AkshareEconomicIndicatorsQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[AkshareEconomicIndicatorsData]:
        del query, kwargs
        return [AkshareEconomicIndicatorsData.model_validate(row) for row in data]


# --------------------------------------------------------------------- #
# economy.cpi
# --------------------------------------------------------------------- #


class AkshareConsumerPriceIndexQueryParams(ConsumerPriceIndexQueryParams):
    """CPI query: China only; ``transform`` re-declares this source's verified
    set inside the standard's ``str`` field."""

    transform: Literal["index", "yoy", "period"] = Field(
        default="yoy", description="Transformation of the CPI data (period = month-over-month)."
    )

    @model_validator(mode="after")
    def _validate_country(self):
        if not macro.is_china(self.country):
            raise ValueError(
                "akshare serves China CPI only; pass provider=oecd/fred/imf for other countries "
                f"(got country={self.country!r})"
            )
        return self


class AkshareConsumerPriceIndexData(ConsumerPriceIndexData):
    """One China CPI observation."""

    source: str | None = Field(default=None, description="Data source (this source's extra column).")


#: ``macro_china_cpi`` column per requested ``transform``.
_CPI_VALUE_COLUMNS: dict[str, str] = {
    "index": "全国-当月",
    "yoy": "全国-同比增长",
    "period": "全国-环比增长",
}


class AkshareConsumerPriceIndexFetcher(
    Fetcher[AkshareConsumerPriceIndexQueryParams, list[AkshareConsumerPriceIndexData]]
):
    """Fetcher for ``economy.cpi`` (China CPI, ``macro_china_cpi``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> AkshareConsumerPriceIndexQueryParams:
        return AkshareConsumerPriceIndexQueryParams(**params)

    @staticmethod
    async def aextract_data(query: AkshareConsumerPriceIndexQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del credentials, kwargs
        return await _fetch_cpi_rows(query.transform, query.frequency, query.start_date, query.end_date)

    @staticmethod
    def transform_data(
        query: AkshareConsumerPriceIndexQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[AkshareConsumerPriceIndexData]:
        del query, kwargs
        return [AkshareConsumerPriceIndexData.model_validate(row) for row in data]


async def _fetch_cpi_rows(
    transform: str,
    frequency: str,
    start_date: date | None,
    end_date: date | None,
) -> list[dict[str, Any]]:
    import akshare as ak

    macro.require_macro_enabled()
    function = getattr(ak, "macro_china_cpi", None)
    if function is None:
        raise SourceError("the installed akshare has no macro_china_cpi") from None
    frame = await macro.to_thread_frame(function)
    value_column = _CPI_VALUE_COLUMNS.get(transform, _CPI_VALUE_COLUMNS["index"])
    rows = macro.macro_frame_rows(frame, "CN_CPI_" + transform.upper(), "macro_china_cpi", value_column)
    normalized: list[dict[str, Any]] = []
    for row in rows:
        normalized.append(
            {
                "date": row["date"],
                "country": "china",
                "value": row["value"],
                "symbol": "CPI",
                "source": "akshare",
            }
        )
    if frequency == "annual":
        normalized = _aggregate_annual(normalized)
    if start_date or end_date:
        normalized = _filter_window(normalized, start_date, end_date)
    return normalized


def _aggregate_annual(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Monthly rows -> yearly means dated ``YYYY-12-31`` (the legacy contract;
    a year whose every value is null keeps a null value)."""
    by_year: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        day = row["date"]
        year = int(day[:4])
        by_year.setdefault(year, []).append(row)
    aggregated: list[dict[str, Any]] = []
    for year in sorted(by_year):
        values = [row.get("value") for row in by_year[year] if row.get("value") is not None]
        aggregated.append(
            {**by_year[year][-1], "date": f"{year}-12-31", "value": sum(values) / len(values) if values else None}
        )
    return aggregated


# --------------------------------------------------------------------- #
# economy.gdp.nominal
# --------------------------------------------------------------------- #


class AkshareGdpNominalQueryParams(GdpNominalQueryParams):
    """Nominal GDP query: China only (the standard model has no ``country``;
    the field is this source's extra)."""

    country: str | None = Field(
        default="china",
        description="Country name. akshare serves China (china/cn/中国) only; other countries use provider=oecd.",
    )

    @model_validator(mode="after")
    def _validate_country(self):
        if self.country is not None and not macro.is_china(self.country):
            raise ValueError(
                f"akshare serves China GDP only; pass provider=oecd for other countries (got country={self.country!r})"
            )
        return self


class AkshareGdpNominalData(GdpNominalData):
    """One quarterly China nominal GDP observation (100 million CNY)."""

    source: str | None = Field(default=None, description="Data source (this source's extra column).")


class AkshareGdpNominalFetcher(Fetcher[AkshareGdpNominalQueryParams, list[AkshareGdpNominalData]]):
    """Fetcher for ``economy.gdp.nominal`` (China nominal GDP, ``macro_china_gdp``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> AkshareGdpNominalQueryParams:
        updated = dict(params)
        if updated.get("country") is None:
            updated["country"] = "china"
        return AkshareGdpNominalQueryParams(**updated)

    @staticmethod
    async def aextract_data(query: AkshareGdpNominalQueryParams, credentials, **kwargs) -> list[dict[str, Any]]:
        del credentials, kwargs
        return await _fetch_gdp_rows(query.start_date, query.end_date)

    @staticmethod
    def transform_data(
        query: AkshareGdpNominalQueryParams, data: list[dict[str, Any]], **kwargs
    ) -> list[AkshareGdpNominalData]:
        del query, kwargs
        return [AkshareGdpNominalData.model_validate(row) for row in data]


async def _fetch_gdp_rows(start_date: date | None, end_date: date | None) -> list[dict[str, Any]]:
    rows = await macro.fetch_macro_indicator(
        "CN_GDP",
        start_date=start_date.isoformat() if start_date else None,
        end_date=end_date.isoformat() if end_date else None,
    )
    return [{"date": row["date"], "country": "china", "value": row["value"], "source": "akshare"} for row in rows]


__all__ = [
    "AkshareAvailableIndicatorsData",
    "AkshareAvailableIndicatorsFetcher",
    "AkshareAvailableIndicatorsQueryParams",
    "AkshareConsumerPriceIndexData",
    "AkshareConsumerPriceIndexFetcher",
    "AkshareConsumerPriceIndexQueryParams",
    "AkshareEconomicIndicatorsData",
    "AkshareEconomicIndicatorsFetcher",
    "AkshareEconomicIndicatorsQueryParams",
    "AkshareEquitySearchData",
    "AkshareEquitySearchFetcher",
    "AkshareEquitySearchQueryParams",
    "AkshareFuturesHistoricalData",
    "AkshareFuturesHistoricalFetcher",
    "AkshareFuturesHistoricalQueryParams",
    "AkshareGdpNominalData",
    "AkshareGdpNominalFetcher",
    "AkshareGdpNominalQueryParams",
    "macro_catalogue_rows",
]


def _filter_window(rows: list[dict[str, Any]], start_date: date | None, end_date: date | None) -> list[dict[str, Any]]:
    """Keep the rows inside the closed ``[start_date, end_date]`` ISO window."""
    return [
        row
        for row in rows
        if macro.in_date_window(
            row["date"],
            start_date.isoformat() if start_date else None,
            end_date.isoformat() if end_date else None,
        )
    ]
