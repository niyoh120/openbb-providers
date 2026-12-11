"""Standalone OpenBB V5 extension: TickFlow quotes and daily K-lines (openbb_tickflow).

The upstream adapter lives in :mod:`openbb_tickflow.adapter`; OpenBB fetchers
and models live in :mod:`openbb_tickflow.models`. Installing this wheel
registers the ``tickflow`` provider (lowercase source name) whose fetchers
serve the shared ``EquityQuote`` / ``EquityHistorical`` standard models, so
the official ``equity.price.quote`` / ``equity.price.historical`` commands answer with
``--provider tickflow`` (the shared command routes live in the
official OpenBB V5 router package this package depends on).
"""

from __future__ import annotations

from openbb_core.provider.abstract.provider import Provider

from .adapter import (
    DEFAULT_BASE_URL,
    EmptyResponseError,
    SourceError,
    SourceSkippedError,
    TickflowSettings,
    TickflowUpstream,
    tickflow_settings,
)
from .models import (
    TickflowHistoricalData,
    TickflowHistoricalFetcher,
    TickflowHistoricalQueryParams,
    TickflowQuoteData,
    TickflowQuoteFetcher,
    TickflowQuoteQueryParams,
    quote_has_market_data,
)

provider = Provider(
    name="tickflow",
    description="TickFlow market data: quotes and daily K-lines over China (SH/SZ), Hong Kong and US symbols.",
    credentials=["api_key", "base_url"],
    fetcher_dict={
        # Shared standard-model keys: equity.price.quote / equity.price.historical with
        # --provider tickflow.
        "EquityQuote": TickflowQuoteFetcher,
        "EquityHistorical": TickflowHistoricalFetcher,
    },
)

__all__ = [
    "DEFAULT_BASE_URL",
    "SourceError",
    "SourceSkippedError",
    "EmptyResponseError",
    "TickflowHistoricalData",
    "TickflowHistoricalFetcher",
    "TickflowHistoricalQueryParams",
    "TickflowQuoteData",
    "TickflowQuoteFetcher",
    "TickflowQuoteQueryParams",
    "TickflowSettings",
    "TickflowUpstream",
    "provider",
    "quote_has_market_data",
    "tickflow_settings",
]
