"""Window-mode edge cases (the paging-era shapes, re-expressed for the one-response contract).

- a same-day out-of-order A-share window keeps its calendar date (no rollover);
- an anomalous wire order (descending bars) still returns ascending history;
- a repeated bar inside one window answer is deduped, never read as a wrap;
- a US session crossing Beijing midnight arrives whole and rolls over in one pass;
- float meta values (0.0 / 1.0) and bools are rejected as contract violations;
- the directory endpoints keep their own offset/limit cursor contract.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from openbb_tdx.adapter import SourceError as TdxSourceError
from openbb_tdx.adapter import TdxUpstream, _normalize_minute_session_rollover


def bar(stamp: str, volume: float) -> dict:
    return {"datetime": stamp, "open": 10, "high": 13, "low": 9, "close": 12, "volume": volume}


@pytest.mark.asyncio
async def test_same_day_out_of_order_cn_bars_do_not_roll_to_the_next_day():
    """A-share windows are not midnight-crossing: a decrease keeps the same date.

    The output is ascending (the merge sorts after the rollover pass); the
    wire-order decrease stays on its own calendar date.
    """
    from tdx_harness.http import make_transport

    page = [bar("2026-02-10 10:00", 1), bar("2026-02-10 09:31", 2)]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=page))
    rows = (
        await adapter.fetch_price("600519.XSHG", "cn", "30m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))
    ).rows

    # Both bars stay on 2026-02-10, ascending after the merge.
    assert [(row["date"].day, row["date"].hour, row["date"].minute) for row in rows] == [(10, 9, 31), (10, 10, 0)]
    assert {row["date"].date() for row in rows} == {date(2026, 2, 10)}


def test_rollover_is_gated_to_the_us_market():
    items = [
        {"date": datetime(2026, 2, 10, 23, 55)},
        {"date": datetime(2026, 2, 10, 0, 5)},
    ]
    # CN/HK: untouched
    assert [item["date"] for item in _normalize_minute_session_rollover(items, market="cn")] == [
        items[0]["date"],
        items[1]["date"],
    ]
    # US: the evening->morning step is a real wrap
    rolled = _normalize_minute_session_rollover(items, market="us")
    assert rolled[1]["date"] == datetime(2026, 2, 11, 0, 5)


def test_a_morning_decrease_is_not_a_wrap():
    """``10:00 -> 09:31`` is out of order, never a midnight wrap."""
    items = [
        {"date": datetime(2026, 2, 10, 10, 0)},
        {"date": datetime(2026, 2, 10, 9, 31)},
    ]
    rolled = _normalize_minute_session_rollover(items, market="us")
    assert [item["date"].date() for item in rolled] == [date(2026, 2, 10), date(2026, 2, 10)]


@pytest.mark.asyncio
async def test_anomalous_window_order_still_returns_ascending():
    """An upstream that serves the window descending still yields ascending history
    (dedupe + sort happen after the rollover pass, so wire order cannot leak)."""
    from tdx_harness.http import make_transport

    bars = [bar("2026-02-10 09:40", 2), bar("2026-02-10 09:35", 1)]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars))
    rows = (
        await adapter.fetch_price("600519.XSHG", "cn", "5m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))
    ).rows

    assert [row["volume"] for row in rows] == [1.0, 2.0]
    stamps = [row["date"] for row in rows]
    assert stamps == sorted(stamps)


@pytest.mark.asyncio
async def test_duplicate_bars_inside_one_window_are_deduped_not_rolled():
    """A bar repeated on the wire is one bar; the repeat must not look like a wrap."""
    from tdx_harness.http import make_transport

    bars = [bar("2026-02-10 09:31", 1), bar("2026-02-10 09:31", 1), bar("2026-02-10 09:32", 2)]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars))
    rows = (
        await adapter.fetch_price("AAPL", "us", "1m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))
    ).rows

    assert [row["volume"] for row in rows] == [1.0, 2.0]
    assert [row["date"].day for row in rows] == [10, 10]


@pytest.mark.asyncio
async def test_whole_us_session_in_one_window_keeps_early_bars_and_order():
    """One US session in one response: 21:30/23:55 then 00:05/04:00 -> one trading order."""
    from tdx_harness.http import make_transport

    bars = [
        bar("2026-02-10 21:30", 1),
        bar("2026-02-10 23:55", 2),
        bar("2026-02-10 00:05", 3),
        bar("2026-02-10 04:00", 4),
    ]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=bars))
    rows = (
        await adapter.fetch_price("AAPL", "us", "60m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 11))
    ).rows

    assert [row["volume"] for row in rows] == [1.0, 2.0, 3.0, 4.0]
    assert [(row["date"].day, row["date"].hour) for row in rows] == [(10, 21), (10, 23), (11, 0), (11, 4)]
    timestamps = [row["date"] for row in rows]
    assert timestamps == sorted(timestamps)


@pytest.mark.parametrize(
    ("meta_overrides", "needle"),
    [
        ({"complete": "yes"}, "complete"),
        ({"complete": None}, "complete"),
        ({"count": True}, "count"),
        ({"count": 2.0}, "count"),
        ({"limit": True}, "limit"),
        ({"limit": 0}, "limit"),
        ({"limit": 500.0}, "limit"),
        ({"truncated": "maybe"}, "truncated"),
        ({"offset": 1}, "offset"),
        ({"offset": 0.0}, "offset"),
    ],
)
@pytest.mark.asyncio
async def test_window_meta_contract_violations_fail(meta_overrides, needle):
    """complete is bool, count/limit are exact ints (bool/float rejected),
    truncated is only None/"limit"/"max_window_bars", offset (if present) is int 0."""
    from tdx_harness.http import make_transport

    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        "fixture-key",
        transport=make_transport(kline_meta_overrides=meta_overrides),
    )
    with pytest.raises(TdxSourceError, match=needle):
        await adapter.fetch_price("600519.XSHG", "cn", "1d", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))


def test_float_and_bool_window_meta_values_are_rejected():
    """``0.0``/``1.0``/``True`` are contract violations: every numeric window meta
    field is a real int (the directory validator keeps the cursor checks)."""
    from openbb_tdx.adapter import _validate_directory_meta, _validate_window_meta

    for bad_value in (0.0, 1.0, True):
        for field in ("count", "limit"):
            meta = {"complete": True, "count": 1, "limit": 100, "truncated": None}
            meta[field] = bad_value
            with pytest.raises(TdxSourceError, match="invalid"):
                _validate_window_meta(meta, rows=[{}])

    # Directory paging keeps its own cursor contract (offset == cursor, real
    # next_offset) with the same exact-int strictness.
    with pytest.raises(TdxSourceError, match="offset"):
        _validate_directory_meta({"complete": True, "count": 1, "limit": 100, "offset": True}, rows=[{}], cursor=0)
    with pytest.raises(TdxSourceError, match="does not match"):
        _validate_directory_meta({"complete": True, "count": 1, "limit": 100, "offset": 5}, rows=[{}], cursor=0)
    with pytest.raises(TdxSourceError, match="next_offset"):
        _validate_directory_meta(
            {"complete": True, "count": 1, "limit": 100, "offset": 0, "next_offset": 1.0}, rows=[{}], cursor=0
        )
