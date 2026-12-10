"""Single-source Futu provider: HK/CN keyword news and Chinese flash news.

The provider is registered through the ``openbb_provider_extension`` entry
point as the lowercase ``futunn`` source. Its fetchers register under the
shared official standard-model keys ``CompanyNews`` / ``WorldNews``, so the
public ``news.company`` / ``news.general`` commands (routes in the
``openbb-market-routers`` base package) answer with ``--provider futunn``;
the feed is the command itself, and the public entry takes no ``--feed``
argument. Every answer carries Futu data or Futu's own (redacted) error: nothing here
routes to another source, and no other data type is part of this package.
The endpoints are public web APIs: the package holds no credential.
"""

from openbb_core.provider.abstract.provider import Provider

from .models import CompanyNewsFetcher, WorldNewsFetcher

provider = Provider(
    name="futunn",
    description="Single source: Futu (富途) keyword news for HK/CN symbols and the Chinese flash-news snapshot.",
    fetcher_dict={
        # Shared standard-model keys: news.company / news.general with
        # --provider futunn.
        "CompanyNews": CompanyNewsFetcher,
        "WorldNews": WorldNewsFetcher,
    },
)
