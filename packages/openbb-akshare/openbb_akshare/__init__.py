"""Standalone OpenBB V5 extension: AKShare China A-share and HK market data plus CN macro (openbb_akshare).

The SDK-facing adapter lives in :mod:`openbb_akshare.adapter` (with symbol
helpers in :mod:`openbb_akshare.symbols` and interval mapping in
:mod:`openbb_akshare.intervals`); the search / futures / macro SDK surface
lives in :mod:`openbb_akshare.macro`. OpenBB fetchers live in
:mod:`openbb_akshare.models` (shared ``EquityQuote`` / ``EquityHistorical``)
and :mod:`openbb_akshare.standard_models` (``EquitySearch``,
``FuturesHistorical``, ``AvailableIndicators``, ``EconomicIndicators``,
``ConsumerPriceIndex``, ``GdpNominal``). Installing this wheel registers the
``akshare`` provider (lowercase source name) whose fetchers serve the shared
standard models, so the official commands (``equity.price.quote``,
``equity.price.historical``, ``equity.search``,
``derivatives.futures.historical``, ``economy.available_indicators``,
``economy.indicators``, ``economy.cpi``, ``economy.gdp.nominal``) answer with
``--provider akshare`` (the shared command routes live in the official OpenBB
V5 router packages this package depends on).
"""

from __future__ import annotations

from openbb_core.provider.abstract.provider import Provider

from .adapter import (
    AkshareUpstream,
    EmptyResponseError,
    SourceError,
    SourceSkippedError,
    akshare_enabled,
    hk_code,
)
from .intervals import is_intraday_interval, normalize_interval
from .macro import (
    DOMESTIC_FUTURES_EXCHANGES,
    MACRO_SERIES,
    fetch_equity_search,
    fetch_futures_price,
    fetch_macro_indicator,
    futures_exchange,
    futures_plain_code,
    is_china,
    macro_symbol_or_error,
    normalize_macro_date,
    parse_futures_expiration,
    sina_futures_symbol,
)
from .models import (
    AkshareHistoricalData,
    AkshareHistoricalFetcher,
    AkshareHistoricalQueryParams,
    AkshareQuoteData,
    AkshareQuoteFetcher,
    AkshareQuoteQueryParams,
    quote_has_market_data,
)
from .standard_models import (
    AkshareAvailableIndicatorsData,
    AkshareAvailableIndicatorsFetcher,
    AkshareAvailableIndicatorsQueryParams,
    AkshareConsumerPriceIndexData,
    AkshareConsumerPriceIndexFetcher,
    AkshareConsumerPriceIndexQueryParams,
    AkshareEconomicIndicatorsData,
    AkshareEconomicIndicatorsFetcher,
    AkshareEconomicIndicatorsQueryParams,
    AkshareEquitySearchData,
    AkshareEquitySearchFetcher,
    AkshareEquitySearchQueryParams,
    AkshareFuturesHistoricalData,
    AkshareFuturesHistoricalFetcher,
    AkshareFuturesHistoricalQueryParams,
    AkshareGdpNominalData,
    AkshareGdpNominalFetcher,
    AkshareGdpNominalQueryParams,
)

provider = Provider(
    name="akshare",
    description=(
        "AKShare market data: China A-share quotes and K-lines (1m-1M), Hong Kong snapshots and bars, "
        "domestic futures daily bars, A-share/HK symbol search, and China macro indicators "
        "(GDP/CPI/PPI/PMI/M0-M2/LPR/Shibor)."
    ),
    fetcher_dict={
        # The keys are the shared standard-model names: the official CLI routes
        # resolve them through ProviderInterface with --provider akshare.
        "EquityQuote": AkshareQuoteFetcher,
        "EquityHistorical": AkshareHistoricalFetcher,
        "EquitySearch": AkshareEquitySearchFetcher,
        "FuturesHistorical": AkshareFuturesHistoricalFetcher,
        "AvailableIndicators": AkshareAvailableIndicatorsFetcher,
        "EconomicIndicators": AkshareEconomicIndicatorsFetcher,
        "ConsumerPriceIndex": AkshareConsumerPriceIndexFetcher,
        "GdpNominal": AkshareGdpNominalFetcher,
    },
)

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
    "AkshareHistoricalData",
    "AkshareHistoricalFetcher",
    "AkshareHistoricalQueryParams",
    "AkshareQuoteData",
    "AkshareQuoteFetcher",
    "AkshareQuoteQueryParams",
    "AkshareUpstream",
    "DOMESTIC_FUTURES_EXCHANGES",
    "MACRO_SERIES",
    "SourceError",
    "SourceSkippedError",
    "EmptyResponseError",
    "akshare_enabled",
    "fetch_equity_search",
    "fetch_futures_price",
    "fetch_macro_indicator",
    "futures_exchange",
    "futures_plain_code",
    "hk_code",
    "is_china",
    "is_intraday_interval",
    "macro_symbol_or_error",
    "macro_catalogue_rows",
    "normalize_interval",
    "normalize_macro_date",
    "parse_futures_expiration",
    "provider",
    "quote_has_market_data",
    "sina_futures_symbol",
]
