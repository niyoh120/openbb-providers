"""Single-source Finnhub provider: company and general news.

The provider is registered through the ``openbb_provider_extension`` entry
point as the lowercase ``finnhub`` source. Its fetchers register under the
shared official standard-model keys ``CompanyNews`` / ``WorldNews``, so the
public ``news.company`` / ``news.general`` commands (routes in the
``openbb-market-routers`` base package) answer with ``--provider finnhub``;
the feed is the command itself, and the public entry takes no ``--feed``
argument. Every answer carries Finnhub data or Finnhub's own (redacted) error: nothing
here routes to another source.
"""

from openbb_core.provider.abstract.provider import Provider

from .models import CompanyNewsFetcher, WorldNewsFetcher

provider = Provider(
    name="finnhub",
    description="Single source: Finnhub company news (US symbols) and general headlines.",
    credentials=["api_key", "api_base_url"],
    fetcher_dict={
        # Shared standard-model keys: news.company / news.general with
        # --provider finnhub.
        "CompanyNews": CompanyNewsFetcher,
        "WorldNews": WorldNewsFetcher,
    },
)
