"""Registration invariants that hold from the source tree.

The provider entry point is what ``openbb-build`` needs: ``--provider akshare``
selects this source through the registry, and the public commands
(``equity.price.quote``, ``equity.price.historical``) are carried by the shared
official OpenBB V5 core extension — this package mounts no namespace of
its own. The invariants here pin the coordination contract: lowercase source
identity, the shared standard-model keys, and the official-model subclass
relationships.
"""

from __future__ import annotations

import openbb_akshare as akshare_module
import pytest
from openbb_akshare.models import (
    AkshareHistoricalData,
    AkshareHistoricalFetcher,
    AkshareHistoricalQueryParams,
    AkshareQuoteData,
    AkshareQuoteFetcher,
)
from openbb_akshare.models import (
    AkshareQuoteQueryParams as PackageQuoteQuery,
)
from openbb_core.provider.standard_models.equity_historical import EquityHistoricalData, EquityHistoricalQueryParams
from openbb_core.provider.standard_models.equity_quote import EquityQuoteData, EquityQuoteQueryParams


def test_provider_registers_the_standard_models_under_a_lowercase_name():
    assert akshare_module.provider.name == "akshare"
    assert set(akshare_module.provider.fetcher_dict) == {"EquityQuote", "EquityHistorical"}
    assert akshare_module.provider.fetcher_dict["EquityQuote"] is AkshareQuoteFetcher
    assert akshare_module.provider.fetcher_dict["EquityHistorical"] is AkshareHistoricalFetcher


def test_no_core_extension_namespace_is_mounted():
    """The shared command table carries the commands; no ``akshare`` namespace."""
    from importlib.metadata import entry_points

    core_eps = {ep.name for ep in entry_points(group="openbb_core_extension") if ep.value.startswith("openbb_akshare")}
    assert core_eps == set()


def test_query_and_row_models_extend_the_official_standard_models():
    assert issubclass(PackageQuoteQuery, EquityQuoteQueryParams)
    assert issubclass(AkshareHistoricalQueryParams, EquityHistoricalQueryParams)
    assert issubclass(AkshareQuoteData, EquityQuoteData)
    assert issubclass(AkshareHistoricalData, EquityHistoricalData)


def test_fetchers_carry_their_model_types():
    assert AkshareQuoteFetcher.query_params_type is PackageQuoteQuery
    assert AkshareHistoricalFetcher.query_params_type is AkshareHistoricalQueryParams


def test_non_string_symbol_is_rejected_before_any_request():
    """The CLI's literal_eval result (int) and other non-strings fail at the
    parameter layer; the standard's upper-casing validator would crash on an
    int with a bare AttributeError."""
    for rejected in (600519, True, ["600519.XSHG"]):
        with pytest.raises(Exception):
            PackageQuoteQuery(symbol=rejected)
