"""Single-source Schwab provider: US quotes, price history and option chains.

The provider is registered through the ``openbb_provider_extension`` entry
point (``schwab``); the public commands (``equity.price.quote``,
``equity.price.historical``, ``etf.historical``, ``index.price.historical``,
``derivatives.options.chains``) are carried by the shared official OpenBB V5
router. Nothing here routes to another source: a request either answers with
Schwab data or fails with Schwab's own error.
"""

from openbb_core.provider.abstract.provider import Provider

from .models import (
    SchwabEtfHistoricalFetcher,
    SchwabHistoricalFetcher,
    SchwabIndexHistoricalFetcher,
    SchwabOptionsChainsFetcher,
    SchwabQuoteFetcher,
)

provider = Provider(
    name="schwab",
    description="Single source: authorized schwab-api service (US quotes, price history, option chains).",
    credentials=["api_base_url", "api_key"],
    fetcher_dict={
        "EquityQuote": SchwabQuoteFetcher,
        "EquityHistorical": SchwabHistoricalFetcher,
        "EtfHistorical": SchwabEtfHistoricalFetcher,
        "IndexHistorical": SchwabIndexHistoricalFetcher,
        "OptionsChains": SchwabOptionsChainsFetcher,
    },
)
