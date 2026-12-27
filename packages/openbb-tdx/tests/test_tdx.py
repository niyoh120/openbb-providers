"""openbb_tdx unit tests: symbol mapping, interval mapping, normalization, window contract.

Upstream is simulated (httpx.MockTransport + stubbed tdx-api envelopes); no
network access, no credentials, no .env reads. The audit-hook sandbox in
``tests/fixtures`` enforces that.
"""

from __future__ import annotations

from datetime import date

import pytest
from openbb_tdx.adapter import (
    SourceError,
    TdxUpstream,
    infer_market,
    normalize_interval,
)
from openbb_tdx.models import quote_has_market_data


@pytest.fixture()
def upstream() -> TdxUpstream:
    from tdx_harness.http import make_transport

    return TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport())


# --------------------------------------------------------------------- #
# Symbol inference / service-market mapping
# --------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("symbol", "market", "service"),
    [
        ("600519.XSHG", "cn", ("cn_sh", "600519")),
        ("600519.SH", "cn", ("cn_sh", "600519")),
        ("600519", "cn", ("cn_sh", "600519")),
        ("000001.XSHE", "cn", ("cn_sz", "000001")),
        ("000001.SZ", "cn", ("cn_sz", "000001")),
        ("00700.HK", "hk", ("hk", "00700")),
        ("700.HK", "hk", ("hk", "00700")),
        ("08001.HK", "hk", ("hk_gem", "08001")),
        ("AAPL", "us", ("us", "AAPL")),
        ("AAPL.US", "us", ("us", "AAPL")),
        ("SPX", "us", ("intl_index", "A_SPX")),
        ("HSI", "hk", ("hk_index", "HSI")),
        ("HSCEI", "hk", ("hk_index", "HZ5014")),
    ],
)
def test_to_service_market(symbol, market, service):
    from openbb_tdx.adapter import _to_service_market

    assert _to_service_market(symbol, market) == service


def test_to_service_market_rejects_non_cn_for_cn_hint():
    from openbb_tdx.adapter import _to_service_market

    with pytest.raises(SourceError, match="China A-share"):
        _to_service_market("AAPL", "cn")


def test_to_service_market_rejects_alpha_hk():
    from openbb_tdx.adapter import _to_service_market

    with pytest.raises(SourceError, match="Hong Kong"):
        _to_service_market("BOSS.HK", "hk")


def test_to_service_market_rejects_dotted_us_ticker():
    from openbb_tdx.adapter import _to_service_market

    with pytest.raises(SourceError, match="dotted US ticker"):
        _to_service_market("BRK.B", "us")


def test_to_service_market_strips_the_us_suffix():
    from openbb_tdx.adapter import _to_service_market

    assert _to_service_market("AAPL.US", "us") == ("us", "AAPL")


@pytest.mark.parametrize(
    ("symbol", "market"),
    [("600519.XSHG", "cn"), ("000001.SZ", "cn"), ("00700.HK", "hk"), ("08001.HK", "hk"), ("AAPL", "us")],
)
def test_infer_market(symbol, market):
    assert infer_market(symbol) == market


# --------------------------------------------------------------------- #
# Interval mapping
# --------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("1d", "1d"),
        ("1m", "1m"),
        ("1M", "1M"),
        ("d", "1d"),
        ("w", "1w"),
        ("m", "1M"),
        ("60", "60m"),
        ("1h", "60m"),
    ],
)
def test_normalize_interval(raw, normalized):
    assert normalize_interval(raw) == normalized


def test_unsupported_interval_raises():
    import asyncio

    from tdx_harness.http import make_transport

    adapter = TdxUpstream("https://tdx.fixture.invalid", transport=make_transport())
    with pytest.raises(SourceError, match="unsupported interval"):
        asyncio.run(adapter.fetch_price("600519.XSHG", "cn", "10m"))


# --------------------------------------------------------------------- #
# Quote normalization
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_quote_normalizes_row_and_symbol(upstream):
    row = await upstream.fetch_quote("600519.XSHG")
    assert row["symbol"] == "600519.XSHG"
    assert row["last_price"] == 12.0
    assert row["source"] == "tdx"


@pytest.mark.asyncio
async def test_quote_empty_payload_is_empty_response(upstream):
    from tdx_harness.http import make_transport

    adapter = TdxUpstream("https://tdx.fixture.invalid", transport=make_transport(quote_rows=[]))
    from openbb_tdx.adapter import EmptyResponseError

    with pytest.raises(EmptyResponseError):
        await adapter.fetch_quote("600519.XSHG")


@pytest.mark.asyncio
async def test_quote_volume_lot_conversion(upstream):
    from tdx_harness.http import make_transport

    rows = await upstream.fetch_quote("000001.XSHE")
    assert rows["volume"] is None  # fixture row carries no volume
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        transport=make_transport(quote_meta={"volume_unit": "lot", "lot_size": 100}, quote_extra={"volume": 25}),
    )
    rows = await adapter.fetch_quote("000001.XSHE")
    assert rows["volume"] == 2500.0


def test_quote_has_market_data_rejects_identifier_only():
    assert quote_has_market_data({"symbol": "600519.XSHG", "source": "tdx"}) is False
    assert quote_has_market_data({"symbol": "600519.XSHG", "source": "tdx", "last_price": 12.0}) is True


# --------------------------------------------------------------------- #
# Kline windowing / window-mode contract
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_daily_kline_window(upstream):
    rows = (
        await upstream.fetch_price("600519.XSHG", "cn", "1d", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))
    ).rows
    assert len(rows) == 1
    row = rows[0]
    assert row["symbol"] == "600519.XSHG"
    assert row["date"] == date(2026, 2, 10)
    assert (row["open"], row["high"], row["low"], row["close"]) == (10.0, 13.0, 9.0, 12.0)
    assert row["volume"] == 112.0
    assert row["source"] == "tdx"


@pytest.mark.asyncio
async def test_window_request_carries_start_and_end_once():
    """A full window is exactly ONE /klines request with start and end; offset/limit never ride."""
    from tdx_harness.http import make_transport

    recorder: list = []
    bars = [
        {"datetime": "2026-02-09", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1},
        {"datetime": "2026-02-10", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 2},
    ]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars, recorder=recorder)
    )
    rows = (
        await adapter.fetch_price("600519.XSHG", "cn", "1d", start_date=date(2026, 2, 9), end_date=date(2026, 2, 10))
    ).rows

    assert len(recorder) == 1
    path, params = recorder[0]
    assert path == "/api/v1/klines"
    assert params["start"] == "2026-02-09" and params["end"] == "2026-02-10"
    assert "offset" not in params and "limit" not in params
    assert [row["date"] for row in rows] == [date(2026, 2, 9), date(2026, 2, 10)]


@pytest.mark.asyncio
async def test_end_only_request_sends_end_without_start():
    """Only end_date: the request carries end alone; the service window filters the bars."""
    from tdx_harness.http import make_transport

    recorder: list = []
    bars = [
        {"datetime": "2026-02-09", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1},
        {"datetime": "2026-02-10", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 2},
    ]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars, recorder=recorder)
    )
    rows = (await adapter.fetch_price("600519.XSHG", "cn", "1d", end_date=date(2026, 2, 9))).rows

    assert len(recorder) == 1
    params = recorder[0][1]
    assert params["end"] == "2026-02-09" and "start" not in params
    assert [row["date"] for row in rows] == [date(2026, 2, 9)]


@pytest.mark.asyncio
async def test_no_dates_anchor_end_to_the_exchange_local_today(monkeypatch):
    """fetch_price(None, None) sends end = the symbol's exchange-local today (US: New York).

    No client-side cap applies: the service answers its own default window.
    """
    from datetime import datetime, timezone

    from tdx_harness.http import make_transport

    recorder: list = []
    bars = [
        {"datetime": "2026-02-08", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1},
        {"datetime": "2026-02-09", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 2},
    ]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars, recorder=recorder)
    )
    # Tuesday 2026-02-10 02:00 UTC = Monday 21:00 in New York: the US anchor is 02-09.
    monkeypatch.setattr("openbb_tdx.intraday.now_utc", lambda: datetime(2026, 2, 10, 2, 0, tzinfo=timezone.utc))
    rows = (await adapter.fetch_price("AAPL", "us", "1d")).rows

    assert len(recorder) == 1
    params = recorder[0][1]
    assert params["end"] == date(2026, 2, 9).isoformat() and "start" not in params
    assert [row["date"] for row in rows] == [date(2026, 2, 8), date(2026, 2, 9)]


@pytest.mark.asyncio
async def test_cn_today_anchor_uses_the_shanghai_date(monkeypatch):
    """The CN anchor is Shanghai's calendar date (02-10 there when New York still sits on 02-09)."""
    from datetime import datetime, timezone

    from tdx_harness.http import make_transport

    recorder: list = []
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(recorder=recorder))
    monkeypatch.setattr("openbb_tdx.intraday.now_utc", lambda: datetime(2026, 2, 10, 2, 0, tzinfo=timezone.utc))
    await adapter.fetch_price("600519.XSHG", "cn", "1d")

    assert recorder[0][1]["end"] == "2026-02-10"


@pytest.mark.asyncio
async def test_service_window_filter_keeps_only_in_range_bars():
    """The fixture honors start/end like the live service: out-of-range bars never reach the rows."""
    from tdx_harness.http import make_transport

    bars = [
        {"datetime": "2026-02-08", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1},
        {"datetime": "2026-02-09", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 2},
        {"datetime": "2026-02-10", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 3},
    ]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        "fixture-key",
        transport=make_transport(klines=bars),
    )
    rows = (
        await adapter.fetch_price("600519.XSHG", "cn", "1d", start_date=date(2026, 2, 9), end_date=date(2026, 2, 9))
    ).rows
    assert [row["volume"] for row in rows] == [2.0]


@pytest.mark.asyncio
async def test_date_range_validation(upstream):
    with pytest.raises(SourceError, match="invalid date range"):
        await upstream.fetch_price("600519.XSHG", "cn", "1d", start_date=date(2026, 2, 11), end_date=date(2026, 2, 10))


@pytest.mark.asyncio
async def test_minute_klines_keep_datetime(upstream):
    from datetime import datetime

    from tdx_harness.http import make_transport

    bars = [
        {"datetime": "2026-02-10 09:31", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 5},
        {"datetime": "2026-02-10 09:32", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 6},
    ]
    adapter = TdxUpstream("https://tdx.fixture.invalid", transport=make_transport(klines=bars))
    rows = (await adapter.fetch_price("600519.XSHG", "cn", "1m")).rows
    assert rows[0]["date"] == datetime(2026, 2, 10, 9, 31)


@pytest.mark.asyncio
async def test_non_numeric_kline_value_fails():
    from tdx_harness.http import make_transport

    bars = [{"datetime": "2026-02-10", "open": "garbage", "high": 13, "low": 9, "close": 12, "volume": 5}]
    adapter = TdxUpstream("https://tdx.fixture.invalid", transport=make_transport(klines=bars))
    with pytest.raises(SourceError, match="non-numeric"):
        await adapter.fetch_price("600519.XSHG", "cn", "1d")


# --------------------------------------------------------------------- #
# Configuration gating / error mapping
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_missing_base_url_fails_loudly():
    adapter = TdxUpstream(None)
    assert adapter.enabled is False
    with pytest.raises(SourceError, match="no base_url"):
        await adapter.fetch_quote("600519.XSHG")


@pytest.mark.asyncio
async def test_http_error_maps_to_source_error():
    from tdx_harness.http import make_transport

    adapter = TdxUpstream("https://tdx.fixture.invalid", transport=make_transport(status=503))
    with pytest.raises(SourceError, match="503"):
        await adapter.fetch_quote("600519.XSHG")


@pytest.mark.asyncio
async def test_error_envelope_on_200_fails():
    from tdx_harness.http import make_transport

    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        transport=make_transport(error_envelope={"code": "upstream_timeout", "message": "budget exhausted"}),
    )
    with pytest.raises(SourceError, match="upstream_timeout"):
        await adapter.fetch_quote("600519.XSHG")


@pytest.mark.asyncio
async def test_nonfinite_and_oversized_kline_values_fail_fixed():
    """The string "NaN"/"±Infinity", the out-of-range "1e999" and a JSON integer
    beyond float range all fail with the fixed source error: a non-finite float
    would leak into the CLI's JSON as an illegal bare constant."""
    from tdx_harness.http import make_transport

    bars = [
        {"datetime": "2026-02-10", "open": "NaN", "high": "Infinity", "low": "-Infinity", "close": "1e999"},
        {"datetime": "2026-02-10", "open": 10**400, "high": 1.0, "low": 1.0, "close": 1.0},
    ]
    adapter = TdxUpstream("https://tdx.fixture.invalid", transport=make_transport(klines=bars))
    with pytest.raises(SourceError, match="TDX returned a non-numeric value"):
        await adapter.fetch_price("600519.XSHG", "us", "1d")

    # The message never carries the upstream value (fixed text, chain cut).
    try:
        await adapter.fetch_price("600519.XSHG", "us", "1d")
    except SourceError as exc:
        text = str(exc)
        assert "1e999" not in text and "NaN" not in text and "Infinity" not in text
        assert exc.__cause__ is None


@pytest.mark.asyncio
async def test_finite_numeric_strings_and_zero_survive_klines():
    """The strict-read control: finite numbers, numeric strings and a real zero
    are data (0 stays 0, not null)."""
    from tdx_harness.http import make_transport

    bars = [{"datetime": "2026-02-10", "open": 10, "high": "13.5", "low": 0, "close": -2.25, "volume": 5}]
    adapter = TdxUpstream("https://tdx.fixture.invalid", transport=make_transport(klines=bars))
    rows = (await adapter.fetch_price("AAPL", "us", "1d")).rows
    assert rows[0]["low"] == 0.0
    assert rows[0]["high"] == 13.5
    assert rows[0]["close"] == -2.25
