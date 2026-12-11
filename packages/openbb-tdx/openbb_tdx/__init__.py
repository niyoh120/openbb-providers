"""Standalone OpenBB V5 extension: TDX quotes and historical bars (openbb_tdx).

The upstream adapter lives in :mod:`openbb_tdx.adapter` (a plain HTTP
consumer of the local tdx-api service); OpenBB fetchers/models live in
:mod:`openbb_tdx.models`. Installing this wheel registers the ``tdx``
provider (lowercase source name) whose fetchers serve the shared
``EquityQuote`` / ``EquityHistorical`` standard models, so the official
``equity.price.quote`` / ``equity.price.historical`` commands answer with
``--provider tdx`` (the shared command routes live in the
official OpenBB V5 router package this package depends on).
"""

from __future__ import annotations

from openbb_core.provider.abstract.provider import Provider

from .adapter import (
    DEFAULT_KLINE_COUNT,
    FETCH_BUDGET_SECONDS,
    KLINE_MAX_PAGES,
    SERVICE_INTERVALS,
    SUPPORTED_INTERVALS,
    EmptyResponseError,
    SourceError,
    TdxUpstream,
    infer_market,
    normalize_interval,
)
from .config import TdxSettings, tdx_settings
from .models import (
    DEFAULT_LOOKBACK_DAYS,
    TdxHistoricalData,
    TdxHistoricalFetcher,
    TdxHistoricalQueryParams,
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
        # Shared standard-model keys: equity.price.quote / equity.price.historical with
        # --provider tdx.
        "EquityQuote": TdxQuoteFetcher,
        "EquityHistorical": TdxHistoricalFetcher,
    },
)

__all__ = [
    "DEFAULT_KLINE_COUNT",
    "DEFAULT_LOOKBACK_DAYS",
    "FETCH_BUDGET_SECONDS",
    "KLINE_MAX_PAGES",
    "SERVICE_INTERVALS",
    "SUPPORTED_INTERVALS",
    "SourceError",
    "EmptyResponseError",
    "TdxHistoricalData",
    "TdxHistoricalFetcher",
    "TdxHistoricalQueryParams",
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
