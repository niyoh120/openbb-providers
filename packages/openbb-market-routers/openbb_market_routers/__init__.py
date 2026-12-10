"""openbb-market-routers: shared V5 command routers over the standard models.

Importing this package is side-effect-free: the entry-point router objects
resolve lazily through module ``__getattr__`` (PEP 562). Provider packages
import submodules of this package (e.g. ``openbb_market_routers.options_chains``)
while OpenBB builds its provider registry; a registry access at import time
would re-enter ``ProviderInterface()`` on a half-initialized provider module.

The three core-extension entry points (``equity`` / ``options`` / ``news``,
see ``pyproject.toml``; the ``<name>_router`` aliases resolve to the same
objects) each load a bare namespace router (``prefix=""``), so the CLI
commands are exactly ``equity.quote`` / ``equity.historical`` /
``options.chains`` / ``news.company`` / ``news.general``.
"""

from typing import Any

_ENTRY_POINT_NAMES: tuple[str, ...] = ("equity", "news", "options")

#: Attribute names resolvable as entry-point targets: the plain namespace name
#: (``equity``) and the explicit router alias (``equity_router``). Both build
#: the namespace router on first access; pyproject entry points may use either.
_ENTRY_POINT_ATTRS: frozenset[str] = frozenset(_ENTRY_POINT_NAMES)
_ENTRY_POINT_ROUTER_ATTRS: frozenset[str] = frozenset(f"{name}_router" for name in _ENTRY_POINT_NAMES)

_MODEL_KEY_ATTRS: frozenset[str] = frozenset(
    {
        "COMPANY_NEWS_MODEL",
        "EQUITY_HISTORICAL_MODEL",
        "EQUITY_QUOTE_MODEL",
        "OPTIONS_CHAINS_MODEL",
        "WORLD_NEWS_MODEL",
    }
)


def __getattr__(name: str) -> Any:
    """Resolve the entry-point routers and model-key constants on first access (PEP 562)."""
    if name in _MODEL_KEY_ATTRS or name in _ENTRY_POINT_ROUTER_ATTRS:
        from . import routers as _routers_module

        if name in _MODEL_KEY_ATTRS:
            value = getattr(_routers_module, name)
            globals()[name] = value
            return value
        namespace = name.removesuffix("_router")
        value = getattr(openbb_market_routers_entrypoint_module(), namespace)
        globals()[name] = value
        return value
    if name in _ENTRY_POINT_ATTRS:
        from . import routers as _routers_module

        builder = getattr(_routers_module, f"build_{name}_router")
        router = builder()
        globals()[name] = router
        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def openbb_market_routers_entrypoint_module() -> Any:
    """Return this module (helper for alias resolution; kept trivial for clarity)."""
    import sys

    return sys.modules[__name__]


def __dir__() -> list[str]:
    """Expose the lazy attributes to introspection."""
    return sorted(set(globals()) | _ENTRY_POINT_ATTRS | _ENTRY_POINT_ROUTER_ATTRS | _MODEL_KEY_ATTRS)


__all__ = sorted(_ENTRY_POINT_ATTRS | _ENTRY_POINT_ROUTER_ATTRS | _MODEL_KEY_ATTRS)
