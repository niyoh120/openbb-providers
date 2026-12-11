"""Registration invariants that hold from the source tree.

The provider entry point is what ``openbb-build`` needs: ``--provider akshare``
selects this source through the registry, and the public commands
(``equity.price.quote``, ``equity.price.historical``, ``equity.search``,
``derivatives.futures.historical``, ``economy.available_indicators``,
``economy.indicators``, ``economy.cpi``, ``economy.gdp.nominal``) are carried by
the shared official OpenBB V5 core extensions — this package mounts no namespace
of its own. The invariants here pin the coordination contract: lowercase source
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
from openbb_akshare.standard_models import (
    AkshareAvailableIndicatorsData,
    AkshareAvailableIndicatorsFetcher,
    AkshareConsumerPriceIndexData,
    AkshareConsumerPriceIndexFetcher,
    AkshareEconomicIndicatorsData,
    AkshareEconomicIndicatorsFetcher,
    AkshareEquitySearchData,
    AkshareEquitySearchFetcher,
    AkshareFuturesHistoricalData,
    AkshareFuturesHistoricalFetcher,
    AkshareGdpNominalData,
    AkshareGdpNominalFetcher,
)
from openbb_akshare.standard_models import (
    AkshareAvailableIndicatorsQueryParams as AkshareAvailableIndicatorsQuery,
)
from openbb_akshare.standard_models import (
    AkshareConsumerPriceIndexQueryParams as AkshareConsumerPriceIndexQuery,
)
from openbb_akshare.standard_models import (
    AkshareEconomicIndicatorsQueryParams as AkshareEconomicIndicatorsQuery,
)
from openbb_akshare.standard_models import (
    AkshareEquitySearchQueryParams as AkshareEquitySearchQuery,
)
from openbb_akshare.standard_models import (
    AkshareFuturesHistoricalQueryParams as AkshareFuturesHistoricalQuery,
)
from openbb_akshare.standard_models import (
    AkshareGdpNominalQueryParams as AkshareGdpNominalQuery,
)
from openbb_core.provider.standard_models.available_indicators import (
    AvailableIndicatorsData,
    AvailableIndicesQueryParams,
)
from openbb_core.provider.standard_models.consumer_price_index import (
    ConsumerPriceIndexData,
    ConsumerPriceIndexQueryParams,
)
from openbb_core.provider.standard_models.economic_indicators import (
    EconomicIndicatorsData,
    EconomicIndicatorsQueryParams,
)
from openbb_core.provider.standard_models.equity_historical import EquityHistoricalData, EquityHistoricalQueryParams
from openbb_core.provider.standard_models.equity_quote import EquityQuoteData, EquityQuoteQueryParams
from openbb_core.provider.standard_models.equity_search import EquitySearchData, EquitySearchQueryParams
from openbb_core.provider.standard_models.futures_historical import (
    FuturesHistoricalData,
    FuturesHistoricalQueryParams,
)
from openbb_core.provider.standard_models.gdp_nominal import GdpNominalData, GdpNominalQueryParams

#: The shared standard-model keys this provider serves.
EXPECTED_FETCHERS = {
    "EquityQuote",
    "EquityHistorical",
    "EquitySearch",
    "FuturesHistorical",
    "AvailableIndicators",
    "EconomicIndicators",
    "ConsumerPriceIndex",
    "GdpNominal",
}


def test_provider_registers_the_standard_models_under_a_lowercase_name():
    assert akshare_module.provider.name == "akshare"
    assert set(akshare_module.provider.fetcher_dict) == EXPECTED_FETCHERS
    assert akshare_module.provider.fetcher_dict["EquityQuote"] is AkshareQuoteFetcher
    assert akshare_module.provider.fetcher_dict["EquityHistorical"] is AkshareHistoricalFetcher
    assert akshare_module.provider.fetcher_dict["EquitySearch"] is AkshareEquitySearchFetcher
    assert akshare_module.provider.fetcher_dict["FuturesHistorical"] is AkshareFuturesHistoricalFetcher
    assert akshare_module.provider.fetcher_dict["AvailableIndicators"] is AkshareAvailableIndicatorsFetcher
    assert akshare_module.provider.fetcher_dict["EconomicIndicators"] is AkshareEconomicIndicatorsFetcher
    assert akshare_module.provider.fetcher_dict["ConsumerPriceIndex"] is AkshareConsumerPriceIndexFetcher
    assert akshare_module.provider.fetcher_dict["GdpNominal"] is AkshareGdpNominalFetcher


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
    assert issubclass(AkshareEquitySearchFetcher.query_params_type, EquitySearchQueryParams)
    assert issubclass(AkshareEquitySearchData, EquitySearchData)
    assert issubclass(AkshareFuturesHistoricalFetcher.query_params_type, FuturesHistoricalQueryParams)
    assert issubclass(AkshareFuturesHistoricalData, FuturesHistoricalData)
    # The official available-indicators QueryParams class is spelled ``AvailableIndicesQueryParams``.
    assert issubclass(AkshareAvailableIndicatorsFetcher.query_params_type, AvailableIndicesQueryParams)
    assert issubclass(AkshareAvailableIndicatorsData, AvailableIndicatorsData)
    assert issubclass(AkshareEconomicIndicatorsFetcher.query_params_type, EconomicIndicatorsQueryParams)
    assert issubclass(AkshareEconomicIndicatorsData, EconomicIndicatorsData)
    assert issubclass(AkshareConsumerPriceIndexFetcher.query_params_type, ConsumerPriceIndexQueryParams)
    assert issubclass(AkshareConsumerPriceIndexData, ConsumerPriceIndexData)
    assert issubclass(AkshareGdpNominalFetcher.query_params_type, GdpNominalQueryParams)
    assert issubclass(AkshareGdpNominalData, GdpNominalData)


def test_fetchers_carry_their_model_types():
    assert AkshareQuoteFetcher.query_params_type is PackageQuoteQuery
    assert AkshareHistoricalFetcher.query_params_type is AkshareHistoricalQueryParams
    assert AkshareEquitySearchFetcher.query_params_type is AkshareEquitySearchQuery
    assert AkshareFuturesHistoricalFetcher.query_params_type is AkshareFuturesHistoricalQuery
    assert AkshareAvailableIndicatorsFetcher.query_params_type is AkshareAvailableIndicatorsQuery
    assert AkshareEconomicIndicatorsFetcher.query_params_type is AkshareEconomicIndicatorsQuery
    assert AkshareConsumerPriceIndexFetcher.query_params_type is AkshareConsumerPriceIndexQuery
    assert AkshareGdpNominalFetcher.query_params_type is AkshareGdpNominalQuery


def test_non_string_symbol_is_rejected_before_any_request():
    """The CLI's literal_eval result (int) and other non-strings fail at the
    parameter layer; the standard's upper-casing validator would crash on an
    int with a bare AttributeError."""
    for rejected in (600519, True, ["600519.XSHG"]):
        with pytest.raises(Exception):
            PackageQuoteQuery(symbol=rejected)
