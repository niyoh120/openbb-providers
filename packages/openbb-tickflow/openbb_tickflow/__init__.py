"""Standalone OpenBB V5 extension: TickFlow quotes, daily K-lines, search and indices.

The upstream adapter lives in :mod:`openbb_tickflow.adapter`; OpenBB fetchers
and models live in :mod:`openbb_tickflow.models`. Installing this wheel
registers the ``tickflow`` provider (lowercase source name) whose fetchers
serve the shared ``EquityQuote`` / ``EquityHistorical`` / ``EquitySearch`` /
``AvailableIndices`` / ``IndexSnapshots`` standard models, so the official
``equity.price.quote`` / ``equity.price.historical`` / ``equity.search`` /
``index.available`` / ``index.snapshots`` commands answer with
``--provider tickflow`` (the shared command routes live in the
official OpenBB V5 router packages this package depends on).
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
    TickflowAvailableIndicesData,
    TickflowAvailableIndicesFetcher,
    TickflowAvailableIndicesQueryParams,
    TickflowHistoricalData,
    TickflowHistoricalFetcher,
    TickflowHistoricalQueryParams,
    TickflowIndexSnapshotsData,
    TickflowIndexSnapshotsFetcher,
    TickflowIndexSnapshotsQueryParams,
    TickflowQuoteData,
    TickflowQuoteFetcher,
    TickflowQuoteQueryParams,
    TickflowSearchData,
    TickflowSearchFetcher,
    TickflowSearchQueryParams,
    quote_has_market_data,
)

provider = Provider(
    name="tickflow",
    description=(
        "TickFlow market data: quotes and daily K-lines over China (SH/SZ), Hong Kong and US symbols, "
        "plus symbol search and the index directory / snapshots."
    ),
    credentials=["api_key", "base_url"],
    fetcher_dict={
        # Shared standard-model keys: equity.price.quote / equity.price.historical /
        # equity.search / index.available / index.snapshots with --provider tickflow.
        "EquityQuote": TickflowQuoteFetcher,
        "EquityHistorical": TickflowHistoricalFetcher,
        "EquitySearch": TickflowSearchFetcher,
        "AvailableIndices": TickflowAvailableIndicesFetcher,
        "IndexSnapshots": TickflowIndexSnapshotsFetcher,
    },
)

__all__ = [
    "DEFAULT_BASE_URL",
    "SourceError",
    "SourceSkippedError",
    "EmptyResponseError",
    "TickflowAvailableIndicesData",
    "TickflowAvailableIndicesFetcher",
    "TickflowAvailableIndicesQueryParams",
    "TickflowHistoricalData",
    "TickflowHistoricalFetcher",
    "TickflowHistoricalQueryParams",
    "TickflowIndexSnapshotsData",
    "TickflowIndexSnapshotsFetcher",
    "TickflowIndexSnapshotsQueryParams",
    "TickflowQuoteData",
    "TickflowQuoteFetcher",
    "TickflowQuoteQueryParams",
    "TickflowSearchData",
    "TickflowSearchFetcher",
    "TickflowSearchQueryParams",
    "TickflowSettings",
    "TickflowUpstream",
    "provider",
    "quote_has_market_data",
    "tickflow_settings",
]
