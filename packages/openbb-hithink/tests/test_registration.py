"""Registration invariants and OpenBB standard-model subclass contracts for openbb_hithink."""

from __future__ import annotations

from importlib.metadata import entry_points

import openbb_hithink as hithink_module
import pytest
from openbb_core.provider.standard_models.available_indices import AvailableIndicesData, AvailableIndicesQueryParams
from openbb_core.provider.standard_models.balance_sheet import BalanceSheetData, BalanceSheetQueryParams
from openbb_core.provider.standard_models.calendar_ipo import CalendarIpoData, CalendarIpoQueryParams
from openbb_core.provider.standard_models.cash_flow import CashFlowStatementData, CashFlowStatementQueryParams
from openbb_core.provider.standard_models.company_filings import CompanyFilingsData, CompanyFilingsQueryParams
from openbb_core.provider.standard_models.company_news import CompanyNewsData, CompanyNewsQueryParams
from openbb_core.provider.standard_models.equity_historical import EquityHistoricalData, EquityHistoricalQueryParams
from openbb_core.provider.standard_models.equity_quote import EquityQuoteData, EquityQuoteQueryParams
from openbb_core.provider.standard_models.equity_search import EquitySearchData, EquitySearchQueryParams
from openbb_core.provider.standard_models.etf_historical import EtfHistoricalData, EtfHistoricalQueryParams
from openbb_core.provider.standard_models.etf_holdings import EtfHoldingsData, EtfHoldingsQueryParams
from openbb_core.provider.standard_models.etf_info import EtfInfoData, EtfInfoQueryParams
from openbb_core.provider.standard_models.etf_search import EtfSearchData, EtfSearchQueryParams
from openbb_core.provider.standard_models.etf_sectors import EtfSectorsData, EtfSectorsQueryParams
from openbb_core.provider.standard_models.financial_ratios import FinancialRatiosData, FinancialRatiosQueryParams
from openbb_core.provider.standard_models.futures_historical import FuturesHistoricalData, FuturesHistoricalQueryParams
from openbb_core.provider.standard_models.futures_info import FuturesInfoData, FuturesInfoQueryParams
from openbb_core.provider.standard_models.futures_instruments import (
    FuturesInstrumentsData,
    FuturesInstrumentsQueryParams,
)
from openbb_core.provider.standard_models.historical_dividends import (
    HistoricalDividendsData,
    HistoricalDividendsQueryParams,
)
from openbb_core.provider.standard_models.historical_splits import HistoricalSplitsData, HistoricalSplitsQueryParams
from openbb_core.provider.standard_models.income_statement import IncomeStatementData, IncomeStatementQueryParams
from openbb_core.provider.standard_models.index_constituents import IndexConstituentsData, IndexConstituentsQueryParams
from openbb_core.provider.standard_models.index_historical import IndexHistoricalData, IndexHistoricalQueryParams
from openbb_core.provider.standard_models.index_snapshots import IndexSnapshotsData, IndexSnapshotsQueryParams
from openbb_core.provider.standard_models.key_metrics import KeyMetricsData, KeyMetricsQueryParams
from openbb_core.provider.standard_models.world_news import WorldNewsData, WorldNewsQueryParams

EXPECTED_STANDARD_BASES = {
    "EquityQuote": (EquityQuoteQueryParams, EquityQuoteData),
    "EquityHistorical": (EquityHistoricalQueryParams, EquityHistoricalData),
    "EquitySearch": (EquitySearchQueryParams, EquitySearchData),
    "IncomeStatement": (IncomeStatementQueryParams, IncomeStatementData),
    "BalanceSheet": (BalanceSheetQueryParams, BalanceSheetData),
    "CashFlowStatement": (CashFlowStatementQueryParams, CashFlowStatementData),
    "FinancialRatios": (FinancialRatiosQueryParams, FinancialRatiosData),
    "KeyMetrics": (KeyMetricsQueryParams, KeyMetricsData),
    "HistoricalDividends": (HistoricalDividendsQueryParams, HistoricalDividendsData),
    "HistoricalSplits": (HistoricalSplitsQueryParams, HistoricalSplitsData),
    "CompanyFilings": (CompanyFilingsQueryParams, CompanyFilingsData),
    "CalendarIpo": (CalendarIpoQueryParams, CalendarIpoData),
    "AvailableIndices": (AvailableIndicesQueryParams, AvailableIndicesData),
    "IndexConstituents": (IndexConstituentsQueryParams, IndexConstituentsData),
    "IndexSnapshots": (IndexSnapshotsQueryParams, IndexSnapshotsData),
    "IndexHistorical": (IndexHistoricalQueryParams, IndexHistoricalData),
    "EtfSearch": (EtfSearchQueryParams, EtfSearchData),
    "EtfInfo": (EtfInfoQueryParams, EtfInfoData),
    "EtfHistorical": (EtfHistoricalQueryParams, EtfHistoricalData),
    "EtfHoldings": (EtfHoldingsQueryParams, EtfHoldingsData),
    "EtfSectors": (EtfSectorsQueryParams, EtfSectorsData),
    "FuturesInstruments": (FuturesInstrumentsQueryParams, FuturesInstrumentsData),
    "FuturesInfo": (FuturesInfoQueryParams, FuturesInfoData),
    "FuturesHistorical": (FuturesHistoricalQueryParams, FuturesHistoricalData),
    "CompanyNews": (CompanyNewsQueryParams, CompanyNewsData),
    "WorldNews": (WorldNewsQueryParams, WorldNewsData),
}


def test_provider_identity_and_entry_points():
    assert hithink_module.provider.name == "hithink"
    assert hithink_module.provider.credentials == ["hithink_api_key", "hithink_base_url"]
    assert set(EXPECTED_STANDARD_BASES).issubset(hithink_module.provider.fetcher_dict)

    prov_eps = {ep.name: ep.value for ep in entry_points(group="openbb_provider_extension") if ep.name == "hithink"}
    core_eps = {ep.name: ep.value for ep in entry_points(group="openbb_core_extension") if ep.name == "hithink"}
    assert prov_eps == {"hithink": "openbb_hithink:provider"}
    assert core_eps == {"hithink": "openbb_hithink.routes:router"}


def test_all_26_shared_fetchers_extend_official_standard_models():
    for model_key, (std_q, std_d) in EXPECTED_STANDARD_BASES.items():
        fetcher = hithink_module.provider.fetcher_dict[model_key]
        assert fetcher.require_credentials is False, model_key
        assert issubclass(fetcher.query_params_type, std_q), model_key
        assert issubclass(fetcher.data_type, std_d), model_key


def test_all_exclusive_fetchers_have_concrete_query_and_data_types():
    for model_key, fetcher in hithink_module.EXCLUSIVE_FETCHERS.items():
        assert fetcher.require_credentials is False, model_key
        assert fetcher.endpoint_path.startswith("/api/"), model_key
        assert fetcher.query_params_type is not None, model_key
        assert fetcher.data_type is hithink_module.HithinkRecordData, model_key


def test_non_string_and_bare_numeric_symbols_are_rejected_before_http():
    quote_q = hithink_module.provider.fetcher_dict["EquityQuote"].query_params_type
    hist_q = hithink_module.provider.fetcher_dict["EquityHistorical"].query_params_type
    news_q = hithink_module.provider.fetcher_dict["CompanyNews"].query_params_type
    for bad in (600519, True, ["600519.SH"], "600519", "600519.US"):
        with pytest.raises(Exception):
            quote_q(symbol=bad)
        with pytest.raises(Exception):
            hist_q(symbol=bad)
        with pytest.raises(Exception):
            news_q(symbol=bad)


HITHINK_DOMAINS = ("meta", "a_share", "index", "hk_share", "fund", "futures", "options", "news", "dumps")


def test_all_89_exclusive_routes_carry_domain_qualified_operation_ids():
    """Every route's operation_id is exactly ``hithink_{domain}_{name}`` and globally unique.

    Regression: OpenBB's fallback derives the operation id from the defining
    module + function name only, so same-named commands in different domains
    collapsed into ``hithink_routes_<name>`` and triggered FastAPI's
    "Duplicate Operation ID" warning (futures/options ``intraday`` and
    ``session_timeline``, a_share/dumps ``adjustment_factors``).
    """
    from openbb_core.app.route_iter import iter_api_routes
    from openbb_hithink.routes import router

    routes = list(iter_api_routes(router.api_router))
    assert len(routes) == 89

    seen: dict[str, str] = {}
    domains = set()
    for route in routes:
        domain, name = route.path.strip("/").split("/", 1)
        domains.add(domain)
        # Exact expected id per route: hithink_{domain}_{name}.
        operation_id = getattr(route, "original_route", route).operation_id
        assert operation_id == f"hithink_{domain}_{name}", (route.path, operation_id)
        assert "routes" not in operation_id, operation_id  # old fallback never returns
        assert operation_id not in seen, f"duplicate operation_id {operation_id!r}"
        seen[operation_id] = route.path

    assert domains == set(HITHINK_DOMAINS)

    # The three previously colliding pairs keep domain-distinct ids.
    assert seen["hithink_futures_intraday"] == "/futures/intraday"
    assert seen["hithink_options_intraday"] == "/options/intraday"
    assert seen["hithink_futures_session_timeline"] == "/futures/session_timeline"
    assert seen["hithink_options_session_timeline"] == "/options/session_timeline"
    assert seen["hithink_a_share_adjustment_factors"] == "/a_share/adjustment_factors"
    assert seen["hithink_dumps_adjustment_factors"] == "/dumps/adjustment_factors"


def test_full_openapi_schema_has_unique_operation_ids_and_no_duplicate_warnings():
    """End-to-end: app.openapi() emits zero "Duplicate Operation ID" warnings
    and every operationId across the whole schema (shared routers included)
    is unique; the hithink exclusive ids appear in their expected form."""
    import warnings

    from openbb_core.api.rest_api import app

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        schema = app.openapi()

    duplicates = [str(x.message) for x in caught if "Duplicate Operation ID" in str(x.message)]
    assert not duplicates, duplicates

    operation_ids = [
        operation["operationId"]
        for path in schema["paths"].values()
        for operation in path.values()
        if isinstance(operation, dict) and "operationId" in operation
    ]
    assert len(operation_ids) == len(set(operation_ids)), "duplicate operationIds in schema"
    assert any(path.startswith("/api/v1/hithink/") for path in schema["paths"])
    assert "hithink_futures_intraday" in operation_ids
    assert "hithink_options_intraday" in operation_ids
    assert "hithink_a_share_adjustment_factors" in operation_ids
