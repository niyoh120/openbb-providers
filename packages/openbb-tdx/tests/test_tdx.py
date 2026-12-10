"""openbb_tdx unit tests: symbol mapping, interval mapping, normalization, pagination contract.

Upstream is simulated (httpx.MockTransport + stubbed tdx-api envelopes); no
network access, no credentials, no .env reads. The audit-hook sandbox in
``tests/fixtures`` enforces that.
"""

from __future__ import annotations

from datetime import date

import pytest
from openbb_tdx.adapter import (
    DEFAULT_KLINE_COUNT,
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
# Kline windowing / pagination contract
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_daily_kline_window(upstream):
    rows = await upstream.fetch_price(
        "600519.XSHG", "cn", "1d", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10)
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["symbol"] == "600519.XSHG"
    assert row["date"] == date(2026, 2, 10)
    assert (row["open"], row["high"], row["low"], row["close"]) == (10.0, 13.0, 9.0, 12.0)
    assert row["volume"] == 112.0
    assert row["source"] == "tdx"


@pytest.mark.asyncio
async def test_daily_kline_default_newest_window(upstream):
    from tdx_harness.http import make_transport

    bars = [
        {"datetime": f"2026-01-{day:02d}", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 1}
        for day in range(1, 32)
    ]
    adapter = TdxUpstream("https://tdx.fixture.invalid", transport=make_transport(klines=bars))
    rows = await adapter.fetch_price("600519.XSHG", "cn", "1d")
    assert len(rows) == 31  # fewer than DEFAULT_KLINE_COUNT keeps everything
    assert rows[-1]["date"] == date(2026, 1, 31)


@pytest.mark.asyncio
async def test_default_cap_applies_without_start_date():
    from datetime import timedelta

    from tdx_harness.http import make_transport

    # 720 distinct daily bars: two 500-row service pages cover the history.
    start = date(2024, 1, 1)
    bars = [
        {
            "datetime": (start + timedelta(days=i)).isoformat(),
            "open": 10,
            "high": 13,
            "low": 9,
            "close": 12,
            "volume": 1,
        }
        for i in range(720)
    ]
    pages = [bars[offset : offset + 500] for offset in (0, 500)]
    # The service pages newest-first: offset 0 returns the newest window.
    pages.reverse()
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        transport=make_transport(kline_pages=pages),
    )
    rows = await adapter.fetch_price("600519.XSHG", "cn", "1d")
    assert len(rows) == DEFAULT_KLINE_COUNT
    # The newest 700 of 720 bars: the first kept bar skips the oldest 20.
    expected_first = date.fromisoformat(bars[20]["datetime"])
    assert rows[0]["date"] == expected_first
    assert rows[-1]["date"] == date.fromisoformat(bars[-1]["datetime"])


@pytest.mark.asyncio
async def test_date_range_validation(upstream):
    with pytest.raises(SourceError, match="invalid date range"):
        await upstream.fetch_price("600519.XSHG", "cn", "1d", start_date=date(2026, 2, 11), end_date=date(2026, 2, 10))


@pytest.mark.asyncio
async def test_incomplete_empty_page_fails():
    from tdx_harness.http import make_transport

    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        transport=make_transport(klines=[], kline_meta={"complete": False, "count": 0, "offset": 0, "limit": 1000}),
    )
    with pytest.raises(SourceError, match="empty page with an incomplete status"):
        await adapter.fetch_price("600519.XSHG", "cn", "1d")


@pytest.mark.asyncio
async def test_meta_contract_violations_fail():
    from tdx_harness.http import make_transport

    bad_meta = {"complete": True, "count": 2, "offset": 0, "limit": 1000}
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        transport=make_transport(kline_meta=bad_meta),
    )
    with pytest.raises(SourceError, match="count 2"):
        await adapter.fetch_price("600519.XSHG", "cn", "1d")


@pytest.mark.asyncio
async def test_minute_klines_keep_datetime(upstream):
    from datetime import datetime

    from tdx_harness.http import make_transport

    bars = [
        {"datetime": "2026-02-10 09:31", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 5},
        {"datetime": "2026-02-10 09:32", "open": 10, "high": 13, "low": 9, "close": 12, "volume": 6},
    ]
    adapter = TdxUpstream("https://tdx.fixture.invalid", transport=make_transport(klines=bars))
    rows = await adapter.fetch_price("600519.XSHG", "cn", "1m")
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
    rows = await adapter.fetch_price("AAPL", "us", "1d")
    assert rows[0]["low"] == 0.0
    assert rows[0]["high"] == 13.5
    assert rows[0]["close"] == -2.25
