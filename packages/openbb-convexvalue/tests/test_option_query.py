"""SQL query command: pass-through SQL, dynamic rows and metadata."""

from __future__ import annotations

import pytest
from openbb_convexvalue.models.option_query import ConvexvalueOptionsQueryFetcher

from .conftest import json_response

QUERY_PATH = "/api/data/query"


@pytest.mark.anyio
async def test_query_sends_sql_and_max_rows(wire):
    payload = {
        "rows": [{"underlying_ticker": "SPY", "total_oi": 1_230_000, "avg_iv": 0.25}],
        "row_count": 1,
        "truncated": False,
        "elapsed_ms": 21,
    }
    wire.add(QUERY_PATH, json_response(payload))

    sql = "SELECT underlying_ticker, SUM(open_interest) AS total_oi FROM options_snapshots GROUP BY 1"
    result = await ConvexvalueOptionsQueryFetcher.fetch_data({"sql": sql, "max_rows": 10})

    assert wire.requests[0]["path"] == QUERY_PATH
    assert wire.requests[0]["body"] == {
        "sql": sql,
        "max_rows": 10,
    }
    assert result.result[0].underlying_ticker == "SPY"
    assert result.metadata == {"returned": 1, "row_count": 1, "truncated": False, "elapsed_ms": 21}


@pytest.mark.anyio
async def test_query_empty_result_is_a_success(wire):
    wire.add(QUERY_PATH, json_response({"rows": [], "row_count": 0, "truncated": False}))

    result = await ConvexvalueOptionsQueryFetcher.fetch_data({"sql": "SELECT 1 AS x WHERE 0"})

    assert result.result == []
    assert result.metadata["returned"] == 0


@pytest.mark.anyio
async def test_query_malformed_rows_are_an_error(wire):
    wire.add(QUERY_PATH, json_response({"rows": ["not-an-object"], "row_count": 1}))

    with pytest.raises(Exception, match="malformed row"):
        await ConvexvalueOptionsQueryFetcher.fetch_data({"sql": "SELECT 1"})
