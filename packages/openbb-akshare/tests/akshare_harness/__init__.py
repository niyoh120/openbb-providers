"""Test harness for the openbb_akshare package: sandbox guard + stubbed SDK calls.

``install_guard`` redirects ``~`` into the package ``user/`` profile and arms an
audit hook that blocks ``.env`` opens, writes outside the package tree and all
non-local sockets. ``install_fixture`` replaces the ``akshare`` module with a
synthetic stub that records every call — only the network layer is faked; the
real SDK's names and signatures are checked separately in ``test_sdk_contract``.
"""

from __future__ import annotations

import os
import pathlib
import sys
import types
from pathlib import Path

import pandas as pd

_DAY = "2026-02-10"

_PKG_DIR = Path(__file__).resolve().parent.parent.parent
_PROFILE_DIR = _PKG_DIR / "user"


def install_guard() -> None:
    """Redirect ``~`` into the package profile, then arm the sandbox audit hook."""
    profile = str(_PROFILE_DIR)
    original_expanduser = os.path.expanduser

    def expanduser(path):
        if isinstance(path, str) and (path == "~" or path.startswith("~/")):
            return profile + path[1:]
        return original_expanduser(path)

    os.path.expanduser = expanduser
    root = str(_PROFILE_DIR.parent.parent)

    def audit(event, args):
        if event == "open" and isinstance(args[0], (str, bytes)):
            path = pathlib.Path(os.fsdecode(args[0])).absolute()
            if path.name == ".env" and not path.is_relative_to(root):
                raise PermissionError("tests block real dotenv files")
            if ".openbb_platform" in path.parts and not path.is_relative_to(root):
                raise PermissionError("tests block real user settings")
            flags = args[2]
            if (
                flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
                and not path.is_relative_to(root)
                and str(path) != "/dev/null"
            ):
                raise PermissionError(f"tests write outside sandbox: {path}")
        if event in {"socket.getaddrinfo", "socket.connect"}:
            addr = args[0] if event == "socket.getaddrinfo" else args[1]
            if isinstance(addr, tuple):
                addr = addr[0]
            if addr not in (None, "::1", "localhost", "127.0.0.1"):
                raise PermissionError(f"tests forbid outbound connection: {addr}")

    sys.addaudithook(audit)


def install_fixture() -> None:
    """Install a recording akshare stub (synthetic frames, no network)."""
    from . import wire_log

    wire_log.reset()
    os.environ.setdefault("AKSHARE_ENABLED", "1")

    def record(provider, path, symbol):
        wire_log.append([provider, path, symbol])

    ak = types.ModuleType("akshare")

    def spot():
        record("akshare", "stock_zh_a_spot_em", None)
        # Same columns the upstream spot table carries (mirrors
        # ``scripts/akshare_probe_fixture.py``): the scan matches on the renamed
        # code column and reads the quote cells from the rest.
        return pd.DataFrame(
            [
                {
                    "代码": "600519",
                    "名称": "样例",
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

    def hist_em(**kwargs):
        record("akshare", "stock_zh_a_hist_em", kwargs.get("symbol"))
        if kwargs.get("symbol") == "600001":
            return pd.DataFrame()
        open_price = float("nan") if kwargs.get("symbol") == "600000" else 10
        return pd.DataFrame(
            [{"日期": _DAY, "开盘": open_price, "最高": 13, "最低": 9, "收盘": 12, "成交量": 112, "成交额": 1344}]
        )

    def hist_min_em(**kwargs):
        record("akshare", "stock_zh_a_hist_min_em", kwargs.get("symbol"))
        return pd.DataFrame(
            [{"时间": f"{_DAY} 09:31", "开盘": 10, "收盘": 12, "最高": 13, "最低": 9, "成交量": 112, "成交额": 1344}]
        )

    def individual_info_em(**kwargs):
        record("akshare", "stock_individual_info_em", kwargs.get("symbol"))
        return pd.DataFrame([{"item": "股票简称", "value": "样例"}, {"item": "最新", "value": 12.0}])

    def hk_spot_em():
        record("akshare", "stock_hk_spot_em", None)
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

    def hk_hist_em(**kwargs):
        record("akshare", "stock_hk_hist_em", kwargs.get("symbol"))
        return pd.DataFrame(
            [{"日期": _DAY, "开盘": 10, "最高": 13, "最低": 9, "收盘": 12, "成交量": 112, "成交额": 1344}]
        )

    def hk_hist_min_em(**kwargs):
        record("akshare", "stock_hk_hist_min_em", kwargs.get("symbol"))
        return pd.DataFrame(
            [{"时间": f"{_DAY} 09:35", "开盘": 10, "收盘": 12, "最高": 13, "最低": 9, "成交量": 112, "成交额": 1344}]
        )

    ak.stock_zh_a_spot_em = spot
    ak.stock_zh_a_hist_em = hist_em
    ak.stock_zh_a_hist_min_em = hist_min_em
    ak.stock_individual_info_em = individual_info_em
    ak.stock_hk_spot_em = hk_spot_em
    ak.stock_hk_hist_em = hk_hist_em
    ak.stock_hk_hist_min_em = hk_hist_min_em
    install_extended_fixture(ak)
    sys.modules["akshare"] = ak


def install_extended_fixture(ak: types.ModuleType) -> None:
    """Stub the search / futures / macro SDK surface (same recording contract)."""
    from . import wire_log

    def record(provider, path, symbol):
        wire_log.append([provider, path, symbol])

    def a_code_name():
        record("akshare", "stock_info_a_code_name", None)
        return pd.DataFrame(
            [
                {"code": "600519", "name": "贵州茅台"},
                {"code": "000999", "name": "样例"},
            ]
        )

    def hk_main_board_spot():
        record("akshare", "stock_hk_main_board_spot_em", None)
        return pd.DataFrame(
            [
                {"代码": "00700", "名称": "腾讯控股"},
                {"代码": "09988", "名称": "阿里巴巴-W"},
            ]
        )

    def futures_daily_sina(**kwargs):
        record("akshare", "futures_zh_daily_sina", kwargs.get("symbol"))
        if kwargs.get("symbol") == "XX0":
            return pd.DataFrame()
        return pd.DataFrame(
            [
                {
                    "date": "2026-02-10",
                    "open": 10,
                    "high": 13,
                    "low": 9,
                    "close": 12,
                    "volume": 112,
                    "hold": 55,
                    "settle": 11.5,
                },
                {
                    "date": "2025-11-13",
                    "open": 9,
                    "high": 12,
                    "low": 8,
                    "close": 11,
                    "volume": 90,
                    "hold": 54,
                    "settle": 10.5,
                },
            ]
        )

    def macro_gdp():
        record("akshare", "macro_china_gdp", None)
        return pd.DataFrame(
            [
                {"季度": "2024年第1季度", "国内生产总值-绝对值": 296299.0, "国内生产总值-同比增长": 5.3},
                {"季度": "2023年第4季度", "国内生产总值-绝对值": 345853.0, "国内生产总值-同比增长": 5.3},
            ]
        )

    def macro_cpi():
        record("akshare", "macro_china_cpi", None)
        return pd.DataFrame(
            [
                {"月份": "2024年2月份", "全国-当月": 100.7, "全国-同比增长": 0.7, "全国-环比增长": 1.0},
                {"月份": "2024年1月份", "全国-当月": 99.7, "全国-同比增长": -0.3, "全国-环比增长": 0.1},
                {"月份": "2023年12月份", "全国-当月": 100.1, "全国-同比增长": -0.3, "全国-环比增长": 0.1},
            ]
        )

    def macro_ppi():
        record("akshare", "macro_china_ppi", None)
        return pd.DataFrame(
            [
                {"月份": "2024年2月份", "当月": 97.3, "当月同比增长": -2.7, "累计": 96.4},
            ]
        )

    def macro_pmi():
        record("akshare", "macro_china_pmi", None)
        return pd.DataFrame(
            [
                {
                    "月份": "2024年2月份",
                    "制造业-指数": 49.1,
                    "制造业-同比增长": None,
                    "非制造业-指数": 51.4,
                    "非制造业-同比增长": None,
                },
            ]
        )

    def macro_money_supply_em():
        record("akshare", "macro_china_money_supply_em", None)
        return pd.DataFrame(
            [
                {
                    "月份": "2024年2月份",
                    "货币和准货币(M2)-同比增长": 8.7,
                    "货币(M1)-同比增长": 1.2,
                    "流通中的现金(M0)-同比增长": 9.7,
                },
            ]
        )

    def interest_rate_lpr_em():
        record("akshare", "interest_rate_lpr_em", None)
        return pd.DataFrame(
            [
                {"日期": "2026-02-20", "1年期LPR": 3.1, "5年期以上LPR": 3.6},
            ]
        )

    def interest_rate_shibor_js():
        record("akshare", "interest_rate_shibor_js", None)
        return pd.DataFrame(
            [
                {
                    "日期": "2026-02-10",
                    "O/N-定价": 1.4,
                    "1W-定价": 1.5,
                    "2W-定价": 1.6,
                    "1M-定价": 1.7,
                    "3M-定价": 1.7,
                    "6M-定价": 1.7,
                    "9M-定价": 1.8,
                    "1Y-定价": 1.8,
                },
            ]
        )

    ak.stock_info_a_code_name = a_code_name
    ak.stock_hk_main_board_spot_em = hk_main_board_spot
    ak.futures_zh_daily_sina = futures_daily_sina
    ak.macro_china_gdp = macro_gdp
    ak.macro_china_cpi = macro_cpi
    ak.macro_china_ppi = macro_ppi
    ak.macro_china_pmi = macro_pmi
    ak.macro_china_money_supply_em = macro_money_supply_em
    ak.interest_rate_lpr_em = interest_rate_lpr_em
    ak.interest_rate_shibor_js = interest_rate_shibor_js
