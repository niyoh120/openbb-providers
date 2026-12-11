"""Registration invariants that hold from the source tree.

The provider entry point is what ``openbb-build`` needs: ``--provider tickflow``
selects this source through the registry, and the public commands
(``equity.price.quote``, ``equity.price.historical``, ``equity.search``,
``index.available``, ``index.snapshots``) are carried by the shared official
OpenBB V5 core extensions — this package mounts no namespace of its own. The
invariants here pin the coordination contract: lowercase source identity, the
shared standard-model keys, and the official-model subclass relationships.
"""

from __future__ import annotations

import openbb_tickflow as tickflow_module
import pytest
from openbb_core.provider.standard_models.available_indices import (
    AvailableIndicesData,
    AvailableIndicesQueryParams,
)
from openbb_core.provider.standard_models.equity_historical import EquityHistoricalData, EquityHistoricalQueryParams
from openbb_core.provider.standard_models.equity_quote import EquityQuoteData, EquityQuoteQueryParams
from openbb_core.provider.standard_models.equity_search import EquitySearchData, EquitySearchQueryParams
from openbb_core.provider.standard_models.index_snapshots import IndexSnapshotsData, IndexSnapshotsQueryParams
from openbb_tickflow.models import (
    TickflowAvailableIndicesData,
    TickflowAvailableIndicesFetcher,
    TickflowAvailableIndicesQueryParams,
    TickflowHistoricalData,
    TickflowHistoricalFetcher,
    TickflowHistoricalQueryParams,
    TickflowIndexSnapshotsData,
    TickflowIndexSnapshotsFetcher,
    TickflowIndexSnapshotsQueryParams,
    TickflowQuoteData,
    TickflowQuoteFetcher,
    TickflowSearchData,
    TickflowSearchFetcher,
    TickflowSearchQueryParams,
)
from openbb_tickflow.models import (
    TickflowQuoteQueryParams as PackageQuoteQuery,
)


def test_provider_registers_the_standard_models_under_a_lowercase_name():
    assert tickflow_module.provider.name == "tickflow"
    assert tickflow_module.provider.credentials == ["tickflow_api_key", "tickflow_base_url"]
    assert set(tickflow_module.provider.fetcher_dict) == {
        "EquityQuote",
        "EquityHistorical",
        "EquitySearch",
        "AvailableIndices",
        "IndexSnapshots",
    }
    assert tickflow_module.provider.fetcher_dict["EquityQuote"] is TickflowQuoteFetcher
    assert tickflow_module.provider.fetcher_dict["EquityHistorical"] is TickflowHistoricalFetcher
    assert tickflow_module.provider.fetcher_dict["EquitySearch"] is TickflowSearchFetcher
    assert tickflow_module.provider.fetcher_dict["AvailableIndices"] is TickflowAvailableIndicesFetcher
    assert tickflow_module.provider.fetcher_dict["IndexSnapshots"] is TickflowIndexSnapshotsFetcher


def test_settings_accept_openbb_credentials_without_env(monkeypatch):
    monkeypatch.delenv("TICKFLOW_API_KEY", raising=False)
    monkeypatch.delenv("TICKFLOW_BASE_URL", raising=False)
    settings = tickflow_module.tickflow_settings(
        {"tickflow_api_key": "cred-key", "tickflow_base_url": "http://127.0.0.1:9999"}
    )
    assert settings.api_key == "cred-key"
    assert settings.base_url == "http://127.0.0.1:9999"


def test_no_core_extension_namespace_is_mounted():
    """The shared command table carries the commands; no ``tickflow`` namespace."""
    from importlib.metadata import entry_points

    core_eps = {ep.name for ep in entry_points(group="openbb_core_extension") if ep.value.startswith("openbb_tickflow")}
    assert core_eps == set()


def test_query_and_row_models_extend_the_official_standard_models():
    assert issubclass(PackageQuoteQuery, EquityQuoteQueryParams)
    assert issubclass(TickflowHistoricalQueryParams, EquityHistoricalQueryParams)
    assert issubclass(TickflowSearchQueryParams, EquitySearchQueryParams)
    assert issubclass(TickflowAvailableIndicesQueryParams, AvailableIndicesQueryParams)
    assert issubclass(TickflowIndexSnapshotsQueryParams, IndexSnapshotsQueryParams)
    assert issubclass(TickflowQuoteData, EquityQuoteData)
    assert issubclass(TickflowHistoricalData, EquityHistoricalData)
    assert issubclass(TickflowSearchData, EquitySearchData)
    assert issubclass(TickflowAvailableIndicesData, AvailableIndicesData)
    assert issubclass(TickflowIndexSnapshotsData, IndexSnapshotsData)


def test_fetchers_carry_their_model_types():
    assert TickflowQuoteFetcher.query_params_type is PackageQuoteQuery
    assert TickflowHistoricalFetcher.query_params_type is TickflowHistoricalQueryParams
    assert TickflowSearchFetcher.query_params_type is TickflowSearchQueryParams
    assert TickflowAvailableIndicesFetcher.query_params_type is TickflowAvailableIndicesQueryParams
    assert TickflowIndexSnapshotsFetcher.query_params_type is TickflowIndexSnapshotsQueryParams


def test_non_string_symbol_is_rejected_before_any_request():
    """The CLI's literal_eval result (int) and other non-strings fail at the
    parameter layer; the standard's upper-casing validator would crash on an
    int with a bare AttributeError."""
    for rejected in (600519, True, ["AAPL"]):
        with pytest.raises(Exception):
            PackageQuoteQuery(symbol=rejected)
