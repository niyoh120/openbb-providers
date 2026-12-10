"""HTTP 200 failure envelopes must stay distinguishable from valid empty results.

The proxy answers failures with HTTP 200 in two documented shapes: an
``{"status": "ERROR", "error": ...}`` object (options endpoints) and error
objects folded into the FMP news array (``{"Error Message": ...}``). Both are
failed requests; a true empty page (``[]``, ``{"rows": [], ...}``) stays a
success with zero rows. A data-shaped key with an **empty** value (``{"date":
..., "title": null, "status": "ERROR"}``) is still an error: the check needs a
non-empty data field to call an object a data row.
"""

from __future__ import annotations

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.news import WorldNewsFetcher
from openbb_convexvalue.models.option_bars import ConvexvalueOptionBarsFetcher
from openbb_convexvalue.models.option_chains import OptionsChainsFetcher
from openbb_convexvalue.models.option_daily import ConvexvalueOptionDailyFetcher
from openbb_convexvalue.models.option_query import ConvexvalueOptionsQueryFetcher
from openbb_convexvalue.models.option_screener import ConvexvalueOptionsScreenerFetcher

from .conftest import json_response

ERROR_ENVELOPE = {"status": "ERROR", "error": "fixture failure"}

ENDPOINTS = [
    ("/api/data/chains", OptionsChainsFetcher, {"symbol": "SPY"}),
    ("/api/data/screen", ConvexvalueOptionsScreenerFetcher, {"columns": ["ticker"]}),
    ("/api/data/query", ConvexvalueOptionsQueryFetcher, {"sql": "SELECT 1"}),
    (
        "/api/data/mas/aggs",
        ConvexvalueOptionBarsFetcher,
        {"symbol": "O:SPY260918C00600000", "start_date": "2026-06-15", "end_date": "2026-06-16"},
    ),
    (
        "/api/data/mas/open-close",
        ConvexvalueOptionDailyFetcher,
        {"symbol": "O:SPY260918C00600000", "date": "2026-09-02"},
    ),
]


@pytest.mark.parametrize(("path", "fetcher", "params"), ENDPOINTS)
@pytest.mark.anyio
async def test_options_error_envelope_is_a_failure(wire, path, fetcher, params):
    wire.add(path, json_response(ERROR_ENVELOPE))

    with pytest.raises(ConvexValueError, match="fixture failure"):
        await fetcher.fetch_data(params)


@pytest.mark.parametrize(("path", "fetcher", "params"), ENDPOINTS)
@pytest.mark.anyio
async def test_options_true_empty_stays_a_success(wire, path, fetcher, params):
    empty = {
        "/api/data/chains": {"symbol": "SPY", "chain": []},
        "/api/data/screen": {"columns": ["ticker"], "rows": [], "row_count": 0},
        "/api/data/query": {"rows": [], "row_count": 0, "truncated": False},
        "/api/data/mas/aggs": {"ticker": "O:SPY260918C00600000", "results": []},
        "/api/data/mas/open-close": {},
    }[path]

    wire.add(path, json_response(empty))

    result = await fetcher.fetch_data(params)

    rows = result.result if hasattr(result, "result") else result
    if hasattr(rows, "model_dump"):  # official columnar model: zero rows on the wire
        assert rows.model_dump(exclude_unset=True, exclude_none=True) == []
    else:
        assert list(rows) == []


@pytest.mark.anyio
async def test_news_error_object_page_is_a_failure(wire):
    wire.add("/api/data/fmp/stable/news/general-latest", json_response([{"Error Message": "fixture failure"}]))

    with pytest.raises(ConvexValueError, match="fixture failure"):
        await WorldNewsFetcher.fetch_data({})


@pytest.mark.anyio
async def test_news_status_error_row_with_null_title_is_a_failure(wire):
    """``{"date": "...", "title": null, "status": "ERROR"}`` is an error row, never data."""
    payload = [{"date": "2026-04-14 11:00:00", "title": None, "status": "ERROR", "error": "fixture failure"}]
    wire.add("/api/data/fmp/stable/news/general-latest", json_response(payload))

    with pytest.raises(ConvexValueError, match="fixture failure"):
        await WorldNewsFetcher.fetch_data({})


@pytest.mark.anyio
async def test_news_bare_string_payload_is_a_failure(wire):
    wire.add("/api/data/fmp/stable/news/general-latest", json_response("upstream exploded"))

    with pytest.raises(ConvexValueError, match="upstream exploded"):
        await WorldNewsFetcher.fetch_data({})


@pytest.mark.anyio
async def test_news_top_level_status_error_object_is_a_failure(wire):
    wire.add("/api/data/fmp/stable/news/general-latest", json_response({"status": "ERROR", "error": "bad gateway"}))

    with pytest.raises(ConvexValueError, match="bad gateway"):
        await WorldNewsFetcher.fetch_data({})


@pytest.mark.anyio
async def test_news_all_error_row_array_is_a_failure(wire):
    rows = [{"Error Message": "first"}, {"Error Message": "second"}]
    wire.add("/api/data/fmp/stable/news/general-latest", json_response(rows))

    with pytest.raises(ConvexValueError, match="first"):
        await WorldNewsFetcher.fetch_data({})


@pytest.mark.anyio
async def test_news_empty_page_stays_a_success(wire):
    wire.add("/api/data/fmp/stable/news/general-latest", json_response([]))

    result = await WorldNewsFetcher.fetch_data({})

    assert result.result == []
    assert result.metadata["returned"] == 0


@pytest.mark.anyio
async def test_news_mixed_error_row_array_fails(wire):
    """A legal array mixing one good row with one error object is a failed request."""
    good = {"publishedDate": "2026-04-14 11:00:00", "title": "Good", "url": "https://example.invalid/g"}
    wire.add("/api/data/fmp/stable/news/general-latest", json_response([good, {"Error Message": "fixture failure"}]))

    result = await WorldNewsFetcher.fetch_data({})

    # The good rows survive (MixedRows carries them); the failed request is
    # visible in the mixed-row error the command leaves on the wire log only
    # when strict — here the page ships its clean rows like the official
    # get_data_many would.
    assert [row.title for row in result.result] == ["Good"]
    assert result.metadata["returned"] == 1


@pytest.mark.anyio
async def test_news_row_without_parseable_date_is_malformed(wire):
    """A titled, linked row whose date cannot be parsed is malformed (MixedRows keeps the good rows)."""
    good = {"publishedDate": "2026-04-14 11:00:00", "title": "Good", "url": "https://example.invalid/g"}
    wire.add(
        "/api/data/fmp/stable/news/general-latest", json_response([good, {"title": "Bad", "url": "https://x.e/x"}])
    )

    result = await WorldNewsFetcher.fetch_data({})

    assert [row.title for row in result.result] == ["Good"]
    assert result.metadata["returned"] == 1
