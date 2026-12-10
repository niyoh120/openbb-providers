"""Shared OpenBB V5 command routers for the openbb-<source> provider packages.

Each :class:`~openbb_core.app.router.Router` command below binds the
*official standard model name* (``EquityQuote``, ``EquityHistorical``,
``OptionsChains``, ``CompanyNews``, ``WorldNews``) instead of a per-source
model. OpenBB core resolves the model through
:class:`~openbb_core.app.provider_interface.ProviderInterface`, which is
built from the installed ``openbb_provider_extension`` entry points, so:

- a command only exists when at least one installed provider supports the
  model (core silently skips routes for unregistered models);
- ``--provider <source>`` selects exactly one installed provider (the
  provider choices literal is generated from the registry);
- the return annotation and injected parameter dataclasses are shared, so
  every provider for a model feeds the same command with the same data
  shape — no per-provider type identity for core to reconcile.

Entry-point/namespace contract: the package exposes three top-level core
extension entry points named exactly ``equity``, ``options`` and ``news``
(see ``pyproject.toml``). ``RouterLoader.from_extensions`` mounts each core
extension under ``/<entry-point-name>``, so the CLI commands are exactly the
bare shared namespaces ``equity.quote`` / ``equity.historical`` /
``options.chains`` / ``news.company`` / ``news.general``. The routers are
therefore built with ``prefix=""`` — the entry-point name provides the one
and only namespace level (no extra prefix, no repeated segment).

Import-order contract: importing this package (or any submodule) never
builds routers and never touches the provider registry — the package
``__init__`` is lazy (PEP 562) and the build functions are called only when
the entry-point attribute is first loaded. Provider packages import
submodules of this package (e.g. ``openbb_market_routers.options_chains``)
while the registry builds; a registry access at import time would re-enter
``ProviderInterface()`` on a half-initialized provider module.

No PEP 563 (``from __future__ import annotations``) here:
``Router.command → SignatureInspector.validate_signature`` compares
``func.__annotations__`` entries against the real dataclass objects
(``ProviderChoices``/``StandardParams``/``ExtraParams``); string annotations
would fail that comparison. This matches the official extension routers.

Coexistence with official OpenBB V5 routers: this package installs cleanly
next to ``openbb-cli==2.0.1`` alone. An official V5 router package that uses
the same entry-point name (``openbb-news`` registers ``news``; the official
equity router registers ``equity``) occupies the same core-extension slot —
with both installed, one router replaces the other (importlib metadata sorts
entry points by ``(name, value)`` and the last loaded wins). See the package
README for the verified behavior; nothing here renames public paths to dodge
that.

This package imports nothing from any ``openbb_<source>`` provider; it is a
pure consumer of the registry and stays installable (and inert) on its own.
"""

from openbb_core.app.model.command_context import CommandContext
from openbb_core.app.model.obbject import OBBject
from openbb_core.app.provider_interface import ExtraParams, ProviderChoices, StandardParams
from openbb_core.app.query import Query
from openbb_core.app.router import Router

__all__ = ["build_equity_router", "build_news_router", "build_options_router"]

#: Model keys are the official standard-model names; the seven provider
#: packages register their fetchers under these same keys so one command
#: serves every installed source.
EQUITY_QUOTE_MODEL = "EquityQuote"
EQUITY_HISTORICAL_MODEL = "EquityHistorical"
OPTIONS_CHAINS_MODEL = "OptionsChains"
COMPANY_NEWS_MODEL = "CompanyNews"
WORLD_NEWS_MODEL = "WorldNews"


def build_equity_router() -> Router:
    """Build the ``equity`` namespace router: ``equity.quote`` and ``equity.historical``.

    ``prefix=""`` — the entry-point name ``equity`` contributes the namespace.
    """
    router = Router(prefix="", description="Shared equity quotes and historical bars.")

    @router.command(model=EQUITY_QUOTE_MODEL)
    async def quote(
        cc: CommandContext,
        provider_choices: ProviderChoices,
        standard_params: StandardParams,
        extra_params: ExtraParams,
    ) -> OBBject:
        """Get the latest equity quote."""
        return await OBBject.from_query(Query(**locals()))

    @router.command(model=EQUITY_HISTORICAL_MODEL)
    async def historical(
        cc: CommandContext,
        provider_choices: ProviderChoices,
        standard_params: StandardParams,
        extra_params: ExtraParams,
    ) -> OBBject:
        """Get historical equity price bars."""
        return await OBBject.from_query(Query(**locals()))

    return router


def build_options_router() -> Router:
    """Build the ``options`` namespace router: ``options.chains``."""
    router = Router(prefix="", description="Shared options chains.")

    @router.command(model=OPTIONS_CHAINS_MODEL)
    async def chains(
        cc: CommandContext,
        provider_choices: ProviderChoices,
        standard_params: StandardParams,
        extra_params: ExtraParams,
    ) -> OBBject:
        """Get the complete options chain for a ticker."""
        return await OBBject.from_query(Query(**locals()))

    return router


def build_news_router() -> Router:
    """Build the ``news`` namespace router: ``news.company`` and ``news.general``."""
    router = Router(prefix="", description="Shared company and world news.")

    @router.command(model=COMPANY_NEWS_MODEL)
    async def company(
        cc: CommandContext,
        provider_choices: ProviderChoices,
        standard_params: StandardParams,
        extra_params: ExtraParams,
    ) -> OBBject:
        """Get news for one or more companies."""
        return await OBBject.from_query(Query(**locals()))

    @router.command(model=WORLD_NEWS_MODEL)
    async def general(
        cc: CommandContext,
        provider_choices: ProviderChoices,
        standard_params: StandardParams,
        extra_params: ExtraParams,
    ) -> OBBject:
        """Get the latest market news."""
        return await OBBject.from_query(Query(**locals()))

    return router
