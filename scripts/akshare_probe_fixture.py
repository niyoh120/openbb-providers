"""Acceptance-run akshare SDK stub (no HTTP; deterministic pandas frames).

The real akshare SDK dials Eastmoney/Sina; in the probe every call is a
stubbed module attribute answering a one-row frame and recording the call on
the wire log. Frames mirror the verified column shapes (``代码``/``名称``/...
for spot tables, ``日期``/``开盘``/... for klines).
"""  # noqa: D205

from __future__ import annotations

import json
import os
import types
from datetime import datetime, timezone
from pathlib import Path

DAY = "2026-02-10"
NEWS_STAMP = "2026-04-14 09:31"


def _wire_path() -> Path:
    return Path(os.environ["FA_PROBE_HOME"]) / "wire.ndjson"


def _record(entry: dict) -> None:
    with _wire_path().open("a") as file:
        file.write(json.dumps(entry) + "\n")


def _spot_frame():
    import pandas as pd

    _record({"host": "akshare-sdk", "method": "SDK", "path": "stock_zh_a_spot_em", "query": {}, "body": {}})
    return pd.DataFrame(
        [
            {
                "代码": "600519",
                "名称": "贵州茅台",
                "最新价": 12.0,
                "今开": 10,
                "最高": 13,
                "最低": 9,
                "昨收": 11,
                "成交量": 112,
                "涨跌额": 1,
                "涨跌幅": 9.09,
            },
        ]
    )


def _hk_spot_frame():
    import pandas as pd

    _record({"host": "akshare-sdk", "method": "SDK", "path": "stock_hk_spot_em", "query": {}, "body": {}})
    return pd.DataFrame(
        [
            {
                "代码": "00700",
                "名称": "腾讯控股",
                "最新价": 12.0,
                "今开": 10,
                "最高": 13,
                "最低": 9,
                "昨收": 11,
                "成交量": 112,
                "涨跌额": 1,
                "涨跌幅": 9.09,
            }
        ]
    )


def _hist_frame(**kwargs):
    import pandas as pd

    _record({"host": "akshare-sdk", "method": "SDK", "path": "stock_zh_a_hist", "query": dict(kwargs), "body": {}})
    return pd.DataFrame([{"日期": DAY, "开盘": 10, "最高": 13, "最低": 9, "收盘": 12, "成交量": 112, "成交额": 1344}])


def _hist_frame_em(**kwargs):
    """akshare 1.20.x ``stock_zh_a_hist_em`` (the renamed daily/weekly/monthly endpoint)."""
    import pandas as pd

    _record({"host": "akshare-sdk", "method": "SDK", "path": "stock_zh_a_hist", "query": dict(kwargs), "body": {}})
    return pd.DataFrame([{"日期": DAY, "开盘": 10, "最高": 13, "最低": 9, "收盘": 12, "成交量": 112, "成交额": 1344}])


def _hist_min_frame(**kwargs):
    import pandas as pd

    _record(
        {"host": "akshare-sdk", "method": "SDK", "path": "stock_zh_a_hist_min_em", "query": dict(kwargs), "body": {}}
    )
    return pd.DataFrame(
        [{"时间": f"{DAY} 09:31", "开盘": 10, "收盘": 12, "最高": 13, "最低": 9, "成交量": 112, "成交额": 1344}]
    )


def _hk_hist_frame(**kwargs):
    import pandas as pd

    _record({"host": "akshare-sdk", "method": "SDK", "path": "stock_hk_hist", "query": dict(kwargs), "body": {}})
    return pd.DataFrame([{"日期": DAY, "开盘": 10, "最高": 13, "最低": 9, "收盘": 12, "成交量": 112, "成交额": 1344}])


def _hk_hist_frame_em(**kwargs):
    """akshare 1.20.x ``stock_hk_hist_em`` (the renamed HK daily/weekly/monthly endpoint)."""
    import pandas as pd

    _record({"host": "akshare-sdk", "method": "SDK", "path": "stock_hk_hist", "query": dict(kwargs), "body": {}})
    return pd.DataFrame([{"日期": DAY, "开盘": 10, "最高": 13, "最低": 9, "收盘": 12, "成交量": 112, "成交额": 1344}])


def _hk_hist_min_frame(**kwargs):
    import pandas as pd

    _record({"host": "akshare-sdk", "method": "SDK", "path": "stock_hk_hist_min_em", "query": dict(kwargs), "body": {}})
    return pd.DataFrame(
        [{"时间": f"{DAY} 09:31", "开盘": 10, "收盘": 12, "最高": 13, "最低": 9, "成交量": 112, "成交额": 1344}]
    )


def install_akshare_stub() -> None:
    """Replace ``sys.modules['akshare']`` with the scripted SDK.

    ``AK_STUB_MODE`` scripts failure shapes for the payload-guard regression:
    ``SPOT_NONDF`` answers the A-share spot endpoint with a scalar (``42``);
    ``HK_NONDF`` answers the HK snapshot endpoint with a scalar. Every other
    function keeps the legal frames.
    """
    mode = os.environ.get("AK_STUB_MODE")
    ak = types.ModuleType("akshare")  # noqa: F841 - kept for readability; stub functions are attached below
    ak.stock_zh_a_spot_em = _spot_frame
    ak.stock_hk_spot_em = _hk_spot_frame
    if mode == "SPOT_NONDF":

        def _scalar_spot():
            _record({"host": "akshare-sdk", "method": "SDK", "path": "stock_zh_a_spot_em", "query": {}, "body": {}})
            return 42

        ak.stock_zh_a_spot_em = _scalar_spot
    if mode == "HK_NONDF":

        def _scalar_hk():
            _record({"host": "akshare-sdk", "method": "SDK", "path": "stock_hk_spot_em", "query": {}, "body": {}})
            return 42

        ak.stock_hk_spot_em = _scalar_hk
    ak.stock_zh_a_hist = _hist_frame
    ak.stock_zh_a_hist_em = _hist_frame_em
    ak.stock_zh_a_hist_min_em = _hist_min_frame
    ak.stock_hk_hist = _hk_hist_frame
    ak.stock_hk_hist_em = _hk_hist_frame_em
    ak.stock_hk_hist_min_em = _hk_hist_min_frame
    import sys

    sys.modules["akshare"] = ak


def utcstamp(year: int, month: int, day: int, hour: int = 15) -> int:
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp())
