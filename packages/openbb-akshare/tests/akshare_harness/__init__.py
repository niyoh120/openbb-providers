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
    sys.modules["akshare"] = ak
