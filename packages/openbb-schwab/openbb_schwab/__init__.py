"""Single-source Schwab provider: US quotes, price history and option chains.

The provider is registered through the ``openbb_provider_extension`` entry
point (``schwab``); the public commands (``equity.quote``,
``equity.historical``, ``options.chains``) are carried by the shared
``openbb_market_routers`` router. Nothing here routes to another source: a
request either answers with Schwab data or fails with Schwab's own error.
"""

from openbb_core.provider.abstract.provider import Provider

from .models import SchwabHistoricalFetcher, SchwabOptionsChainsFetcher, SchwabQuoteFetcher

provider = Provider(
    name="schwab",
    description="Single source: authorized schwab-api service (US quotes, price history, option chains).",
    credentials=["api_base_url", "api_key"],
    fetcher_dict={
        "EquityQuote": SchwabQuoteFetcher,
        "EquityHistorical": SchwabHistoricalFetcher,
        "OptionsChains": SchwabOptionsChainsFetcher,
    },
)
