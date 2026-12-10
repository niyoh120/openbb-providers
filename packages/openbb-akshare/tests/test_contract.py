"""Null-preserving normalization and the akshare-specific edge cells.

- one null OHLC cell keeps the rest of the bar, end to end through the Fetcher;
- pandas ``NaN`` and the upstream's suspension markers become ``null``;
- a symbol is always a string: the CLI's integer parsing result is rejected, blank too;
- a quoted name that is ``NaN`` becomes ``null``.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from openbb_akshare.adapter import AkshareUpstream
from openbb_akshare.models import AkshareHistoricalData, AkshareHistoricalFetcher, AkshareQuoteQueryParams


def bar(day: str, open_: object) -> dict:
    return {"日期": day, "开盘": open_, "最高": 13.0, "最低": 9.0, "收盘": 12.0, "成交量": 112, "成交额": 1344}


@pytest.mark.asyncio
async def test_bar_with_null_open_keeps_the_rest_through_the_fetcher(monkeypatch):
    class FakeAK:
        def stock_zh_a_hist_em(self, **kwargs):
            return pd.DataFrame([bar("2026-02-10", None), bar("2026-02-11", 10.0)])

    import sys

    monkeypatch.setitem(sys.modules, "akshare", FakeAK())
    adapter = AkshareUpstream()
    monkeypatch.setattr("openbb_akshare.models.AkshareUpstream", lambda: adapter)

    rows = await AkshareHistoricalFetcher.fetch_data(
        {"symbol": "600519.XSHG", "interval": "1d", "start_date": date(2026, 2, 10), "end_date": date(2026, 2, 11)}
    )

    assert len(rows) == 2
    assert isinstance(rows[0], AkshareHistoricalData)
    assert rows[0].open is None
    assert (rows[0].high, rows[0].low, rows[0].close) == (13.0, 9.0, 12.0)
    assert rows[1].open == 10.0


def test_model_accepts_a_null_cell():
    row = AkshareHistoricalData.model_validate(
        {"symbol": "600519.XSHG", "date": "2026-02-10", "open": None, "high": None, "low": 9.0, "close": 12.0}
    )
    assert row.open is None and row.high is None and row.close == 12.0


def test_nan_and_suspension_markers_are_null():
    from openbb_akshare.adapter import _optional_float

    assert _optional_float(float("nan")) is None
    assert _optional_float("-") is None
    assert _optional_float("--") is None
    assert _optional_float("") is None
    assert _optional_float(0) == 0.0
    with pytest.raises(Exception, match="non-numeric"):
        _optional_float("garbage")


def test_nan_name_is_null():
    from openbb_akshare.adapter import _optional_text

    assert _optional_text(float("nan")) is None
    assert _optional_text("  ") is None
    assert _optional_text("贵州茅台") == "贵州茅台"


def test_symbol_is_a_string_only():
    assert AkshareQuoteQueryParams(symbol="  600519.XSHG  ").symbol == "600519.XSHG"
    assert AkshareQuoteQueryParams(symbol="000001.XSHE").symbol == "000001.XSHE"
    # The CLI's ``literal_eval`` result (int/bool/negative) and a blank string
    # are rejected at validation time, before any request.
    for rejected in (1, 600519, True, -600519, "   "):
        with pytest.raises(ValueError):
            AkshareQuoteQueryParams(symbol=rejected)


def test_nonfinite_and_oversized_values_fail_fixed():
    """The string "NaN"/"±Infinity", the out-of-range "1e999" and a JSON integer
    beyond float range all fail with the fixed source error: a non-finite float
    would leak into the CLI's JSON as an illegal bare constant. pandas NaN and
    the suspension markers stay null; real zeros stay zeros."""
    from openbb_akshare.adapter import SourceError, _optional_float

    for rejected in ("NaN", "Infinity", "-Infinity", "1e999", 10**400):
        with pytest.raises(SourceError, match="AKShare returned a non-numeric value"):
            _optional_float(rejected)
        try:
            _optional_float(rejected)
        except SourceError as exc:
            text = str(exc)
            assert "NaN" not in text and "Infinity" not in text and "1e999" not in text
            assert exc.__cause__ is None

    assert _optional_float(0) == 0.0
    assert _optional_float("13.5") == 13.5
