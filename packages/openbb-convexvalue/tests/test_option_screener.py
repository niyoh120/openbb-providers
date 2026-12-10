"""Screen command: structured filters (POST body / CLI literal) reach the wire."""

from __future__ import annotations

import pytest
from openbb_convexvalue.models.option_screener import (
    ConvexvalueOptionsScreenerFetcher,
    ConvexvalueOptionsScreenerQueryParams,
    build_filters,
)
from pydantic import ValidationError

from .conftest import json_response

SCREEN_PATH = "/api/data/screen"

SCREEN_PAYLOAD = {
    "columns": ["ticker", "open_interest"],
    "rows": [["O:SPY260918C00600000", 1200]],
    "row_count": 1,
    "truncated": False,
}


@pytest.mark.anyio
async def test_extra_filters_as_json_text_are_sent_structured(wire):
    wire.add(SCREEN_PATH, json_response(SCREEN_PAYLOAD))

    result = await ConvexvalueOptionsScreenerFetcher.fetch_data(
        {
            "underlying_symbol": "spy",
            "option_type": "call",
            "min_open_interest": 100,
            "extra_filters": '[{"field": "delta", "op": "gte", "value": 0.3}]',
        }
    )

    request = wire.requests[0]
    assert request["path"] == SCREEN_PATH
    assert request["body"]["filters"] == [
        {"field": "underlying_ticker", "op": "eq", "value": "SPY"},
        {"field": "contract_type", "op": "eq", "value": "call"},
        {"field": "open_interest", "op": "gte", "value": 100},
        {"field": "delta", "op": "gte", "value": 0.3},
    ]
    assert request["body"]["sort"] == [{"field": "open_interest", "direction": "desc"}]
    assert request["body"]["limit"] == 50
    assert result.result[0].open_interest == 1200
    assert result.result[0].source == "convexvalue"
    assert result.metadata["row_count"] == 1


@pytest.mark.anyio
async def test_extra_filters_as_list_are_sent_structured(wire):
    """Batch mode / literal_eval passes a real list; the wire body is identical."""
    wire.add(SCREEN_PATH, json_response(SCREEN_PAYLOAD))

    result = await ConvexvalueOptionsScreenerFetcher.fetch_data(
        {"extra_filters": [{"field": "open_interest", "op": "gte", "value": 4}], "columns": ["ticker"]}
    )

    assert wire.requests[0]["body"]["filters"] == [{"field": "open_interest", "op": "gte", "value": 4}]
    assert wire.requests[0]["body"]["columns"] == ["ticker"]
    assert result.result[0].ticker == "O:SPY260918C00600000"


def test_invalid_extra_filters_json_is_rejected_before_any_request():
    with pytest.raises(ValidationError, match="not valid JSON"):
        ConvexvalueOptionsScreenerQueryParams(extra_filters="[{oops")


def test_extra_filters_must_be_objects():
    with pytest.raises(ValidationError, match="array of"):
        ConvexvalueOptionsScreenerQueryParams(extra_filters="[1, 2]")


def test_build_filters_appends_raw_filters_after_predicates():
    query = ConvexvalueOptionsScreenerQueryParams(expiration_date="2026-09-18")
    filters = build_filters(query)
    assert filters == [{"field": "expiration_date", "op": "eq", "value": "2026-09-18"}]


@pytest.mark.anyio
async def test_malformed_screen_row_is_an_error(wire):
    wire.add(SCREEN_PATH, json_response({"columns": ["ticker"], "rows": [["a", "extra"]], "row_count": 1}))

    with pytest.raises(Exception, match="malformed row"):
        await ConvexvalueOptionsScreenerFetcher.fetch_data({"columns": ["ticker"]})
