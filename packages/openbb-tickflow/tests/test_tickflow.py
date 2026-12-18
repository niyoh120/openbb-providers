"""openbb_tickflow unit tests: symbol mapping, quote normalization, daily-K window.

The TickFlow upstream is simulated with httpx.MockTransport; requests are
recorded to ``tests/requests.ndjson`` via the shared ``tests.fixtures`` harness
so tests can assert the exact upstream wire form (symbol, period). No network,
no credentials, no .env reads.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from openbb_tickflow.adapter import (
    EmptyResponseError,
    SourceError,
    SourceSkippedError,
    TickflowUpstream,
)


@pytest.fixture()
def upstream() -> TickflowUpstream:
    from tickflow_harness.http import make_transport

    return TickflowUpstream("https://api.tickflow.fixture.invalid", "fixture-key", transport=make_transport())


# --------------------------------------------------------------------- #
# Symbol mapping (verified prototype behavior)
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_cn_symbol_maps_to_tickflow_suffix(upstream, wire_log):
    await upstream.fetch_quote("600519.XSHG")
    assert wire_log()[-1][2] == "600519.SH"


@pytest.mark.asyncio
async def test_cn_bare_code_infers_market_by_prefix(upstream, wire_log):
    await upstream.fetch_quote("000001")
    assert wire_log()[-1][2] == "000001.SZ"
    await upstream.fetch_quote("600000")
    assert wire_log()[-1][2] == "600000.SH"


@pytest.mark.asyncio
async def test_hk_symbol_pads_to_five_digits(upstream, wire_log):
    await upstream.fetch_quote("700.HK")
    assert wire_log()[-1][2] == "00700.HK"


@pytest.mark.asyncio
async def test_us_ticker_appends_us(upstream, wire_log):
    await upstream.fetch_quote("AAPL")
    assert wire_log()[-1][2] == "AAPL.US"


@pytest.mark.asyncio
async def test_klines_request_daily_period_and_window(upstream, wire_log):
    rows = await upstream.fetch_price("600519.XSHG", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))
    provider, path, symbol = wire_log()[-1]
    assert (provider, path) == ("tickflow", "/v1/klines")
    assert symbol == "600519.SH"
    assert len(rows) == 1
    row = rows[0]
    assert row["symbol"] == "600519.XSHG"
    assert row["date"] == datetime(2026, 2, 10)
    assert (row["open"], row["high"], row["low"], row["close"]) == (10.0, 13.0, 9.0, 12.0)
    assert row["volume"] == 112.0
    assert row["source"] == "tickflow"


# --------------------------------------------------------------------- #
# Quote normalization
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_quote_normalizes_ext_fields(upstream):
    from tickflow_harness.http import make_transport

    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid",
        "fixture-key",
        transport=make_transport(
            quote_item={
                "symbol": "600519.SH",
                "last_price": 12.0,
                "ext": {"name": "贵州茅台", "change_amount": 0.5, "change_pct": 0.01},
            }
        ),
    )
    row = await adapter.fetch_quote("600519.XSHG")
    assert row["name"] == "贵州茅台"
    assert row["change"] == 0.5
    assert row["change_percent"] == pytest.approx(0.01)
    assert row["source"] == "tickflow"


@pytest.mark.asyncio
async def test_quote_zero_price_stays_zero(upstream):
    from tickflow_harness.http import make_transport

    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid",
        "fixture-key",
        transport=make_transport(quote_item={"symbol": "000001.SZ", "last_price": 0}),
    )
    row = await adapter.fetch_quote("000001.XSHE")
    assert row["last_price"] == 0.0


@pytest.mark.asyncio
async def test_quote_empty_data_is_empty_response():
    from tickflow_harness.http import make_transport

    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid",
        "fixture-key",
        transport=make_transport(quote_data=[]),
    )
    with pytest.raises(EmptyResponseError):
        await adapter.fetch_quote("600519.XSHG")


def test_quote_has_market_data_rejects_identifier_only():
    from openbb_tickflow.models import quote_has_market_data

    assert quote_has_market_data({"symbol": "AAPL.US", "source": "tickflow"}) is False
    assert quote_has_market_data({"symbol": "AAPL.US", "source": "tickflow", "last_price": 13.0}) is True


# --------------------------------------------------------------------- #
# Error mapping
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_http_error_maps_to_source_error():
    from tickflow_harness.http import make_transport

    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid", "fixture-key", transport=make_transport(status=429)
    )
    with pytest.raises(SourceError, match="429"):
        await adapter.fetch_quote("AAPL")


def test_missing_api_key_is_skipped():
    adapter = TickflowUpstream("https://api.tickflow.fixture.invalid", None)
    assert adapter.enabled is False
    with pytest.raises(SourceSkippedError):
        adapter.require_enabled()


# --------------------------------------------------------------------- #
# Query validation (provider-level, no request is made)
# --------------------------------------------------------------------- #


def test_historical_rejects_intraday_interval_before_request():
    from openbb_tickflow.models import TickflowHistoricalQueryParams

    with pytest.raises(ValueError, match="5m"):
        TickflowHistoricalQueryParams(symbol="AAPL", interval="5m")


def test_historical_rejects_inverted_range():
    from openbb_tickflow.models import TickflowHistoricalQueryParams

    with pytest.raises(ValueError, match="start_date comes after end_date"):
        TickflowHistoricalQueryParams(symbol="AAPL", start_date=date(2026, 2, 11), end_date=date(2026, 2, 10))


def test_quote_rejects_empty_symbol():
    from openbb_tickflow.models import TickflowQuoteQueryParams

    with pytest.raises(ValueError):
        TickflowQuoteQueryParams(symbol="")


# --------------------------------------------------------------------- #
# Columnar payload support (verified /v1/klines response shape)
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_klines_columnar_payload_parses():
    from tickflow_harness.http import make_transport

    payload = {
        "data": {
            "date": ["2026-02-10"],
            "open": [10.0],
            "high": [13.0],
            "low": [9.0],
            "close": [12.0],
            "volume": [112],
            "amount": [1344],
        }
    }
    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid",
        "fixture-key",
        transport=make_transport(klines_payload=payload),
    )
    rows = await adapter.fetch_price("AAPL")
    assert rows[0]["close"] == 12.0
    assert rows[0]["amount"] == 1344.0


@pytest.mark.asyncio
async def test_klines_timestamp_ms_parses():
    from tickflow_harness.http import make_transport

    payload = {
        "data": [
            {
                "timestamp": 1770768000000,
                "open": 10.0,
                "high": 13.0,
                "low": 9.0,
                "close": 12.0,
                "volume": 112,
            }
        ]
    }
    adapter = TickflowUpstream(
        "https://api.tickflow.fixture.invalid",
        "fixture-key",
        transport=make_transport(klines_payload=payload),
    )
    rows = await adapter.fetch_price("AAPL")
    # Epoch bars are rendered in the market wall clock (US for AAPL), not the host's.
    from zoneinfo import ZoneInfo

    expected = datetime.fromtimestamp(1770768000, tz=ZoneInfo("America/New_York")).replace(tzinfo=None)
    assert rows[0]["date"] == expected
