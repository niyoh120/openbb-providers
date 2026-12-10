"""Registration invariants that hold from the source tree.

The provider entry point is what ``openbb-build`` needs: ``--provider finnhub``
selects this source through the registry, and the public commands
(``news.company``, ``news.general``) are carried by the shared
``openbb_market_routers`` core extension — this package mounts no namespace of
its own. The invariants here pin the coordination contract: lowercase source
identity, the shared standard-model keys, and the official-model subclass
relationships.
"""

from __future__ import annotations

import openbb_finnhub as finnhub_module
import pytest
from openbb_core.provider.standard_models.company_news import CompanyNewsData, CompanyNewsQueryParams
from openbb_core.provider.standard_models.world_news import WorldNewsData, WorldNewsQueryParams
from openbb_finnhub.models import CompanyNewsFetcher, CompanyNewsItem, WorldNewsFetcher, WorldNewsItem
from openbb_finnhub.models import CompanyNewsQueryParams as PackageCompanyQuery
from openbb_finnhub.models import WorldNewsQueryParams as PackageWorldQuery


def test_provider_registers_the_standard_models_under_a_lowercase_name():
    assert finnhub_module.provider.name == "finnhub"
    assert finnhub_module.provider.credentials == ["finnhub_api_key", "finnhub_api_base_url"]
    assert set(finnhub_module.provider.fetcher_dict) == {"CompanyNews", "WorldNews"}
    assert finnhub_module.provider.fetcher_dict["CompanyNews"] is CompanyNewsFetcher
    assert finnhub_module.provider.fetcher_dict["WorldNews"] is WorldNewsFetcher


def test_source_accepts_openbb_credentials_without_env(monkeypatch: pytest.MonkeyPatch):
    from openbb_finnhub import source as finnhub_source

    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    monkeypatch.delenv("FINNHUB_API_BASE_URL", raising=False)
    client = finnhub_source.get_source(
        {"finnhub_api_key": "cred-key", "finnhub_api_base_url": "http://127.0.0.1:9999/api/v1"}
    )
    assert client.enabled is True
    assert client.api_key == "cred-key"
    assert client.base_url == "http://127.0.0.1:9999/api/v1"


def test_no_core_extension_namespace_is_mounted():
    """The shared command table carries the commands; no ``finnhub`` namespace."""
    from importlib.metadata import entry_points

    core_eps = {ep.name for ep in entry_points(group="openbb_core_extension") if ep.value.startswith("openbb_finnhub")}
    assert core_eps == set()


def test_query_and_row_models_extend_the_official_standard_models():
    assert issubclass(PackageCompanyQuery, CompanyNewsQueryParams)
    assert issubclass(PackageWorldQuery, WorldNewsQueryParams)
    assert issubclass(CompanyNewsItem, CompanyNewsData)
    assert issubclass(WorldNewsItem, WorldNewsData)


def test_fetchers_carry_their_model_types():
    assert CompanyNewsFetcher.query_params_type is PackageCompanyQuery
    assert WorldNewsFetcher.query_params_type is PackageWorldQuery


def test_source_skips_without_a_token(monkeypatch: pytest.MonkeyPatch):
    from openbb_finnhub import source as finnhub_source

    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    assert finnhub_source.get_source().enabled is False


def test_non_string_symbol_is_rejected_before_any_request():
    """The CLI's literal_eval result (int) and other non-strings fail at the
    parameter layer; the standard's upper-casing validator would crash on an
    int with a bare AttributeError."""
    for rejected in (600519, True, ["AAPL"]):
        with pytest.raises(Exception):
            PackageCompanyQuery(symbol=rejected)
