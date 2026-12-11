"""Registration invariants that hold from the source tree.

The provider entry point is what ``openbb-build`` needs: ``--provider tdx``
selects this source through the registry for the shared official OpenBB V5
standard models (``equity.price.quote``, ``equity.price.historical``,
``equity.search``, ``etf.historical``, ``index.price.historical``,
``derivatives.futures.historical``), and the core-extension entry point
mounts the package's own ``tdx.futures.*`` namespace (quote and search have
no official standard model). The invariants here pin the coordination
contract: lowercase source identity, the shared standard-model keys, the
official-model subclass relationships, and the exclusive-route registration.
"""

from __future__ import annotations

import openbb_tdx as tdx_module
import pytest
from openbb_core.provider.standard_models.equity_historical import EquityHistoricalData, EquityHistoricalQueryParams
from openbb_core.provider.standard_models.equity_quote import EquityQuoteData, EquityQuoteQueryParams
from openbb_core.provider.standard_models.equity_search import EquitySearchData, EquitySearchQueryParams
from openbb_core.provider.standard_models.etf_historical import EtfHistoricalData, EtfHistoricalQueryParams
from openbb_core.provider.standard_models.futures_historical import (
    FuturesHistoricalData,
    FuturesHistoricalQueryParams,
)
from openbb_core.provider.standard_models.index_historical import IndexHistoricalData, IndexHistoricalQueryParams
from openbb_tdx.models import (
    TdxEquitySearchFetcher,
    TdxEtfHistoricalFetcher,
    TdxFuturesHistoricalFetcher,
    TdxFuturesQuoteData,
    TdxFuturesQuoteFetcher,
    TdxFuturesQuoteQueryParams,
    TdxFuturesSearchData,
    TdxFuturesSearchFetcher,
    TdxFuturesSearchQueryParams,
    TdxHistoricalFetcher,
    TdxIndexHistoricalFetcher,
    TdxQuoteData,
    TdxQuoteFetcher,
)
from openbb_tdx.models import (
    TdxQuoteQueryParams as PackageQuoteQuery,
)

SHARED_MODELS = {
    "EquityQuote": (TdxQuoteFetcher, EquityQuoteQueryParams, EquityQuoteData),
    "EquityHistorical": (TdxHistoricalFetcher, EquityHistoricalQueryParams, EquityHistoricalData),
    "EquitySearch": (TdxEquitySearchFetcher, EquitySearchQueryParams, EquitySearchData),
    "EtfHistorical": (TdxEtfHistoricalFetcher, EtfHistoricalQueryParams, EtfHistoricalData),
    "IndexHistorical": (TdxIndexHistoricalFetcher, IndexHistoricalQueryParams, IndexHistoricalData),
    "FuturesHistorical": (TdxFuturesHistoricalFetcher, FuturesHistoricalQueryParams, FuturesHistoricalData),
}
EXCLUSIVE_MODELS = {
    "TdxFuturesQuote": (TdxFuturesQuoteFetcher, TdxFuturesQuoteData),
    "TdxFuturesSearch": (TdxFuturesSearchFetcher, TdxFuturesSearchData),
}


def test_provider_registers_the_standard_models_under_a_lowercase_name():
    assert tdx_module.provider.name == "tdx"
    assert tdx_module.provider.credentials == ["tdx_api_base_url", "tdx_api_key"]
    assert set(tdx_module.provider.fetcher_dict) == set(SHARED_MODELS) | set(EXCLUSIVE_MODELS)
    for model_key, (fetcher, _q, _d) in SHARED_MODELS.items():
        assert tdx_module.provider.fetcher_dict[model_key] is fetcher, model_key
    for model_key, (fetcher, _d) in EXCLUSIVE_MODELS.items():
        assert tdx_module.provider.fetcher_dict[model_key] is fetcher, model_key


def test_core_extension_entry_point_mounts_the_futures_namespace():
    """The packaged entry point registers openbb_tdx.routes:router (tdx.futures.*).

    Asserted from pyproject.toml: the installed dist-info entry_points.txt is
    an installation artifact this suite must stay independent of.
    """
    import tomllib
    from pathlib import Path

    raw = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_bytes()
    entries = tomllib.loads(raw.decode())["project"]["entry-points"]
    assert entries["openbb_provider_extension"]["tdx"] == "openbb_tdx:provider"
    assert entries["openbb_core_extension"]["tdx"] == "openbb_tdx.routes:router"


def test_etf_index_derivatives_dependencies_are_declared():
    """The shared router packages (openbb-etf/index/derivatives) are declared."""
    import tomllib
    from pathlib import Path

    raw = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_bytes()
    deps = tomllib.loads(raw.decode())["project"]["dependencies"]
    for prefix in ("openbb-etf", "openbb-index", "openbb-derivatives"):
        assert any(dep.startswith(prefix) for dep in deps), prefix


def test_routes_expose_quote_and_search_under_futures():
    from openbb_core.app.route_iter import iter_api_routes
    from openbb_tdx.routes import router

    routes = {route.path: route.methods for route in iter_api_routes(router.api_router)}
    assert routes["/futures/quote"] == {"GET"}
    assert routes["/futures/search"] == {"GET"}


def test_exclusive_fetchers_carry_their_model_types():
    assert TdxFuturesQuoteFetcher.query_params_type is TdxFuturesQuoteQueryParams
    assert TdxFuturesQuoteFetcher.data_type is TdxFuturesQuoteData
    assert TdxFuturesSearchFetcher.query_params_type is TdxFuturesSearchQueryParams
    assert TdxFuturesSearchFetcher.data_type is TdxFuturesSearchData


def test_settings_accept_openbb_credentials_without_env(monkeypatch):
    monkeypatch.delenv("TDX_API_BASE_URL", raising=False)
    monkeypatch.delenv("TDX_API_KEY", raising=False)
    settings = tdx_module.tdx_settings({"tdx_api_base_url": "http://127.0.0.1:8011", "tdx_api_key": "cred-key"})
    assert settings.base_url == "http://127.0.0.1:8011"
    assert settings.api_key == "cred-key"


def test_query_and_row_models_extend_the_official_standard_models():
    for model_key, (_f, std_q, std_d) in SHARED_MODELS.items():
        fetcher = tdx_module.provider.fetcher_dict[model_key]
        assert issubclass(fetcher.query_params_type, std_q), model_key
        assert issubclass(fetcher.data_type, std_d), model_key
    assert issubclass(PackageQuoteQuery, EquityQuoteQueryParams)
    assert issubclass(TdxQuoteData, EquityQuoteData)


def test_exclusive_fetchers_do_not_claim_official_standard_models():
    """Quote/search ride the package's own models (no official standard exists)."""
    from openbb_core.provider.abstract.data import Data
    from openbb_core.provider.abstract.query_params import QueryParams

    for _fetcher, data_type in EXCLUSIVE_MODELS.values():
        assert issubclass(data_type, Data)
    assert issubclass(TdxFuturesQuoteQueryParams, QueryParams)
    assert issubclass(TdxFuturesSearchQueryParams, QueryParams)


def test_non_string_symbol_is_rejected_before_any_request():
    """The CLI's literal_eval result (int) and other non-strings fail at the
    parameter layer; the standard's upper-casing validator would crash on an
    int with a bare AttributeError."""
    for rejected in (600519, True, ["600519.XSHG"]):
        with pytest.raises(Exception):
            PackageQuoteQuery(symbol=rejected)
