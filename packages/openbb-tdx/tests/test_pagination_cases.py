"""Pagination edge cases from the review (reviewer-reproduced shapes).

- page 0 (09:35, 09:40) + page 1 (11:00, 11:05) merge into one ascending run;
- a repeated page (complete=False, rising cursor) stops the chain by dedupe +
  page budget, never loops or serves duplicated bars;
- a legitimate multi-page US session keeps its early bars, its post-midnight
  tail and one true trading-day order;
- a same-day out-of-order A-share page keeps its calendar date (no rollover);
- float meta values (0.0 / 1.0) and bools are rejected as contract violations.
"""

from __future__ import annotations

from datetime import date

import pytest
from openbb_tdx.adapter import SourceError as TdxSourceError
from openbb_tdx.adapter import TdxUpstream, _normalize_minute_session_rollover


def bar(stamp: str, volume: float) -> dict:
    return {"datetime": stamp, "open": 10, "high": 13, "low": 9, "close": 12, "volume": volume}


@pytest.mark.asyncio
async def test_same_day_out_of_order_cn_bars_do_not_roll_to_the_next_day():
    """A-share pages are not midnight-crossing: a decrease keeps the same date.

    The merged output is ascending (the merge sorts after the rollover pass);
    the wire-order decrease stays on its own calendar date.
    """
    from tdx_harness.http import make_transport

    page = [bar("2026-02-10 10:00", 1), bar("2026-02-10 09:31", 2)]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=page))
    rows = await adapter.fetch_price(
        "600519.XSHG", "cn", "30m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10)
    )

    # Both bars stay on 2026-02-10, ascending after the merge.
    assert [(row["date"].day, row["date"].hour, row["date"].minute) for row in rows] == [(10, 9, 31), (10, 10, 0)]
    assert {row["date"].date() for row in rows} == {date(2026, 2, 10)}


def test_rollover_is_gated_to_the_us_market():
    items = [
        {"date": __import__("datetime").datetime(2026, 2, 10, 23, 55)},
        {"date": __import__("datetime").datetime(2026, 2, 10, 0, 5)},
    ]
    # CN/HK: untouched
    assert [item["date"] for item in _normalize_minute_session_rollover(items, market="cn")] == [
        items[0]["date"],
        items[1]["date"],
    ]
    # US: the evening->morning step is a real wrap
    rolled = _normalize_minute_session_rollover(items, market="us")
    assert rolled[1]["date"] == __import__("datetime").datetime(2026, 2, 11, 0, 5)


def test_a_morning_decrease_is_not_a_wrap():
    """``10:00 -> 09:31`` is out of order, never a midnight wrap."""
    items = [
        {"date": __import__("datetime").datetime(2026, 2, 10, 10, 0)},
        {"date": __import__("datetime").datetime(2026, 2, 10, 9, 31)},
    ]
    rolled = _normalize_minute_session_rollover(items, market="us")
    assert [item["date"].date() for item in rolled] == [date(2026, 2, 10), date(2026, 2, 10)]


def test_float_and_bool_meta_values_are_rejected():
    """``0.0``/``1.0``/``True`` are contract violations: every numeric meta field is a real int."""
    from openbb_tdx.adapter import _validate_page_meta

    for bad_value in (0.0, 1.0, True):
        for field in ("offset", "limit", "count", "next_offset"):
            meta = {"complete": False, "offset": 0, "limit": 1000, "count": 1, "next_offset": 1}
            meta[field] = bad_value
            if field == "next_offset":
                meta["complete"] = False
            with pytest.raises(TdxSourceError, match="invalid"):
                _validate_page_meta(meta, rows=[{}], cursor=0)


@pytest.mark.asyncio
async def test_a_repeated_page_stops_by_complete_flag_and_dedupe():
    """Every page serves the same bars with complete=False: dedupe keeps one copy and the
    page budget stops the chain (never a loop, never duplicated bars as history).
    """
    from openbb_tdx.adapter import KLINE_MAX_PAGES
    from tdx_harness.http import make_transport

    page = [bar("2026-02-10 09:31", 1), bar("2026-02-10 09:32", 2)]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        "fixture-key",
        transport=make_transport(
            kline_pages=[page] * (KLINE_MAX_PAGES + 1), kline_pages_complete=[False] * (KLINE_MAX_PAGES + 5)
        ),
    )
    with pytest.raises(TdxSourceError, match="page budget"):
        await adapter.fetch_price("AAPL", "us", "1m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))


@pytest.mark.asyncio
async def test_two_pages_merge_into_one_ascending_run():
    """Page 0 (09:35, 09:40) + page 1 (11:00, 11:05): dedupe + ascending sort, 4 bars.

    The wire never interleaves sessions (each page holds a consecutive window
    of one wire order), so the merge must keep both pages in one ascending
    run and preserve every bar.
    """
    from tdx_harness.http import make_transport

    newest_page = [bar("2026-02-10 09:35", 1), bar("2026-02-10 09:40", 2)]
    older_page = [bar("2026-02-10 11:00", 3), bar("2026-02-10 11:05", 4)]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        "fixture-key",
        transport=make_transport(kline_pages=[newest_page, older_page]),
    )
    rows = await adapter.fetch_price(
        "600519.XSHG", "cn", "5m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10)
    )

    assert [row["volume"] for row in rows] == [1.0, 2.0, 3.0, 4.0]
    stamps = [row["date"] for row in rows]
    assert stamps == sorted(stamps)
    assert [(row["date"].hour, row["date"].minute) for row in rows] == [(9, 35), (9, 40), (11, 0), (11, 5)]


@pytest.mark.asyncio
async def test_anomalous_page_order_still_returns_ascending():
    """An upstream that serves the older page first still yields ascending history
    (dedupe + sort happen after the rollover pass, so page order cannot leak).
    """
    from tdx_harness.http import make_transport

    newer = [bar("2026-02-10 09:40", 2)]
    older = [bar("2026-02-10 09:35", 1)]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        "fixture-key",
        transport=make_transport(kline_pages=[older, newer]),
    )
    rows = await adapter.fetch_price(
        "600519.XSHG", "cn", "5m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10)
    )

    assert [row["volume"] for row in rows] == [1.0, 2.0]
    stamps = [row["date"] for row in rows]
    assert stamps == sorted(stamps)


@pytest.mark.asyncio
async def test_duplicate_bars_inside_one_page_are_deduped_not_rolled():
    """A bar repeated on the wire is one bar; the repeat must not look like a wrap."""
    from tdx_harness.http import make_transport

    page = [bar("2026-02-10 09:31", 1), bar("2026-02-10 09:31", 1), bar("2026-02-10 09:32", 2)]
    adapter = TdxUpstream("https://tdx.fixture.invalid", "fixture-key", transport=make_transport(klines=page))
    rows = await adapter.fetch_price("AAPL", "us", "1m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 10))

    assert [row["volume"] for row in rows] == [1.0, 2.0]
    assert [row["date"].day for row in rows] == [10, 10]


@pytest.mark.asyncio
async def test_multi_page_us_session_keeps_early_bars_and_order():
    """Two pages of one US session: 21:30/23:55 then 00:05/04:00 -> one trading order."""
    from tdx_harness.http import make_transport

    newest_page = [bar("2026-02-10 00:05", 3), bar("2026-02-10 04:00", 4)]
    older_page = [bar("2026-02-10 21:30", 1), bar("2026-02-10 23:55", 2)]
    adapter = TdxUpstream(
        "https://tdx.fixture.invalid",
        "fixture-key",
        transport=make_transport(kline_pages=[newest_page, older_page]),
    )
    rows = await adapter.fetch_price("AAPL", "us", "60m", start_date=date(2026, 2, 10), end_date=date(2026, 2, 11))

    assert [row["volume"] for row in rows] == [1.0, 2.0, 3.0, 4.0]
    assert [(row["date"].day, row["date"].hour) for row in rows] == [(10, 21), (10, 23), (11, 0), (11, 4)]
    timestamps = [row["date"] for row in rows]
    assert timestamps == sorted(timestamps)
