"""Standalone OpenBB V5 extension: AKShare A-share and HK market data (openbb_akshare).

The SDK-facing adapter lives in :mod:`openbb_akshare.adapter` (with symbol
helpers in :mod:`openbb_akshare.symbols` and interval mapping in
:mod:`openbb_akshare.intervals`); OpenBB fetchers and models live in
:mod:`openbb_akshare.models`. Installing this wheel registers the
``akshare`` provider (lowercase source name) whose fetchers serve the shared
``EquityQuote`` / ``EquityHistorical`` standard models, so the official
``equity.price.quote`` / ``equity.price.historical`` commands answer with
``--provider akshare`` (the shared command routes live in the
official OpenBB V5 router package this package depends on).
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
from .models import (
    AkshareHistoricalData,
    AkshareHistoricalFetcher,
    AkshareHistoricalQueryParams,
    AkshareQuoteData,
    AkshareQuoteFetcher,
    AkshareQuoteQueryParams,
    quote_has_market_data,
)

provider = Provider(
    name="akshare",
    description=(
        "AKShare market data: China A-share quotes and K-lines (1m-1M) plus Hong Kong "
        "snapshots, daily/weekly/monthly K-lines and minute bars."
    ),
    fetcher_dict={
        # The keys are the shared standard-model names: the CLI's
        # equity.price.quote / equity.price.historical routes resolve them through
        # ProviderInterface with --provider akshare.
        "EquityQuote": AkshareQuoteFetcher,
        "EquityHistorical": AkshareHistoricalFetcher,
    },
)

__all__ = [
    "AkshareHistoricalData",
    "AkshareHistoricalFetcher",
    "AkshareHistoricalQueryParams",
    "AkshareQuoteData",
    "AkshareQuoteFetcher",
    "AkshareQuoteQueryParams",
    "AkshareUpstream",
    "SourceError",
    "SourceSkippedError",
    "EmptyResponseError",
    "akshare_enabled",
    "hk_code",
    "is_intraday_interval",
    "normalize_interval",
    "provider",
    "quote_has_market_data",
]
