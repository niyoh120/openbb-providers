"""Single-source ConvexValue provider: options data and FMP news.

The provider is registered through the ``openbb_provider_extension`` entry
point (``convexvalue``); ``openbb_convexvalue.routes`` exposes the CV-only
commands. Every command answers with ConvexValue data or fails with
ConvexValue's own error: nothing here routes to another source, and FMP
equity prices are deliberately not part of this package.

Fetcher registry: the three shared standard models (``OptionsChains``,
``CompanyNews``, ``WorldNews``) serve the public commands; the CV-only
queries keep their internal unique models (``ConvexvalueOptionBars`` etc.),
exposed through the ``convexvalue`` router's ``options``/``news`` sub-routers
(``convexvalue.options.{historical,open_close,query,screen}`` and
``convexvalue.news.{press_releases,forex,crypto,articles}`` — the eight
CV-exclusive commands). The chain itself is served only through the official
``OptionsChainsData`` model; no native-row chain command exists.
"""

from openbb_core.provider.abstract.provider import Provider

from .models import (
    CompanyNewsFetcher,
    ConvexvalueNewsArticlesFetcher,
    ConvexvalueNewsCryptoFetcher,
    ConvexvalueNewsForexFetcher,
    ConvexvalueNewsPressReleasesFetcher,
    ConvexvalueOptionBarsFetcher,
    ConvexvalueOptionDailyFetcher,
    ConvexvalueOptionsQueryFetcher,
    ConvexvalueOptionsScreenerFetcher,
    OptionsChainsFetcher,
    WorldNewsFetcher,
)

provider = Provider(
    name="convexvalue",
    description="Single source: ConvexValue options data and FMP news through its proxy.",
    credentials=["api_key", "api_base_url"],
    fetcher_dict={
        # shared standard models (public commands: derivatives.options.chains, news.company, news.world)
        "OptionsChains": OptionsChainsFetcher,
        "CompanyNews": CompanyNewsFetcher,
        "WorldNews": WorldNewsFetcher,
        # CV-only commands (convexvalue.options.* / convexvalue.news.*)
        "ConvexvalueOptionBars": ConvexvalueOptionBarsFetcher,
        "ConvexvalueOptionDaily": ConvexvalueOptionDailyFetcher,
        "ConvexvalueOptionQuery": ConvexvalueOptionsQueryFetcher,
        "ConvexvalueOptionScreen": ConvexvalueOptionsScreenerFetcher,
        # per-feed CV-only news commands (the feed is the command, not a flag)
        "ConvexvalueNewsPressReleases": ConvexvalueNewsPressReleasesFetcher,
        "ConvexvalueNewsForex": ConvexvalueNewsForexFetcher,
        "ConvexvalueNewsCrypto": ConvexvalueNewsCryptoFetcher,
        "ConvexvalueNewsArticles": ConvexvalueNewsArticlesFetcher,
    },
)
