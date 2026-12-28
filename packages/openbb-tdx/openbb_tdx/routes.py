"""Core-extension router of the single-source TDX package.

The capabilities with an official OpenBB V5 standard model (``equity.price.quote``,
``equity.price.historical``, ``equity.search``, ``etf.historical``,
``index.price.historical``, ``derivatives.futures.historical``) are carried by
the shared official routers and served by this package's fetchers
(``--provider tdx`` selects them). This router exposes only the TDX-exclusive
futures queries as ``tdx.futures.quote`` and ``tdx.futures.search``:

OpenBB has no ``FuturesQuote`` standard model, and the official
``FuturesInstruments`` search model carries no query/is_symbol parameters that
map onto the tdx-api directory semantics (variety code / user symbol / Chinese
product name), so these two commands are defined on the provider namespace
with their own query/data models.

NOTE: Do NOT add ``from __future__ import annotations`` to this module.
OpenBB's ``SignatureInspector.validate_signature`` compares annotations against
the live ``CommandContext`` / ``ProviderChoices`` / ``StandardParams`` /
``ExtraParams`` / ``OBBject`` classes.

Each command carries an explicit ``operation_id`` of the form
``tdx_{domain}_{name}``: OpenBB's fallback derives the id solely from
``func.__module__ + func.__name__`` and ignores sub-router include prefixes.
"""

from openbb_core.app.model.command_context import CommandContext
from openbb_core.app.model.obbject import OBBject
from openbb_core.app.provider_interface import ExtraParams, ProviderChoices, StandardParams
from openbb_core.app.query import Query
from openbb_core.app.router import Router

router = Router(prefix="", description="Single source: TDX market data via the local tdx-api service.")

futures_router = Router(prefix="/futures", description="TDX-only futures commands (quote and search).")


@futures_router.command(model="TdxFuturesQuote", operation_id="tdx_futures_quote")
async def quote(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Get a TDX futures/SGE quote snapshot for one symbol (main continuous or month contract)."""
    return await OBBject.from_query(Query(**locals()))


@futures_router.command(model="TdxFuturesSearch", operation_id="tdx_futures_search")
async def search(
    cc: CommandContext,
    provider_choices: ProviderChoices,
    standard_params: StandardParams,
    extra_params: ExtraParams,
) -> OBBject:
    """Search TDX futures/SGE instruments by variety code, user symbol, or Chinese product name."""
    return await OBBject.from_query(Query(**locals()))


router.include_router(router=futures_router)
