"""Registration invariants that hold from the source tree.

The provider entry point is what ``openbb-build`` needs: ``--provider tdx``
selects this source through the registry, and the public commands
(``equity.price.quote``, ``equity.price.historical``) are carried by the shared
official OpenBB V5 core extension — this package mounts no namespace of
its own. The invariants here pin the coordination contract: lowercase source
identity, the shared standard-model keys, and the official-model subclass
relationships.
"""

from __future__ import annotations

import openbb_tdx as tdx_module
import pytest
from openbb_core.provider.standard_models.equity_historical import EquityHistoricalData, EquityHistoricalQueryParams
from openbb_core.provider.standard_models.equity_quote import EquityQuoteData, EquityQuoteQueryParams
from openbb_tdx.models import (
    TdxHistoricalData,
    TdxHistoricalFetcher,
    TdxHistoricalQueryParams,
    TdxQuoteData,
    TdxQuoteFetcher,
)
from openbb_tdx.models import (
    TdxQuoteQueryParams as PackageQuoteQuery,
)


def test_provider_registers_the_standard_models_under_a_lowercase_name():
    assert tdx_module.provider.name == "tdx"
    assert tdx_module.provider.credentials == ["tdx_api_base_url", "tdx_api_key"]
    assert set(tdx_module.provider.fetcher_dict) == {"EquityQuote", "EquityHistorical"}
    assert tdx_module.provider.fetcher_dict["EquityQuote"] is TdxQuoteFetcher
    assert tdx_module.provider.fetcher_dict["EquityHistorical"] is TdxHistoricalFetcher


def test_settings_accept_openbb_credentials_without_env(monkeypatch):
    monkeypatch.delenv("TDX_API_BASE_URL", raising=False)
    monkeypatch.delenv("TDX_API_KEY", raising=False)
    settings = tdx_module.tdx_settings({"tdx_api_base_url": "http://127.0.0.1:8011", "tdx_api_key": "cred-key"})
    assert settings.base_url == "http://127.0.0.1:8011"
    assert settings.api_key == "cred-key"


def test_no_core_extension_namespace_is_mounted():
    """The shared command table carries the commands; no ``tdx`` namespace."""
    from importlib.metadata import entry_points

    core_eps = {ep.name for ep in entry_points(group="openbb_core_extension") if ep.value.startswith("openbb_tdx")}
    assert core_eps == set()


def test_query_and_row_models_extend_the_official_standard_models():
    assert issubclass(PackageQuoteQuery, EquityQuoteQueryParams)
    assert issubclass(TdxHistoricalQueryParams, EquityHistoricalQueryParams)
    assert issubclass(TdxQuoteData, EquityQuoteData)
    assert issubclass(TdxHistoricalData, EquityHistoricalData)


def test_fetchers_carry_their_model_types():
    assert TdxQuoteFetcher.query_params_type is PackageQuoteQuery
    assert TdxHistoricalFetcher.query_params_type is TdxHistoricalQueryParams


def test_non_string_symbol_is_rejected_before_any_request():
    """The CLI's literal_eval result (int) and other non-strings fail at the
    parameter layer; the standard's upper-casing validator would crash on an
    int with a bare AttributeError."""
    for rejected in (600519, True, ["600519.XSHG"]):
        with pytest.raises(Exception):
            PackageQuoteQuery(symbol=rejected)
