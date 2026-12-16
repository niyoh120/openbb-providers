"""Unit tests for the TickFlow search / index-directory / index-snapshot fetchers.

Every request is simulated with the ``tickflow_harness`` MockTransport (echo
semantics: each ``/v1/quotes`` chunk is answered with the rows of its own
requested symbols). No network, no credentials, no .env reads.
"""

from __future__ import annotations

import openbb_tickflow.models as models_module
import pytest
from openbb_tickflow.adapter import SourceError, TickflowUpstream
from openbb_tickflow.models import (
    TickflowAvailableIndicesData,
    TickflowAvailableIndicesFetcher,
    TickflowIndexSnapshotsData,
    TickflowIndexSnapshotsFetcher,
    TickflowIndexSnapshotsQueryParams,
    TickflowSearchData,
    TickflowSearchFetcher,
    TickflowSearchQueryParams,
)


def make_adapter(**kwargs) -> TickflowUpstream:
    from tickflow_harness.http import make_transport

    return TickflowUpstream("https://api.tickflow.fixture.invalid", "fixture-key", transport=make_transport(**kwargs))


def use_adapter(monkeypatch, **kwargs) -> TickflowUpstream:
    adapter = make_adapter(**kwargs)
    monkeypatch.setattr(models_module, "TickflowUpstream", lambda *_a, **_k: adapter)
    return adapter


# --------------------------------------------------------------------------- #
# equity.search (EquitySearch)
# --------------------------------------------------------------------------- #


SEARCH_INSTRUMENTS = [
    {"symbol": "600519.SH", "name": "贵州茅台", "exchange": "SH", "region": "CN", "type": "stock"},
    {"symbol": "000001.SH", "name": "上证指数", "exchange": "SH", "region": "CN", "type": "index"},
]


@pytest.mark.asyncio
async def test_search_universe_walk_and_local_filter(monkeypatch):
    """A blank-matching query walks stock universes and filters locally, keeping relevance order."""
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": "CN_Stock", "category": "stock", "symbols": []}]},
        universe_details_payload={"data": {"CN_Stock": {"symbols": ["600519.SH", "000001.SH"]}}},
        instruments_payload={"data": SEARCH_INSTRUMENTS},
    )

    rows = await TickflowSearchFetcher.fetch_data({"query": "茅台"})

    assert [row.symbol for row in rows] == ["600519.XSHG"]  # index rows are filtered out
    row = rows[0]
    assert isinstance(row, TickflowSearchData)
    assert (row.name, row.exchange, row.currency, row.source) == ("贵州茅台", "XSHG", "CNY", "tickflow")


@pytest.mark.asyncio
async def test_search_is_symbol_posts_the_mapped_symbol(monkeypatch):
    """``is_symbol`` maps the query and reads it directly from /v1/instruments."""
    recorder: list = []
    use_adapter(monkeypatch, instruments_payload={"data": SEARCH_INSTRUMENTS[:1]}, recorder=recorder)

    rows = await TickflowSearchFetcher.fetch_data({"query": "600519.SH", "is_symbol": True})

    assert [row.symbol for row in rows] == ["600519.XSHG"]
    assert [entry for entry in recorder if entry[0] == "/v1/instruments"][0][2] == {"symbols": ["600519.SH"]}


@pytest.mark.asyncio
async def test_search_paging_slices_the_relevance_order(monkeypatch):
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": "US_Stock", "category": "stock", "symbols": []}]},
        universe_details_payload={"data": {"US_Stock": {"symbols": ["AAPL.US", "MSFT.US", "NVDA.US"]}}},
        instruments_payload={
            "data": [
                {"symbol": "AAPL.US", "name": "Apple", "exchange": "US", "region": "US", "type": "stock"},
                {"symbol": "MSFT.US", "name": "Microsoft", "exchange": "US", "region": "US", "type": "stock"},
                {"symbol": "NVDA.US", "name": "NVIDIA", "exchange": "US", "region": "US", "type": "stock"},
            ]
        },
    )

    rows = await TickflowSearchFetcher.fetch_data({"query": "", "offset": 1, "limit": 1})
    assert [row.symbol for row in rows] == ["MSFT"]

    rows = await TickflowSearchFetcher.fetch_data({"query": "", "offset": 0})
    assert [row.symbol for row in rows] == ["AAPL", "MSFT", "NVDA"]


def test_search_rejects_non_positive_limit_or_negative_offset():
    with pytest.raises(ValueError):
        TickflowSearchQueryParams(query="x", limit=0)
    with pytest.raises(ValueError):
        TickflowSearchQueryParams(query="x", offset=-1)


def test_search_query_must_be_a_string():
    """int/bool queries fail at the parameter layer with the CLI quoting hint."""
    from openbb_tickflow.symbols_contract import QUERY_HINT

    with pytest.raises(ValueError, match="query must be a string"):
        TickflowSearchQueryParams(query=600519)
    with pytest.raises(ValueError, match=QUERY_HINT):
        TickflowSearchQueryParams(query=True)
    assert TickflowSearchQueryParams(query="600519").query == "600519"


@pytest.mark.asyncio
async def test_search_int_query_sends_no_request(wire_log):
    """Validation fails before any tickflow upstream call is attempted."""
    with pytest.raises(Exception):
        await TickflowSearchFetcher.fetch_data({"query": 600519})
    assert wire_log() == []


@pytest.mark.asyncio
async def test_search_etf_universe_is_walked_and_alphabetic_us_symbol_stripped(monkeypatch):
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": "ETF_All", "category": "etf", "symbols": []}]},
        universe_details_payload={"data": {"ETF_All": {"symbols": ["SPY.US"]}}},
        instruments_payload={
            "data": [{"symbol": "SPY.US", "name": "SPDR S&P 500", "exchange": "US", "region": "US", "type": "etf"}]
        },
    )

    rows = await TickflowSearchFetcher.fetch_data({"query": "spdr"})
    assert [row.symbol for row in rows] == ["SPY"]  # US suffix stripped, exchange/currency filled
    assert (rows[0].exchange, rows[0].currency) == ("US", "USD")


@pytest.mark.asyncio
async def test_search_hk_digits_keep_the_short_form(monkeypatch):
    use_adapter(
        monkeypatch,
        instruments_payload={
            "data": [{"symbol": "39495.HK", "name": "Tencent", "exchange": "HK", "region": "HK", "type": "stock"}]
        },
    )

    rows = await TickflowSearchFetcher.fetch_data({"query": "39495.HK", "is_symbol": True})
    # The upstream's 5-digit HK code keeps its digits; the user-facing "700.HK" form is an input identity.
    assert [row.symbol for row in rows] == ["39495.HK"]


@pytest.mark.asyncio
async def test_search_no_equity_universe_is_a_legal_empty_result(monkeypatch):
    use_adapter(monkeypatch, universes_payload={"data": [{"id": "CN_Index", "category": "index"}]})
    assert await TickflowSearchFetcher.aextract_data(TickflowSearchQueryParams(query="x"), None) == []


@pytest.mark.asyncio
async def test_search_empty_universe_symbols_are_a_legal_empty_result(monkeypatch):
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": "CN_Stock", "category": "stock"}]},
        universe_details_payload={"data": {"CN_Stock": {"symbols": []}}},
    )
    assert await TickflowSearchFetcher.aextract_data(TickflowSearchQueryParams(query="x"), None) == []


# --------------------------------------------------------------------------- #
# index.available (AvailableIndices)
# --------------------------------------------------------------------------- #


AVAILABLE_PAYLOADS = dict(
    universes_payload={
        "data": [
            {"id": "CN_Index", "category": "index"},
            {"id": "CN_ETF", "category": "etf"},
            {"id": "US_Index", "category": "index"},
            {"id": "HK_Index", "category": "index"},
        ]
    },
    universe_details_payload={
        "data": {
            "CN_Index": {"symbols": ["000852.SH", "000300.SH"]},
            "US_Index": {"symbols": ["NDX.US"]},
            "HK_Index": {"symbols": ["HSTECH.HK"]},
        }
    },
    instruments_payload={
        "data": [
            {"symbol": "000852.SH", "name": "中证1000", "exchange": "SH", "region": "CN", "type": "index"},
            {"symbol": "000300.SH", "name": "沪深300", "exchange": "SH", "region": "CN", "type": "index"},
            {"symbol": "NDX.US", "name": "NASDAQ 100", "exchange": "US", "region": "US", "type": "index"},
            {"symbol": "HSTECH.HK", "name": "恒生科技指数", "exchange": "HK", "region": "HK", "type": "index"},
        ]
    },
)


@pytest.mark.asyncio
async def test_available_indices_reads_the_index_universes(monkeypatch):
    recorder: list = []
    use_adapter(monkeypatch, recorder=recorder, **AVAILABLE_PAYLOADS)

    rows = await TickflowAvailableIndicesFetcher.fetch_data({})

    assert [(row.symbol, row.exchange, row.currency, row.source) for row in rows] == [
        ("000852.XSHG", "XSHG", "CNY", "tickflow"),
        ("000300.XSHG", "XSHG", "CNY", "tickflow"),
        ("NDX", "US", "USD", "tickflow"),
        ("HSTECH", "HKEX", "HKD", "tickflow"),
    ]
    assert all(isinstance(row, TickflowAvailableIndicesData) for row in rows)
    # Wire form: only index universes are batched, and instruments are read once.
    assert [entry[0] for entry in recorder] == ["/v1/universes", "/v1/universes/batch", "/v1/instruments"]
    assert recorder[1][2] == {"ids": ["CN_Index", "US_Index", "HK_Index"]}
    assert recorder[2][2] == {"symbols": ["000852.SH", "000300.SH", "NDX.US", "HSTECH.HK"]}


@pytest.mark.asyncio
async def test_available_indices_universe_details_are_batched_by_fifty(monkeypatch):
    ids = [f"U{i}" for i in range(120)]
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": universe_id, "category": "index"} for universe_id in ids]},
        universe_details_payload={"data": {universe_id: {"symbols": [f"{universe_id}.IDX"]} for universe_id in ids}},
        instruments_payload={
            "data": [
                {"symbol": f"{universe_id}.IDX", "name": universe_id, "exchange": "US", "region": "US", "type": "index"}
                for universe_id in ids
            ]
        },
    )
    recorder: list = []
    adapter = make_adapter(
        universes_payload={"data": [{"id": universe_id, "category": "index"} for universe_id in ids]},
        universe_details_payload={"data": {universe_id: {"symbols": [f"{universe_id}.IDX"]} for universe_id in ids}},
        instruments_payload={
            "data": [
                {"symbol": f"{universe_id}.IDX", "name": universe_id, "exchange": "US", "region": "US", "type": "index"}
                for universe_id in ids
            ]
        },
        recorder=recorder,
    )
    monkeypatch.setattr(models_module, "TickflowUpstream", lambda *_a, **_k: adapter)

    rows = await TickflowAvailableIndicesFetcher.fetch_data({})
    assert len(rows) == 120
    batch_calls = [entry for entry in recorder if entry[0] == "/v1/universes/batch"]
    assert [len(entry[2]["ids"]) for entry in batch_calls] == [50, 50, 20]


@pytest.mark.asyncio
async def test_available_indices_without_index_category_is_empty(monkeypatch):
    use_adapter(monkeypatch, universes_payload={"data": [{"id": "CN_Stock", "category": "stock"}]})
    assert await TickflowAvailableIndicesFetcher.fetch_data({}) == []


@pytest.mark.asyncio
async def test_available_indices_with_empty_symbols_is_empty(monkeypatch):
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": "CN_Index", "category": "index"}]},
        universe_details_payload={"data": {"CN_Index": {"symbols": []}}},
    )
    assert await TickflowAvailableIndicesFetcher.fetch_data({}) == []


@pytest.mark.asyncio
async def test_available_indices_non_index_instruments_are_filtered(monkeypatch):
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": "CN_Index", "category": "index"}]},
        universe_details_payload={"data": {"CN_Index": {"symbols": ["000300.SH", "600519.SH"]}}},
        instruments_payload={
            "data": [
                {"symbol": "000300.SH", "name": "沪深300", "exchange": "SH", "region": "CN", "type": "index"},
                {"symbol": "600519.SH", "name": "贵州茅台", "exchange": "SH", "region": "CN", "type": "stock"},
            ]
        },
    )
    rows = await TickflowAvailableIndicesFetcher.fetch_data({})
    assert [row.symbol for row in rows] == ["000300.XSHG"]


@pytest.mark.asyncio
async def test_available_indices_duplicate_symbols_are_read_once(monkeypatch):
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": "A", "category": "index"}, {"id": "B", "category": "index"}]},
        universe_details_payload={"data": {"A": {"symbols": ["000300.SH"]}, "B": {"symbols": ["000300.SH"]}}},
        instruments_payload={
            "data": [{"symbol": "000300.SH", "name": "沪深300", "exchange": "SH", "region": "CN", "type": "index"}]
        },
    )
    rows = await TickflowAvailableIndicesFetcher.fetch_data({})
    assert [row.symbol for row in rows] == ["000300.XSHG"]


@pytest.mark.asyncio
async def test_available_indices_malformed_universes_are_a_redacted_error(monkeypatch):
    use_adapter(monkeypatch, universes_payload={"data": {"id": "A"}})
    with pytest.raises(SourceError, match="non-array data field"):
        await TickflowAvailableIndicesFetcher.fetch_data({})


@pytest.mark.asyncio
async def test_available_indices_malformed_universe_row_is_a_redacted_error(monkeypatch):
    use_adapter(monkeypatch, universes_payload={"data": [{"id": "A"}, "junk"]})
    with pytest.raises(SourceError, match="non-object row"):
        await TickflowAvailableIndicesFetcher.fetch_data({})


@pytest.mark.asyncio
async def test_available_indices_malformed_details_are_a_redacted_error(monkeypatch):
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": "A", "category": "index"}]},
        universe_details_payload={"data": ["not", "an", "object"]},
    )
    with pytest.raises(SourceError, match="non-object data field"):
        await TickflowAvailableIndicesFetcher.fetch_data({})


@pytest.mark.asyncio
async def test_available_indices_malformed_instruments_are_a_redacted_error(monkeypatch):
    use_adapter(
        monkeypatch,
        universes_payload={"data": [{"id": "A", "category": "index"}]},
        universe_details_payload={"data": {"A": {"symbols": ["000300.SH"]}}},
        instruments_payload={"data": [7]},
    )
    with pytest.raises(SourceError, match="non-object row"):
        await TickflowAvailableIndicesFetcher.fetch_data({})


# --------------------------------------------------------------------------- #
# index.snapshots (IndexSnapshots)
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_index_snapshots_default_region_uses_the_static_list_and_openbb_symbols(monkeypatch):
    """The default CN list is quoted in chunks of 5 and answered with OpenBB symbols."""
    recorder: list = []
    store = [
        {
            "symbol": "000001.SH",
            "region": "CN",
            "last_price": 4112.159,
            "prev_close": 4107.514,
            "open": 4107.297,
            "high": 4118.755,
            "low": 4100.966,
            "volume": 656912728,
            "ext": {"name": "上证指数", "change_pct": 0.00113085, "change_amount": 4.645},
        },
        {"symbol": "399006.SZ", "region": "CN", "last_price": 3162.5, "ext": {"name": "创业板指"}},
    ]
    use_adapter(monkeypatch, quote_data=store, recorder=recorder)

    rows = await TickflowIndexSnapshotsFetcher.fetch_data({"region": "cn"})

    # The store only answers the two symbols it knows; the rest of the default list is absent upstream.
    assert [row.symbol for row in rows] == ["000001.XSHG", "399006.XSHE"]
    assert all(isinstance(row, TickflowIndexSnapshotsData) for row in rows)
    first = rows[0]
    assert (first.name, first.currency) == ("上证指数", "CNY")
    assert first.price == 4112.159
    assert first.close == 4112.159
    assert first.volume == 656912728  # int, per the standard model
    assert first.change == 4.645
    assert first.change_percent == 0.00113085  # normalized (upstream fraction)
    assert first.source == "tickflow"
    # Wire form: quoted in chunks of 5 TickFlow suffix symbols.
    quoted = [entry[1]["symbols"].split(",") for entry in recorder if entry[0] == "/v1/quotes"]
    assert quoted[0] == ["000001.SH", "000016.SH", "000300.SH", "000905.SH", "000852.SH"]
    assert quoted[1] == ["399001.SZ", "399005.SZ", "399006.SZ", "399106.SZ"]


@pytest.mark.asyncio
async def test_index_snapshots_us_region_and_global_defaults(monkeypatch):
    store = [
        {"symbol": "SPX.US", "region": "US", "last_price": 6555.06, "ext": {"name": "S&P 500"}},
        {"symbol": "DJI.US", "region": "US", "last_price": 45630.5, "ext": {"name": "Dow"}},
        {"symbol": "IXIC.US", "region": "US", "last_price": 21897.0, "ext": {"name": "NASDAQ"}},
        {"symbol": "NDX.US", "region": "US", "last_price": 23800.0, "ext": {"name": "NASDAQ 100"}},
        {"symbol": "RUT.US", "region": "US", "last_price": 2480.0, "ext": {"name": "Russell 2000"}},
        {"symbol": "VIX.US", "region": "US", "last_price": 16.2, "ext": {"name": "VIX"}},
        {"symbol": "HSI.HK", "region": "HK", "last_price": 25912.51, "ext": {"name": "恒生指数"}},
    ]
    use_adapter(monkeypatch, quote_data=store)

    rows = await TickflowIndexSnapshotsFetcher.fetch_data({"region": "us"})
    assert [row.symbol for row in rows] == ["SPX", "DJI", "IXIC", "NDX", "RUT", "VIX"]

    # global quotes all three markets; the store only answers the 7 symbols it knows.
    rows = await TickflowIndexSnapshotsFetcher.fetch_data({"region": "global"})
    assert len(rows) == 7
    assert rows[0].symbol == "SPX"
    assert rows[-1].symbol == "HSI"


@pytest.mark.asyncio
async def test_index_snapshots_explicit_symbols_map_the_wire_form(monkeypatch):
    recorder: list = []
    use_adapter(
        monkeypatch,
        quote_data=[
            {
                "symbol": "000300.SH",
                "region": "CN",
                "last_price": 4112.159,
                "ext": {"name": "沪深300", "change_pct": 0.00113085},
            },
            {"symbol": "SPX.US", "region": "US", "last_price": 6555.06, "ext": {"name": "S&P 500"}},
        ],
        recorder=recorder,
    )

    rows = await TickflowIndexSnapshotsFetcher.fetch_data({"region": "us", "symbol": "000300.SH, SPX"})

    # Output symbols follow the query region (verified old-repo behavior): the CN symbol keeps
    # its TickFlow suffix under region=us, the alphabetic US symbol is stripped.
    assert [row.symbol for row in rows] == ["000300.SH", "SPX"]
    assert [row.currency for row in rows] == ["CNY", "USD"]
    wire = [entry[1]["symbols"] for entry in recorder if entry[0] == "/v1/quotes"]
    assert wire == ["000300.SH,SPX.US"]


@pytest.mark.asyncio
async def test_index_snapshots_accept_a_symbol_list_and_reject_a_blank_one():
    query = TickflowIndexSnapshotsFetcher.transform_query({"symbol": ["000300.SH", "SPX"]})
    assert query.symbol == "000300.SH,SPX"

    with pytest.raises(ValueError, match="must not be blank"):
        TickflowIndexSnapshotsQueryParams(symbol=", ,")


@pytest.mark.asyncio
async def test_index_snapshots_identifier_only_rows_are_dropped(monkeypatch):
    use_adapter(
        monkeypatch,
        quote_data=[
            {"symbol": "000300.SH", "region": "CN", "last_price": 4112.159, "ext": {"name": "沪深300"}},
            {"symbol": "399006.SZ", "region": "CN", "last_price": None, "ext": {"name": "创业板指"}},
        ],
    )

    rows = await TickflowIndexSnapshotsFetcher.fetch_data({"region": "cn", "symbol": "000300.SH,399006.SZ"})
    assert [row.symbol for row in rows] == ["000300.XSHG"]


@pytest.mark.asyncio
async def test_index_snapshots_empty_quote_answer_is_an_empty_result(monkeypatch):
    use_adapter(monkeypatch, quote_data=[])
    assert await TickflowIndexSnapshotsFetcher.fetch_data({"region": "cn"}) == []


@pytest.mark.asyncio
async def test_index_snapshots_non_integer_volume_is_a_redacted_error(monkeypatch):
    use_adapter(
        monkeypatch,
        quote_data=[
            {
                "symbol": "000300.SH",
                "region": "CN",
                "last_price": 4112.159,
                "volume": 656912728.5,
                "ext": {"name": "沪深300"},
            }
        ],
    )
    with pytest.raises(SourceError, match="non-integer volume"):
        await TickflowIndexSnapshotsFetcher.fetch_data({"region": "cn", "symbol": "000300.SH"})


@pytest.mark.asyncio
async def test_index_snapshots_missing_ext_reads_as_null_cells(monkeypatch):
    use_adapter(
        monkeypatch,
        quote_data=[{"symbol": "000300.SH", "region": "CN", "last_price": 4112.159}],
    )
    rows = await TickflowIndexSnapshotsFetcher.fetch_data({"region": "cn", "symbol": "000300.SH"})
    assert rows[0].name is None
    assert rows[0].change_percent is None
    assert rows[0].price == 4112.159


def test_index_snapshots_region_is_limited_to_supported_markets():
    with pytest.raises(ValueError):
        TickflowIndexSnapshotsQueryParams(region="eu")


@pytest.mark.asyncio
async def test_index_snapshots_hk_request_maps_the_wire_suffix(monkeypatch):
    recorder: list = []
    use_adapter(
        monkeypatch,
        quote_data=[
            {"symbol": "HSI.HK", "region": "HK", "last_price": 25912.51, "ext": {"name": "恒生指数"}},
            {"symbol": "00700.HK", "region": "HK", "last_price": 601.5, "ext": {"name": "Tencent"}},
        ],
        recorder=recorder,
    )

    rows = await TickflowIndexSnapshotsFetcher.fetch_data({"region": "hk", "symbol": "HSI, 700.HK"})

    # 700.HK is quoted as the padded wire code 00700.HK and answered with the user's form.
    assert [row.symbol for row in rows] == ["HSI", "700.HK"]
    wire = [entry[1]["symbols"] for entry in recorder if entry[0] == "/v1/quotes"]
    assert wire == ["HSI.HK,00700.HK"]


# --------------------------------------------------------------------------- #
# Disabled-source contract (shared with the other fetchers)
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_disabled_source_raises_before_any_request(monkeypatch):
    """An unconfigured key raises the fetcher-layer disable message before any request."""
    adapter = TickflowUpstream("https://api.tickflow.fixture.invalid", None, transport=make_adapter()._transport)
    monkeypatch.setattr(models_module, "TickflowUpstream", lambda *_a, **_k: adapter)

    with pytest.raises(Exception, match="disabled or lacks configuration"):
        await TickflowSearchFetcher.fetch_data({"query": "x"})
    with pytest.raises(Exception, match="disabled or lacks configuration"):
        await TickflowAvailableIndicesFetcher.fetch_data({})
    with pytest.raises(Exception, match="disabled or lacks configuration"):
        await TickflowIndexSnapshotsFetcher.fetch_data({"region": "cn"})
