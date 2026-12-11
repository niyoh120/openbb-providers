"""Core-extension router of the single-source ConvexValue package.

The public commands (``derivatives.options.chains``, ``news.company``, ``news.world``)
are carried by the shared official OpenBB V5 router and served by this
package's fetchers (``--provider convexvalue`` selects them). This router
exposes only the CV-exclusive queries as ``convexvalue.options.<command>``
and ``convexvalue.news.<command>``:

- ``convexvalue.options.{historical,open_close}``;
- ``convexvalue.options.query`` — a POST route (``sql``/``max_rows`` ride
  in the body, so SQL commas ``,`` and semicolons ``;`` pass through the
  official CLI/SDK verbatim; GET parameter validation would reject them);
- ``convexvalue.options.screen`` — a POST route (structured arrays in the
  body: ``columns``, ``extra_filters``; the same body works through the
  official CLI literals, in-process calls and ``--server batch``);
- ``convexvalue.news.{press_releases,forex,crypto,articles}``.

The native CV chain answer is retired: the chain is served exclusively
through the official ``OptionsChainsData`` model on the shared command.
No command asks the user for a ``--feed``: the feed is the command itself.
"""

from openbb_core.app.model.command_context import CommandContext
from openbb_core.app.model.obbject import OBBject
from openbb_core.app.provider_interface import ExtraParams, ProviderChoices, StandardParams
from openbb_core.app.query import Query
from openbb_core.app.router import Router

from .models.option_query import ConvexvalueOptionsQueryFetcher, ConvexvalueOptionsQueryQueryParams
from .models.option_screener import ConvexvalueOptionsScreenerFetcher, ConvexvalueOptionsScreenerQueryParams
from .transport import command_scope

router = Router(prefix="", description="Single source: ConvexValue options data and FMP news.")

options_router = Router(prefix="", description="ConvexValue-only options commands.")


@options_router.command(model="ConvexvalueOptionBars")
async def historical(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get historical OHLCV bars for one option contract."""
    return await OBBject.from_query(Query(**locals()))


@options_router.command(model="ConvexvalueOptionDaily")
async def open_close(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get one option contract's single-day OHLCV."""
    return await OBBject.from_query(Query(**locals()))


@options_router.command(methods=["POST"])
async def query(params: ConvexvalueOptionsQueryQueryParams) -> OBBject:
    """Run a read-only SQL query against the options_snapshots table (POST body)."""
    with command_scope():
        result = await ConvexvalueOptionsQueryFetcher.fetch_data(params.model_dump())
    return OBBject(
        results=result.result,
        provider="convexvalue",
        extra={"results_metadata": result.metadata},
    )


@options_router.command(methods=["POST"])
async def screen(params: ConvexvalueOptionsScreenerQueryParams) -> OBBject:
    """Screen option contracts server-side (structured filters in a POST body)."""
    with command_scope():
        result = await ConvexvalueOptionsScreenerFetcher.fetch_data(params.model_dump())
    return OBBject(
        results=result.result,
        provider="convexvalue",
        extra={"results_metadata": result.metadata},
    )


news_router = Router(prefix="/news", description="ConvexValue-only news commands.")


@news_router.command(model="ConvexvalueNewsPressReleases")
async def press_releases(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get FMP press releases through ConvexValue (symbol feed or latest page)."""
    return await OBBject.from_query(Query(**locals()))


@news_router.command(model="ConvexvalueNewsForex")
async def forex(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get FMP forex news through ConvexValue (pair feed or latest page)."""
    return await OBBject.from_query(Query(**locals()))


@news_router.command(model="ConvexvalueNewsCrypto")
async def crypto(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get FMP crypto news through ConvexValue (pair feed or latest page)."""
    return await OBBject.from_query(Query(**locals()))


@news_router.command(model="ConvexvalueNewsArticles")
async def articles(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get FMP editorial articles through ConvexValue (page/limit only)."""
    return await OBBject.from_query(Query(**locals()))


router.include_router(router=options_router, prefix="/options")
router.include_router(router=news_router)

equity_router = Router(prefix="/equity", description="ConvexValue-only equity commands.")


@equity_router.command(model="ConvexvalueEquityLookup")
async def lookup(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Look up equity identifiers via FMP search-cik / search-cusip / search-isin / search-exchange-variants."""
    return await OBBject.from_query(Query(**locals()))


router.include_router(router=equity_router)

ownership_router = Router(prefix="/ownership", description="ConvexValue-only institutional ownership commands.")


@ownership_router.command(model="ConvexvalueOwnershipHolders")
async def holders(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get institutional holders breakdown for a symbol via FMP extract-analytics/holder."""
    return await OBBject.from_query(Query(**locals()))


@ownership_router.command(model="ConvexvalueOwnershipFilings")
async def filings(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get latest institutional 13F ownership filings via FMP institutional-ownership/latest."""
    return await OBBject.from_query(Query(**locals()))


router.include_router(router=ownership_router)
