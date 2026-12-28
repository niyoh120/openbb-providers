"""Core-extension router of the single-source ConvexValue package.

Every command that has an official OpenBB V5 shared route is served exclusively
through that shared route (``--provider convexvalue``) — including
``news.{company,world}`` (all FMP news topics/feeds) and
``equity.ownership.major_holders``. This router exposes only the CV-exclusive
queries that have no official OpenBB V5 shared route:

- ``convexvalue.options.{historical,open_close}``;
- ``convexvalue.options.query`` — a POST route (``sql``/``max_rows`` ride
  in the body, so SQL commas ``,`` and semicolons ``;`` pass through the
  official CLI/SDK verbatim; GET parameter validation would reject them);
- ``convexvalue.options.screen`` — a POST route (structured arrays in the
  body: ``columns``, ``extra_filters``; the same body works through the
  official CLI literals, in-process calls and ``--server batch``);
- ``convexvalue.equity.lookup`` — exact CIK/CUSIP/ISIN/exchange-variant lookup;
- ``convexvalue.ownership.filings`` — cross-market latest 13F-HR filings stream;
- ``convexvalue.ownership.{beneficial_ownership,holder_performance,
  holder_industry_breakdown,industry_summary,fund_holders,fund_holders_search}`` —
  deep institutional ownership, 13F analytics and fund disclosures;
- ``convexvalue.market.{hours,holidays}`` — global exchange market hours and
  holiday calendars.

This router also mounts the valuation & financial-score commands under
``convexvalue.fundamental.*``: ``dcf``, ``custom_dcf``, ``owner_earnings``,
``enterprise_values`` and ``financial_scores`` (FMP ``/stable`` valuation
endpoints read through the CV proxy).

The native CV chain answer is retired: the chain is served exclusively
through the official ``OptionsChainsData`` model on the shared command.
No command asks the user for a ``--feed``: the feed is the command itself.

NOTE: Do NOT add ``from __future__ import annotations`` to this module.
OpenBB's ``SignatureInspector.validate_signature`` compares annotations against
the live ``CommandContext`` / ``ProviderChoices`` / ``StandardParams`` /
``ExtraParams`` / ``OBBject`` classes.

Every command also carries an explicit ``operation_id`` of the form
``convexvalue_{domain}_{name}``: OpenBB's fallback derives the id solely from
``func.__module__ + func.__name__`` and ignores sub-router include prefixes.
"""

from openbb_core.app.model.command_context import CommandContext
from openbb_core.app.model.obbject import OBBject
from openbb_core.app.provider_interface import ExtraParams, ProviderChoices, StandardParams
from openbb_core.app.query import Query
from openbb_core.app.router import Router

from .models.option_query import ConvexvalueOptionsQueryFetcher, ConvexvalueOptionsQueryQueryParams
from .models.option_screener import ConvexvalueOptionsScreenerFetcher, ConvexvalueOptionsScreenerQueryParams
from .transport import command_scope

router = Router(
    prefix="",
    description=("Single source: ConvexValue-exclusive options, lookup, ownership, market and fundamental commands."),
)

options_router = Router(prefix="", description="ConvexValue-only options commands.")


@options_router.command(model="ConvexvalueOptionBars", operation_id="convexvalue_options_historical")
async def historical(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get historical OHLCV bars for one option contract."""
    return await OBBject.from_query(Query(**locals()))


@options_router.command(model="ConvexvalueOptionDaily", operation_id="convexvalue_options_open_close")
async def open_close(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get one option contract's single-day OHLCV."""
    return await OBBject.from_query(Query(**locals()))


@options_router.command(methods=["POST"], operation_id="convexvalue_options_query")
async def query(params: ConvexvalueOptionsQueryQueryParams) -> OBBject:
    """Run a read-only SQL query against the options_snapshots table (POST body)."""
    with command_scope():
        result = await ConvexvalueOptionsQueryFetcher.fetch_data(params.model_dump())
    return OBBject(
        results=result.result,
        provider="convexvalue",
        extra={"results_metadata": result.metadata},
    )


@options_router.command(methods=["POST"], operation_id="convexvalue_options_screen")
async def screen(params: ConvexvalueOptionsScreenerQueryParams) -> OBBject:
    """Screen option contracts server-side (structured filters in a POST body)."""
    with command_scope():
        result = await ConvexvalueOptionsScreenerFetcher.fetch_data(params.model_dump())
    return OBBject(
        results=result.result,
        provider="convexvalue",
        extra={"results_metadata": result.metadata},
    )


router.include_router(router=options_router, prefix="/options")

equity_router = Router(prefix="/equity", description="ConvexValue-only equity commands.")


@equity_router.command(model="ConvexvalueEquityLookup", operation_id="convexvalue_equity_lookup")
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


@ownership_router.command(model="ConvexvalueOwnershipFilings", operation_id="convexvalue_ownership_filings")
async def filings(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get latest institutional 13F ownership filings via FMP institutional-ownership/latest."""
    return await OBBject.from_query(Query(**locals()))


@ownership_router.command(
    model="ConvexvalueBeneficialOwnership", operation_id="convexvalue_ownership_beneficial_ownership"
)
async def beneficial_ownership(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get one issuer's acquisition-of-beneficial-ownership filings via FMP."""
    return await OBBject.from_query(Query(**locals()))


@ownership_router.command(model="ConvexvalueHolderPerformance", operation_id="convexvalue_ownership_holder_performance")
async def holder_performance(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get one institution's holding-performance summaries via FMP (CIK-keyed)."""
    return await OBBject.from_query(Query(**locals()))


@ownership_router.command(
    model="ConvexvalueHolderIndustryBreakdown", operation_id="convexvalue_ownership_holder_industry_breakdown"
)
async def holder_industry_breakdown(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get one institution's industry breakdown for a 13F period via FMP (CIK-keyed)."""
    return await OBBject.from_query(Query(**locals()))


@ownership_router.command(model="ConvexvalueIndustrySummary", operation_id="convexvalue_ownership_industry_summary")
async def industry_summary(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get the market-wide industry summary for a 13F period via FMP."""
    return await OBBject.from_query(Query(**locals()))


@ownership_router.command(model="ConvexvalueFundHolders", operation_id="convexvalue_ownership_fund_holders")
async def fund_holders(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get one fund's latest disclosed holders via FMP funds/disclosure-holders-latest."""
    return await OBBject.from_query(Query(**locals()))


@ownership_router.command(
    model="ConvexvalueFundHoldersSearch", operation_id="convexvalue_ownership_fund_holders_search"
)
async def fund_holders_search(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Search fund entities by name via FMP funds/disclosure-holders-search."""
    return await OBBject.from_query(Query(**locals()))


market_router = Router(prefix="/market", description="ConvexValue-only market schedule commands.")


@market_router.command(model="ConvexvalueMarketHours", operation_id="convexvalue_market_hours")
async def hours(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get exchange market hours (one exchange, or every exchange) via FMP."""
    return await OBBject.from_query(Query(**locals()))


@market_router.command(model="ConvexvalueMarketHolidays", operation_id="convexvalue_market_holidays")
async def holidays(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get one exchange's holiday calendar via FMP holidays-by-exchange."""
    return await OBBject.from_query(Query(**locals()))


router.include_router(router=ownership_router)
router.include_router(router=market_router)

fundamental_router = Router(prefix="/fundamental", description="ConvexValue-only FMP valuation & financial scores.")


@fundamental_router.command(model="ConvexvalueDcf", operation_id="convexvalue_fundamental_dcf")
async def dcf(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get the DCF fair value for a symbol via FMP discounted-cash-flow (levered optional)."""
    return await OBBject.from_query(Query(**locals()))


@fundamental_router.command(model="ConvexvalueCustomDcf", operation_id="convexvalue_fundamental_custom_dcf")
async def custom_dcf(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get the custom-DCF projection for a symbol (optional assumption overrides, levered optional)."""
    return await OBBject.from_query(Query(**locals()))


@fundamental_router.command(model="ConvexvalueOwnerEarnings", operation_id="convexvalue_fundamental_owner_earnings")
async def owner_earnings(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get owner earnings per fiscal period for a symbol via FMP owner-earnings."""
    return await OBBject.from_query(Query(**locals()))


@fundamental_router.command(
    model="ConvexvalueEnterpriseValues", operation_id="convexvalue_fundamental_enterprise_values"
)
async def enterprise_values(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get the enterprise-value history for a symbol via FMP enterprise-values."""
    return await OBBject.from_query(Query(**locals()))


@fundamental_router.command(model="ConvexvalueFinancialScores", operation_id="convexvalue_fundamental_financial_scores")
async def financial_scores(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get the financial-scores snapshot (Altman Z, Piotroski F) via FMP financial-scores."""
    return await OBBject.from_query(Query(**locals()))


router.include_router(router=fundamental_router)
