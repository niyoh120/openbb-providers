"""Regression tests for the short-circuit payload guards (2026-12 review fixes).

- a column-less (or empty) CN spot snapshot is "no data" (EmptyResponseError ->
  empty success at the Fetcher), never the historical ``KeyError: 'symbol'``;
- a non-DataFrame history answer (scalar ``42``) fails loudly (SourceError)
  instead of silently posing as an empty window; the raw value is not echoed;
- a spot table missing an expected column fails with the source's own error.
"""

from __future__ import annotations

import pandas as pd
import pytest
from openbb_akshare.adapter import AkshareUpstream, EmptyResponseError, SourceError
from openbb_akshare.models import AkshareHistoricalFetcher, AkshareQuoteFetcher


@pytest.mark.asyncio
async def test_cn_columnless_snapshot_is_empty_response(monkeypatch):
    """``stock_zh_a_spot_em`` returning ``pd.DataFrame()`` maps to the empty contract."""

    class FakeAK:
        calls = 0

        def stock_zh_a_spot_em(self):
            FakeAK.calls += 1
            return pd.DataFrame()

        def stock_individual_info_em(self, **kwargs):  # must never be reached
            raise AssertionError("an empty snapshot must not trigger the per-symbol fallback")

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    with pytest.raises(EmptyResponseError, match="empty A-share quote snapshot"):
        await AkshareUpstream().fetch_quote("600519.XSHG")
    assert FakeAK.calls == 1


@pytest.mark.asyncio
async def test_cn_columnless_snapshot_is_an_empty_success_through_the_fetcher(monkeypatch):
    """End to end: EmptyResponseError maps to ``[]`` (exit 0 semantics), one SDK call."""

    class FakeAK:
        calls = 0

        def stock_zh_a_spot_em(self):
            FakeAK.calls += 1
            return pd.DataFrame()

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    rows = await AkshareQuoteFetcher.fetch_data({"symbol": "600519.XSHG"})
    assert rows == []
    assert FakeAK.calls == 1


@pytest.mark.asyncio
async def test_cn_spot_table_missing_a_column_is_an_error(monkeypatch):
    """A non-empty table without the expected columns fails loudly before the scan."""

    class FakeAK:
        def stock_zh_a_spot_em(self):
            return pd.DataFrame([{"代码": "600519", "名称": "贵州茅台", "最新价": 12.0}])

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    with pytest.raises(SourceError, match="snapshot is missing the"):
        await AkshareUpstream().fetch_quote("600519.XSHG")


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [42, "nope", {"rows": []}, ["rows"]])
async def test_history_scalar_answer_is_a_short_circuit_error(monkeypatch, answer):
    """A non-DataFrame history answer fails loudly; the raw value stays out of the message."""

    class FakeAK:
        def stock_zh_a_hist_em(self, **kwargs):
            return answer

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    with pytest.raises(SourceError, match="non-table answer") as excinfo:
        await AkshareUpstream().fetch_price("600519.XSHG", "cn", "1d")
    message = str(excinfo.value)
    assert "non-table answer" in message
    assert repr(answer) not in message
    assert excinfo.value.__cause__ is None


@pytest.mark.asyncio
async def test_cn_spot_non_table_is_a_short_circuit_error(monkeypatch):
    """A non-DataFrame spot answer (42) fails before ``.rename``: 1 call, fixed message."""

    class FakeAK:
        calls = 0

        def stock_zh_a_spot_em(self):
            FakeAK.calls += 1
            return 42

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    with pytest.raises(SourceError, match="non-table answer") as excinfo:
        await AkshareUpstream().fetch_quote("600519.XSHG")
    message = str(excinfo.value)
    assert "non-table answer" in message
    assert "AttributeError" not in message and "rename" not in message
    assert FakeAK.calls == 1
    assert excinfo.value.__cause__ is None


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["nope", {"代码": []}, ["rows"]])
async def test_cn_spot_non_table_shapes_are_short_circuit_errors(monkeypatch, answer):

    class FakeAK:
        def stock_zh_a_spot_em(self):
            return answer

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    with pytest.raises(SourceError, match="non-table answer"):
        await AkshareUpstream().fetch_quote("600519.XSHG")


@pytest.mark.asyncio
async def test_hk_spot_non_table_is_a_short_circuit_error(monkeypatch):
    """A non-DataFrame HK snapshot (42) fails before ``.empty``: 1 call, fixed message."""

    class FakeAK:
        calls = 0

        def stock_hk_spot_em(self):
            FakeAK.calls += 1
            return 42

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    with pytest.raises(SourceError, match="non-table answer") as excinfo:
        await AkshareUpstream().fetch_quote("00700.HK")
    message = str(excinfo.value)
    assert "non-table answer" in message
    assert "AttributeError" not in message and "empty" not in message
    assert FakeAK.calls == 1
    assert excinfo.value.__cause__ is None


@pytest.mark.asyncio
async def test_history_none_and_columnless_frames_stay_empty_successes(monkeypatch):
    """The documented empty shapes (None, no-column frame, zero-row frame) keep working."""

    class FakeAK:
        def __init__(self, frame):
            self.frame = frame

        def stock_zh_a_hist_em(self, **kwargs):
            return self.frame

    import sys

    for frame in (None, pd.DataFrame(), pd.DataFrame(columns=["日期", "开盘", "最高", "最低", "收盘"])):
        monkeypatch.setitem(sys.modules, "akshare", FakeAK(frame))
        rows = await AkshareHistoricalFetcher.fetch_data({"symbol": "600519.XSHG", "interval": "1d"})
        assert rows == []
