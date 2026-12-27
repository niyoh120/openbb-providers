"""Standalone OpenBB V5 extension: TDX quotes, historical bars, search and futures (openbb_tdx).

The upstream adapter lives in :mod:`openbb_tdx.adapter` (a plain HTTP
consumer of the local tdx-api service); OpenBB fetchers/models live in
:mod:`openbb_tdx.models`. Installing this wheel registers the ``tdx``
provider (lowercase source name) whose fetchers serve the shared official
standard models -- ``EquityQuote``, ``EquityHistorical``, ``EquitySearch``,
``EtfHistorical``, ``IndexHistorical`` and ``FuturesHistorical`` -- so the
official shared commands (``equity.price.quote``, ``equity.price.historical``,
``equity.search``, ``etf.historical``, ``index.price.historical``,
``derivatives.futures.historical``) answer with ``--provider tdx``.
The ``tdx.futures.quote`` / ``tdx.futures.search`` exclusive routes are
mounted by the package's own core-extension router
(:mod:`openbb_tdx.routes`); futures quotes and search have no official
OpenBB V5 standard model, so they live under the provider namespace.
"""

from __future__ import annotations

from openbb_core.provider.abstract.provider import Provider

from .adapter import (
    FETCH_BUDGET_SECONDS,
    KLINE_TRUNCATED_LIMIT,
    KLINE_TRUNCATED_MAX_WINDOW_BARS,
    SERVICE_INTERVALS,
    SUPPORTED_INTERVALS,
    EmptyResponseError,
    KlineWindow,
    SourceError,
    TdxUpstream,
    infer_market,
    normalize_interval,
)
from .config import TdxSettings, tdx_settings
from .models import (
    DEFAULT_LOOKBACK_DAYS,
    TdxEquitySearchData,
    TdxEquitySearchFetcher,
    TdxEquitySearchQueryParams,
    TdxEtfHistoricalData,
    TdxEtfHistoricalFetcher,
    TdxEtfHistoricalQueryParams,
    TdxFuturesHistoricalData,
    TdxFuturesHistoricalFetcher,
    TdxFuturesHistoricalQueryParams,
    TdxFuturesQuoteData,
    TdxFuturesQuoteFetcher,
    TdxFuturesQuoteQueryParams,
    TdxFuturesSearchData,
    TdxFuturesSearchFetcher,
    TdxFuturesSearchQueryParams,
    TdxHistoricalData,
    TdxHistoricalFetcher,
    TdxHistoricalQueryParams,
    TdxIndexHistoricalData,
    TdxIndexHistoricalFetcher,
    TdxIndexHistoricalQueryParams,
    TdxQuoteData,
    TdxQuoteFetcher,
    TdxQuoteQueryParams,
    quote_has_market_data,
)

provider = Provider(
    name="tdx",
    description="TDX market data via the local tdx-api HTTP service (cn/hk/us equities, 1m-1M intervals).",
    credentials=["api_base_url", "api_key"],
    fetcher_dict={
        # Shared standard-model keys: the official commands answer with
        # --provider tdx.
        "EquityQuote": TdxQuoteFetcher,
        "EquityHistorical": TdxHistoricalFetcher,
        "EquitySearch": TdxEquitySearchFetcher,
        "EtfHistorical": TdxEtfHistoricalFetcher,
        "IndexHistorical": TdxIndexHistoricalFetcher,
        "FuturesHistorical": TdxFuturesHistoricalFetcher,
        # Exclusive routes carried by openbb_tdx.routes (tdx.futures.*):
        "TdxFuturesQuote": TdxFuturesQuoteFetcher,
        "TdxFuturesSearch": TdxFuturesSearchFetcher,
    },
)

__all__ = [
    "DEFAULT_LOOKBACK_DAYS",
    "FETCH_BUDGET_SECONDS",
    "KLINE_TRUNCATED_LIMIT",
    "KLINE_TRUNCATED_MAX_WINDOW_BARS",
    "KlineWindow",
    "SERVICE_INTERVALS",
    "SUPPORTED_INTERVALS",
    "SourceError",
    "EmptyResponseError",
    "TdxEquitySearchData",
    "TdxEquitySearchFetcher",
    "TdxEquitySearchQueryParams",
    "TdxEtfHistoricalData",
    "TdxEtfHistoricalFetcher",
    "TdxEtfHistoricalQueryParams",
    "TdxFuturesHistoricalData",
    "TdxFuturesHistoricalFetcher",
    "TdxFuturesHistoricalQueryParams",
    "TdxFuturesQuoteData",
    "TdxFuturesQuoteFetcher",
    "TdxFuturesQuoteQueryParams",
    "TdxFuturesSearchData",
    "TdxFuturesSearchFetcher",
    "TdxFuturesSearchQueryParams",
    "TdxHistoricalData",
    "TdxHistoricalFetcher",
    "TdxHistoricalQueryParams",
    "TdxIndexHistoricalData",
    "TdxIndexHistoricalFetcher",
    "TdxIndexHistoricalQueryParams",
    "TdxQuoteData",
    "TdxQuoteFetcher",
    "TdxQuoteQueryParams",
    "TdxSettings",
    "TdxUpstream",
    "infer_market",
    "normalize_interval",
    "provider",
    "quote_has_market_data",
    "tdx_settings",
]
