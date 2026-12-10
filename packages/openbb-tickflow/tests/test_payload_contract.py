"""TickFlow payload contract: malformed shapes fail, legal empty/null/zero pass.

The reviewer's reproduction set: top-level type, ``data`` type, row/column
element types, column alignment, a missing OHLC column and non-numeric cells
each become the source's own redacted error; a legal empty list, a single
missing price and a real zero keep working.
"""

from __future__ import annotations

from datetime import date, datetime

import httpx
import pytest
from openbb_tickflow.adapter import SourceError, TickflowUpstream
from openbb_tickflow.models import TickflowHistoricalData, TickflowQuoteData


def client(payload: object, *, status: int = 200) -> TickflowUpstream:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    return TickflowUpstream(
        "https://api.tickflow.fixture.invalid", "fixture-key", transport=httpx.MockTransport(handler)
    )


@pytest.mark.asyncio
async def test_top_level_non_object_is_an_error():
    adapter = client(["not", "an", "object"])
    with pytest.raises(SourceError, match="not a JSON object"):
        await adapter.fetch_price("AAPL")


@pytest.mark.asyncio
async def test_missing_data_field_is_an_error():
    with pytest.raises(SourceError, match="no data field"):
        await client({"meta": {}}).fetch_price("AAPL")


@pytest.mark.asyncio
async def test_data_scalar_is_an_error():
    with pytest.raises(SourceError, match="non-object data field"):
        await client({"data": "rows"}).fetch_price("AAPL")


@pytest.mark.asyncio
async def test_row_element_must_be_an_object():
    with pytest.raises(SourceError, match="non-object row"):
        await client({"data": [{"date": "2026-02-10", "open": 1, "high": 1, "low": 1, "close": 1}, 7]}).fetch_price(
            "AAPL"
        )


@pytest.mark.asyncio
async def test_columnar_requires_a_time_column():
    payload = {"data": {"open": [1], "high": [1], "low": [1], "close": [1]}}
    with pytest.raises(SourceError, match="no time column"):
        await client(payload).fetch_price("AAPL")


@pytest.mark.asyncio
async def test_columnar_columns_must_be_arrays():
    payload = {"data": {"date": "2026-02-10", "open": [1], "high": [1], "low": [1], "close": [1]}}
    with pytest.raises(SourceError, match="non-array time column"):
        await client(payload).fetch_price("AAPL")


@pytest.mark.asyncio
async def test_columnar_columns_must_be_aligned():
    payload = {
        "data": {
            "date": ["2026-02-10", "2026-02-11"],
            "open": [1],
            "high": [1, 2],
            "low": [1, 2],
            "close": [1, 2],
        }
    }
    with pytest.raises(SourceError, match="not aligned"):
        await client(payload).fetch_price("AAPL")


@pytest.mark.asyncio
async def test_columnar_missing_open_column_is_an_error():
    """A columnar answer missing one OHLC column fails before the row loop (no bare KeyError)."""
    payload = {"data": {"date": ["2026-02-10"], "high": [13], "low": [9], "close": [12]}}
    with pytest.raises(SourceError, match="missing the open column"):
        await client(payload).fetch_price("AAPL")


@pytest.mark.asyncio
async def test_malformed_timestamp_is_a_redacted_error():
    """A junk stamp becomes the fixed error text; the raw value is never echoed."""
    secret = "sk-tickflow-synthetic-SECRET-9f2c1a"
    payload = {"data": [{"date": f"2026-02-10T00:00:00Z?token={secret}", "open": 1, "high": 1, "low": 1, "close": 1}]}
    with pytest.raises(SourceError) as excinfo:
        await client(payload).fetch_price("AAPL")
    message = str(excinfo.value)
    assert "invalid timestamp" in message
    assert secret not in message
    assert "2026-02-10T00:00:00Z?token=" not in message
    assert excinfo.value.__cause__ is None


@pytest.mark.asyncio
async def test_out_of_range_epoch_is_a_redacted_error():
    """A huge epoch that ``datetime.fromtimestamp`` cannot render fails with the fixed text."""
    payload = {"data": [{"timestamp": 10**22, "open": 1, "high": 1, "low": 1, "close": 1}]}
    with pytest.raises(SourceError, match="invalid timestamp"):
        await client(payload).fetch_price("AAPL")


@pytest.mark.asyncio
async def test_bool_time_value_is_rejected_not_epoch_one():
    """``True`` is an int subclass: it must fail as a bad stamp, never render as epoch 1 (1970)."""
    payload = {"data": [{"timestamp": True, "open": 2, "high": 2.5, "low": 1.5, "close": 2.2}]}
    with pytest.raises(SourceError, match="invalid timestamp"):
        await client(payload).fetch_price("AAPL")


@pytest.mark.asyncio
async def test_epoch_zero_is_a_legal_bar():
    """Time keys are selected by non-None (not truthiness): a real epoch 0 stays a real bar."""
    payload = {"data": [{"timestamp": 0, "open": 2, "high": 2.5, "low": 1.5, "close": 2.2}]}
    rows = await client(payload).fetch_price("AAPL")
    from zoneinfo import ZoneInfo

    expected = datetime.fromtimestamp(0, tz=ZoneInfo("America/New_York")).replace(tzinfo=None)
    assert rows[0]["date"] == expected


@pytest.mark.asyncio
async def test_row_without_any_time_value_is_a_redacted_error():
    payload = {"data": [{"open": 1, "high": 1, "low": 1, "close": 1}]}
    with pytest.raises(SourceError, match="no time value"):
        await client(payload).fetch_price("AAPL")


@pytest.mark.asyncio
async def test_non_numeric_cell_is_a_redacted_error():
    payload = {"data": [{"date": "2026-02-10", "open": "garbage", "high": 13, "low": 9, "close": 12}]}
    with pytest.raises(SourceError) as excinfo:
        await client(payload).fetch_price("AAPL")
    message = str(excinfo.value)
    assert "non-numeric" in message
    assert "garbage" not in message
    assert excinfo.value.__cause__ is None


@pytest.mark.asyncio
async def test_quote_non_numeric_cell_does_not_echo_the_value():
    secret = "sk-review-Zq7mPl3wXy9"
    payload = {"data": [{"symbol": "AAPL.US", "last_price": f"abc {secret}"}]}
    with pytest.raises(SourceError) as excinfo:
        await client(payload).fetch_quote("AAPL")
    message = str(excinfo.value)
    assert "non-numeric" in message
    assert secret not in message
    assert excinfo.value.__cause__ is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw",
    ["NaN", "Infinity", "-Infinity", "1e999", 10**400],
)
async def test_non_finite_numeric_cell_is_a_fixed_error(raw):
    """Values that ``float()`` accepts but that are non-finite (or overflow)
    fail with the fixed message: a NaN/Infinity would leak into the CLI's JSON
    as an illegal constant.
    """
    payload = {"data": [{"date": "2026-02-10", "open": 1, "high": 1, "low": 1, "close": raw}]}
    with pytest.raises(SourceError, match="non-numeric") as excinfo:
        await client(payload).fetch_price("AAPL")
    assert excinfo.value.__cause__ is None


@pytest.mark.asyncio
async def test_finite_cells_keep_the_bar():
    """Finite numbers, numeric strings and a real zero stay data."""
    payload = {
        "data": [
            {"date": "2026-02-10", "open": 10, "high": "13.5", "low": 0, "close": -2.25},
        ]
    }
    rows = await client(payload).fetch_price("AAPL")
    assert (rows[0]["open"], rows[0]["high"], rows[0]["low"], rows[0]["close"]) == (10.0, 13.5, 0.0, -2.25)


@pytest.mark.asyncio
async def test_quotes_row_must_be_an_object():
    with pytest.raises(SourceError, match="non-object row"):
        await client({"data": [{"symbol": "AAPL.US", "last_price": 1}, "oops"]}).fetch_quote("AAPL")


@pytest.mark.asyncio
async def test_quotes_ext_must_be_an_object():
    with pytest.raises(SourceError, match="non-object ext"):
        await client({"data": [{"symbol": "AAPL.US", "last_price": 1, "ext": "flat"}]}).fetch_quote("AAPL")


@pytest.mark.asyncio
async def test_legal_empty_klines_is_an_empty_result():
    rows = await client({"data": []}).fetch_price("AAPL")
    assert rows == []


@pytest.mark.asyncio
async def test_legal_columnar_with_a_null_cell_keeps_the_row():
    payload = {
        "data": {
            "date": ["2026-02-10"],
            "open": [None],
            "high": [13.0],
            "low": [9.0],
            "close": [12.0],
            "volume": [0],
        }
    }
    rows = await client(payload).fetch_price("AAPL")
    assert len(rows) == 1
    assert rows[0]["open"] is None
    assert rows[0]["volume"] == 0.0  # a real zero is data
    TickflowHistoricalData.model_validate(rows[0])


@pytest.mark.asyncio
async def test_legal_quote_with_a_null_price_keeps_the_other_cells():
    payload = {"data": [{"symbol": "AAPL.US", "last_price": None, "prev_close": 0, "ext": {"name": "Apple"}}]}
    row = await client(payload).fetch_quote("AAPL")
    assert row["last_price"] is None
    assert row["prev_close"] == 0.0
    assert row["name"] == "Apple"
    TickflowQuoteData.model_validate(row)


@pytest.mark.asyncio
async def test_klines_window_and_empty_are_consistent():
    adapter = TickflowUpstream("https://api.tickflow.fixture.invalid", "fixture-key")
    from tickflow_harness.http import make_transport

    adapter._transport = make_transport(klines_payload={"data": []})
    assert await adapter.fetch_price("AAPL", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10)) == []
