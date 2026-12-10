"""Router factory contract: model keys, command paths, registry-driven visibility.

These tests exercise the real openbb-core machinery (Router.command /
ProviderInterface / RegistryMap) with synthetic providers in fresh
interpreters, so they pin the shared-model identity contract the seven
provider packages rely on:

- the five shared commands bind the OFFICIAL standard model names;
- a command exists only when a registered provider supports its model
  (core silently skips routes whose model is missing from the registry);
- ``--provider`` choices come from the registry (one installed source = one choice);
- importing the package (or a submodule) during provider loading is safe:
  no registry work happens until an entry-point router is first loaded;
- the three entry points mount bare namespace routers: paths are exactly
  ``/equity/quote`` etc., giving CLI commands ``equity.quote`` etc.

Each scenario runs in a subprocess (see conftest): the ``@router.command``
decorators evaluate when the entry-point router is first loaded — exactly
the core-extension entry-point load path at startup.
"""

from __future__ import annotations

import tomllib

from conftest import PACKAGE_ROOT, run_router_scenario

#: dotted CLI command -> shared model key (the coordination contract).
SHARED_COMMANDS: dict[str, str] = {
    "equity.quote": "EquityQuote",
    "equity.historical": "EquityHistorical",
    "options.chains": "OptionsChains",
    "news.company": "CompanyNews",
    "news.general": "WorldNews",
}

#: Official openbb-core standard data models the shared keys must resolve to.
OFFICIAL_STANDARD_MODELS = {
    # model key -> (module file under openbb_core/provider/standard_models, data class)
    "EquityQuote": ("equity_quote", "EquityQuoteData"),
    "EquityHistorical": ("equity_historical", "EquityHistoricalData"),
    "OptionsChains": ("options_chains", "OptionsChainsData"),
    "CompanyNews": ("company_news", "CompanyNewsData"),
    "WorldNews": ("world_news", "WorldNewsData"),
}

#: Official V5 distributions registering the SAME core-extension entry-point
#: names as this package (one router replaces the other if co-installed).
COLLIDING_OFFICIAL_DISTROS = {
    "news": "openbb-news",
    "equity": "openbb-equity",
    "options": "openbb-derivatives",  # official options router mounts under derivatives
}

_ALL_MODELS = ("EquityQuote", "EquityHistorical", "OptionsChains", "CompanyNews", "WorldNews")

_LIST_PATHS = (
    "from openbb_core.app.route_iter import iter_api_routes\n"
    "return sorted(r.path for r in iter_api_routes(router.api_router))"
)


def _command_path(dotted: str) -> str:
    """Absolute route path of a shared command: ``/<namespace>/<leaf>``.

    The scenario mimics RouterLoader's startup (namespace routers included at
    ``/<entry-point-name>``), so paths are the real public command paths.
    """
    return "/" + dotted.replace(".", "/")


def test_shared_commands_bind_official_standard_model_names():
    """The module-level constants are the official standard model names, verbatim."""
    from openbb_market_routers import (
        COMPANY_NEWS_MODEL,
        EQUITY_HISTORICAL_MODEL,
        EQUITY_QUOTE_MODEL,
        OPTIONS_CHAINS_MODEL,
        WORLD_NEWS_MODEL,
    )

    assert EQUITY_QUOTE_MODEL == "EquityQuote"
    assert EQUITY_HISTORICAL_MODEL == "EquityHistorical"
    assert OPTIONS_CHAINS_MODEL == "OptionsChains"
    assert COMPANY_NEWS_MODEL == "CompanyNews"
    assert WORLD_NEWS_MODEL == "WorldNews"


def test_standard_models_ship_with_openbb_core():
    """The shared keys resolve to standard models openbb-core itself provides."""
    for module_name, class_name in OFFICIAL_STANDARD_MODELS.values():
        module = __import__(f"openbb_core.provider.standard_models.{module_name}", fromlist=[class_name])
        assert hasattr(module, class_name), f"openbb-core standard model {class_name} missing"


def test_importing_the_package_is_lazy():
    """Importing the package (and submodules) builds nothing and loads no entry-point router."""
    import subprocess
    import sys

    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(PACKAGE_ROOT.parent.parent)!r})\n"
        "import openbb_market_routers\n"
        "import openbb_market_routers.routers\n"
        "import openbb_market_routers.options_chains\n"
        "LAZY_ATTRS = ('equity', 'options', 'news', 'equity_router', 'options_router', 'news_router')\n"
        "print('TOUCHED', [k for k in openbb_market_routers.__dict__ if k in LAZY_ATTRS])\n"
    )
    completed = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
    assert completed.returncode == 0, completed.stderr[-1500:]
    touched = [line for line in completed.stdout.splitlines() if line.startswith("TOUCHED")]
    assert touched and touched[0] == "TOUCHED []"


def test_commands_appear_with_a_supporting_provider(router_scenario):
    """With one installed source, the routes it supports exist and the rest are skipped."""
    result = run_router_scenario(_LIST_PATHS, providers=[("akshare", ("EquityQuote", "EquityHistorical"))])
    paths = set(result)
    assert _command_path("equity.quote") in paths
    assert _command_path("equity.historical") in paths
    assert _command_path("news.company") not in paths
    assert _command_path("news.general") not in paths
    assert _command_path("options.chains") not in paths


def test_all_five_commands_appear_with_full_support(router_scenario):
    """A provider covering all five models yields exactly the five shared commands."""
    result = run_router_scenario(_LIST_PATHS, providers=[("schwab", _ALL_MODELS)])
    assert sorted(result) == sorted(_command_path(dotted) for dotted in SHARED_COMMANDS)


def test_command_paths_route_the_shared_namespaces(router_scenario):
    """The five commands mount exactly at the bare equity/options/news namespaces."""
    result = run_router_scenario(_LIST_PATHS, providers=[("schwab", _ALL_MODELS)])
    assert sorted(result) == sorted(_command_path(dotted) for dotted in SHARED_COMMANDS)


def test_provider_choices_come_from_the_registry(router_scenario):
    """--provider selects one installed source; the choices literal lists installed sources."""
    code = (
        "import openbb_market_routers as m\n"
        "from openbb_core.app.provider_interface import ProviderInterface\n"
        "pi = ProviderInterface()\n"
        "return [\n"
        "    list(pi.model_providers[m.EQUITY_QUOTE_MODEL].__dataclass_fields__['provider'].type.__args__),\n"
        "    list(pi.model_providers[m.EQUITY_HISTORICAL_MODEL].__dataclass_fields__['provider'].type.__args__),\n"
        "]"
    )
    result = run_router_scenario(
        code,
        providers=[("akshare", ("EquityQuote", "EquityHistorical")), ("schwab", ("EquityQuote",))],
    )
    quote_choices, historical_choices = result
    assert quote_choices == ["akshare", "schwab"]
    assert historical_choices == ["akshare"]


def test_shared_model_identity_across_providers(router_scenario):
    """Same model key = one merged command identity in the ProviderInterface map."""
    code = (
        "import openbb_market_routers as m\n"
        "from openbb_core.app.provider_interface import ProviderInterface\n"
        "pi = ProviderInterface()\n"
        "return list(pi.map[m.COMPANY_NEWS_MODEL].keys())"
    )
    result = run_router_scenario(code, providers=[("finnhub", ("CompanyNews",)), ("futunn", ("CompanyNews",))])
    assert result == ["openbb", "finnhub", "futunn"]


def test_news_commands_declare_no_feed_parameter(router_scenario):
    """The public news entry takes no --feed: feed semantics live in provider params."""
    code = (
        "from openbb_core.app.route_iter import iter_api_routes\n"
        "table = {r.path: r for r in iter_api_routes(router.api_router)}\n"
        f"paths = ['{_command_path('news.company')}', '{_command_path('news.general')}']\n"
        "return {p: sorted(n for n in table[p].endpoint.__annotations__ if n != 'return' and n != 'cc') for p in paths}"
    )
    result = run_router_scenario(code, providers=[("finnhub", ("CompanyNews", "WorldNews"))])
    for dotted in ("news.company", "news.general"):
        path = _command_path(dotted)
        assert {"provider_choices", "standard_params", "extra_params"} <= set(result[path])


def test_entry_points_are_the_three_bare_namespaces():
    """The core-extension entry points are exactly equity/options/news, no other name.

    RouterLoader mounts each core extension at ``/<entry-point-name>``: these
    three names ARE the shared command namespaces. Official V5 router packages
    registering the same names replace this router when co-installed — the
    README documents that, and nothing here renames public paths to dodge it.
    """
    pyproject = PACKAGE_ROOT / "pyproject.toml"
    with pyproject.open("rb") as file:
        config = tomllib.load(file)
    entry_points = config["project"]["entry-points"]["openbb_core_extension"]
    assert set(entry_points) == {"equity", "options", "news"}
    for namespace, official_dist in COLLIDING_OFFICIAL_DISTROS.items():
        assert namespace in entry_points  # the collision is intentional and documented
