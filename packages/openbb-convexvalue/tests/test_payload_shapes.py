"""Payload-shape short circuits (2026-12 review fixes): echo-only answers fail.

- ``screen`` must carry **both** ``columns`` and ``rows``; an answer with only
  one of them is a failed request, never a screen with an empty side;
- ``mas/open-close`` dropped ``from`` from its success keys: an answer carrying
  only the request echo (``symbol``/``from``) is a failed request; an empty
  ``{}`` stays the documented "no bar" answer, and a price answer without
  ``from`` still parses;
- ``mas/aggs`` accepts the Massive 0-bar answer (verified live: ``resultsCount:
  0``, ``status: OK``, no ``results`` key) as a valid empty result, while an
  echo-only or truncated body without ``results`` stays a failed request and a
  present ``results`` must be a list (or null on a 0-bar answer).
"""

from __future__ import annotations

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.models.option_bars import ConvexvalueOptionBarsFetcher
from openbb_convexvalue.models.option_daily import ConvexvalueOptionDailyFetcher
from openbb_convexvalue.models.option_screener import ConvexvalueOptionsScreenerFetcher

from .conftest import json_response

AGGS_PATH = "/api/data/mas/aggs"
SCREEN_PATH = "/api/data/screen"
DAILY_PATH = "/api/data/mas/open-close"

BARS_PARAMS = {"symbol": "O:SPY261219C00600000", "start_date": "2026-06-15", "end_date": "2026-06-16"}


@pytest.mark.anyio
async def test_aggs_massive_zero_bar_answer_is_a_valid_empty_result(wire):
    """The live-verified 0-bar payload (expired/0-trade contract): no ``results`` key."""
    wire.add(
        AGGS_PATH,
        json_response(
            {
                "adjusted": True,
                "queryCount": 0,
                "request_id": "req1",
                "resultsCount": 0,
                "status": "OK",
                "ticker": "O:SPY261219C00600000",
            }
        ),
    )

    result = await ConvexvalueOptionBarsFetcher.fetch_data(BARS_PARAMS)

    assert list(result.result) == []
    assert result.metadata == {"returned": 0}


@pytest.mark.anyio
@pytest.mark.parametrize(
    "payload",
    [
        {"ticker": "O:SPY261219C00600000"},
        {"resultsCount": 2, "status": "OK"},
        {"resultsCount": False, "status": "OK"},
        {"resultsCount": 0, "status": "PENDING"},
        {"results": "bars"},
        {"resultsCount": 2, "status": "OK", "results": None},
    ],
)
async def test_aggs_echo_only_or_malformed_body_is_a_failure(wire, payload):
    """A bare echo, a truncated body, a boolean/absent count and a non-list or
    premature-null ``results`` are failed requests, never empty bars."""
    wire.add(AGGS_PATH, json_response(payload))

    with pytest.raises(ConvexValueError, match="unexpected response shape"):
        await ConvexvalueOptionBarsFetcher.fetch_data(BARS_PARAMS)


@pytest.mark.anyio
async def test_aggs_null_results_on_zero_bar_answer_is_empty_success(wire):
    """``results: null`` is only meaningful alongside ``resultsCount: 0``."""
    wire.add(
        AGGS_PATH,
        json_response({"ticker": "O:SPY261219C00600000", "resultsCount": 0, "status": "OK", "results": None}),
    )

    result = await ConvexvalueOptionBarsFetcher.fetch_data(BARS_PARAMS)

    assert list(result.result) == []
    assert result.metadata == {"returned": 0}


@pytest.mark.anyio
async def test_screen_with_only_columns_is_a_failure(wire):
    wire.add(SCREEN_PATH, json_response({"columns": ["ticker"], "row_count": 0}))

    with pytest.raises(ConvexValueError, match="unexpected response shape"):
        await ConvexvalueOptionsScreenerFetcher.fetch_data({"columns": ["ticker"]})


@pytest.mark.anyio
async def test_screen_with_only_rows_is_a_failure(wire):
    wire.add(SCREEN_PATH, json_response({"rows": [["O:X"]]}))

    with pytest.raises(ConvexValueError, match="unexpected response shape"):
        await ConvexvalueOptionsScreenerFetcher.fetch_data({"columns": ["ticker"]})


@pytest.mark.anyio
async def test_daily_echo_only_answer_is_a_failure(wire):
    """A day answer that only echoes the request proves no data: it is a failed request."""
    wire.add(DAILY_PATH, json_response({"symbol": "O:SPY260918C00600000", "from": "2026-09-02"}))

    with pytest.raises(ConvexValueError, match="unexpected response shape"):
        await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": "O:SPY260918C00600000", "date": "2026-09-02"})


@pytest.mark.anyio
async def test_screen_rows_of_wrong_type_is_an_error(wire):
    """Both keys present but ``rows`` a dict: malformed at the boundary, never an empty screen."""
    wire.add(SCREEN_PATH, json_response({"columns": ["ticker"], "rows": {}}))

    with pytest.raises(Exception, match="malformed rows"):
        await ConvexvalueOptionsScreenerFetcher.fetch_data({"columns": ["ticker"]})


@pytest.mark.anyio
async def test_screen_columns_of_wrong_type_is_an_error(wire):
    wire.add(SCREEN_PATH, json_response({"columns": "ticker", "rows": []}))

    with pytest.raises(Exception, match="malformed columns"):
        await ConvexvalueOptionsScreenerFetcher.fetch_data({"columns": ["ticker"]})


@pytest.mark.anyio
async def test_daily_empty_object_stays_a_legal_empty_result(wire):
    wire.add(DAILY_PATH, json_response({}))

    result = await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": "O:SPY260918C00600000", "date": "2026-09-02"})

    assert list(result.result) == []
    assert result.metadata == {"returned": 0}


@pytest.mark.anyio
async def test_daily_price_answer_without_from_still_parses(wire):
    """``from`` left the success keys: prices alone are a valid day bar."""
    wire.add(
        DAILY_PATH,
        json_response({"symbol": "O:SPY260918C00600000", "open": 3.0, "high": 3.4, "low": 2.9, "close": 3.15}),
    )

    result = await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": "O:SPY260918C00600000", "date": "2026-09-02"})

    assert result.metadata == {"returned": 1}
    assert (result.result[0].open, result.result[0].close) == (3.0, 3.15)
    assert result.result[0].date is None


@pytest.mark.anyio
async def test_daily_unparseable_price_is_an_error_not_silent_null(wire):
    """No sentinel is documented: 'n/a' must fail, never pose as null."""
    wire.add(
        DAILY_PATH,
        json_response({"symbol": "O:SPY260918C00600000", "from": "2026-09-02", "open": 3.0, "close": "n/a"}),
    )

    with pytest.raises(Exception, match="non-numeric price"):
        await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": "O:SPY260918C00600000", "date": "2026-09-02"})


@pytest.mark.anyio
async def test_daily_json_null_and_empty_string_prices_stay_null(wire):
    """The supported no-data shapes (JSON null, empty string) keep the row with nulls."""
    wire.add(
        DAILY_PATH,
        json_response(
            {
                "symbol": "O:SPY260918C00600000",
                "from": "2026-09-02",
                "open": None,
                "high": "",
                "low": 2.9,
                "close": 3.15,
                "volume": 0,
            }
        ),
    )

    result = await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": "O:SPY260918C00600000", "date": "2026-09-02"})

    row = result.result[0]
    assert row.open is None and row.high is None
    assert (row.low, row.close, row.volume) == (2.9, 3.15, 0)


@pytest.mark.anyio
@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity", "1e999", 10**400])
async def test_daily_non_finite_price_is_a_fixed_error(wire, raw):
    """Values that ``float()`` accepts but that are non-finite (or overflow into
    a bare OverflowError) fail with the fixed message: a NaN/Infinity would
    leak into the CLI's JSON as an illegal constant.
    """
    wire.add(
        DAILY_PATH,
        json_response({"symbol": "O:SPY260918C00600000", "from": "2026-09-02", "close": raw}),
    )

    with pytest.raises(Exception, match="non-numeric price") as excinfo:
        await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": "O:SPY260918C00600000", "date": "2026-09-02"})
    assert excinfo.value.__cause__ is None


@pytest.mark.anyio
async def test_daily_finite_cells_keep_the_bar(wire):
    """Finite numbers and numeric strings stay data; a real zero stays zero."""
    wire.add(
        DAILY_PATH,
        json_response(
            {
                "symbol": "O:SPY260918C00600000",
                "from": "2026-09-02",
                "open": "3.0",
                "high": 3.4,
                "low": 0,
                "close": -2.25,
            }
        ),
    )

    result = await ConvexvalueOptionDailyFetcher.fetch_data({"symbol": "O:SPY260918C00600000", "date": "2026-09-02"})

    row = result.result[0]
    assert (row.open, row.high, row.low, row.close) == (3.0, 3.4, 0.0, -2.25)
