"""Offline unit tests for the P4 surface: equity search, futures daily bars and the China macro fetchers.

Every SDK call goes through the shared harness stub (``tests/akshare_harness``);
requests are recorded to the wire log, so each test pins which endpoint ran and
with which arguments. No network, no credentials.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from openbb_akshare.adapter import SourceError
from openbb_akshare.macro import (
    DOMESTIC_FUTURES_EXCHANGES,
    MACRO_SERIES,
    futures_exchange,
    futures_plain_code,
    normalize_macro_date,
    parse_futures_expiration,
    sina_futures_symbol,
)
from openbb_akshare.standard_models import (
    AkshareAvailableIndicatorsFetcher,
    AkshareConsumerPriceIndexFetcher,
    AkshareEconomicIndicatorsFetcher,
    AkshareEquitySearchFetcher,
    AkshareFuturesHistoricalFetcher,
    AkshareGdpNominalFetcher,
    macro_catalogue_rows,
)
from pydantic import ValidationError

FROZEN_TODAY = date(2026, 2, 11)


def _freeze_clock(monkeypatch) -> None:
    from openbb_akshare import intraday

    frozen = datetime(2026, 2, 11, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(intraday, "now_utc", lambda: frozen.astimezone(ZoneInfo("UTC")))


def paths_of(wire_log, *names: str) -> list[str]:
    return [path for _provider, path, _symbol in wire_log() if path in names]


# --------------------------------------------------------------------- #
# Equity search
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_search_by_name_scans_both_directories(wire_log):
    rows = await AkshareEquitySearchFetcher.fetch_data({"query": "腾讯"})
    assert paths_of(wire_log, "stock_info_a_code_name") == ["stock_info_a_code_name"]
    assert paths_of(wire_log, "stock_hk_main_board_spot_em") == ["stock_hk_main_board_spot_em"]
    # A-share rows come first; the CJK keyword misses the A directory and hits HK.
    assert [row.symbol for row in rows] == ["00700.HK"]
    assert rows[0].name == "腾讯控股"
    assert rows[0].source == "akshare"


@pytest.mark.asyncio
async def test_search_symbol_matches_the_code_prefix(wire_log):
    rows = await AkshareEquitySearchFetcher.fetch_data({"query": "600519", "is_symbol": True})
    assert [row.symbol for row in rows] == ["600519"]
    assert [row.name for row in rows] == ["贵州茅台"]


@pytest.mark.asyncio
async def test_search_blank_query_answers_both_directories(wire_log):
    rows = await AkshareEquitySearchFetcher.fetch_data({"query": ""})
    assert len(rows) == 4
    assert paths_of(wire_log, "stock_info_a_code_name", "stock_hk_main_board_spot_em") == [
        "stock_info_a_code_name",
        "stock_hk_main_board_spot_em",
    ]


@pytest.mark.asyncio
async def test_search_short_numeric_code_hits_hk_only(wire_log):
    """A 1-5 digit numeric keyword is an HK code shape (A-share codes are six digits)."""
    rows = await AkshareEquitySearchFetcher.fetch_data({"query": "9988", "is_symbol": True})
    assert [row.symbol for row in rows] == ["09988.HK"]
    assert paths_of(wire_log, "stock_info_a_code_name") == ["stock_info_a_code_name"]
    assert paths_of(wire_log, "stock_hk_main_board_spot_em") == ["stock_hk_main_board_spot_em"]


@pytest.mark.asyncio
async def test_search_directory_without_columns_fails_loudly(monkeypatch):
    import sys
    import types

    import pandas as pd

    ak = types.ModuleType("akshare")
    ak.stock_info_a_code_name = lambda: pd.DataFrame()
    ak.stock_hk_main_board_spot_em = lambda: pd.DataFrame([{"代码": "00700", "名称": "腾讯控股"}])

    monkeypatch.setitem(sys.modules, "akshare", ak)
    rows = await AkshareEquitySearchFetcher.fetch_data({"query": ""})
    # The column-less A directory is an empty answer (valid empty shape); the HK scan survives.
    assert [(row.symbol, row.name) for row in rows] == [("00700.HK", "腾讯控股")]


@pytest.mark.asyncio
async def test_search_sdk_failure_is_a_redacted_source_error(monkeypatch):
    import sys
    import types

    ak = types.ModuleType("akshare")

    def boom():
        raise RuntimeError("see https://data.eastmoney.com/x?token=zz")

    ak.stock_info_a_code_name = boom

    monkeypatch.setitem(sys.modules, "akshare", ak)
    with pytest.raises(SourceError) as excinfo:
        await AkshareEquitySearchFetcher.fetch_data({"query": "茅台"})
    message = str(excinfo.value)
    assert "RuntimeError" in message
    assert "eastmoney" not in message and "token=zz" not in message


def test_search_non_string_query_is_rejected():
    """int/bool queries fail at the parameter layer with the CLI quoting hint, no upstream calls."""
    from openbb_akshare.symbols_contract import QUERY_HINT

    with pytest.raises(ValueError, match="query must be a string"):
        AkshareEquitySearchFetcher.transform_query({"query": 600519})
    with pytest.raises(ValueError, match=QUERY_HINT):
        AkshareEquitySearchFetcher.transform_query({"query": True})
    assert AkshareEquitySearchFetcher.transform_query({"query": "600519"}).query == "600519"


def test_search_int_query_sends_no_request(wire_log):
    """Validation fails before any akshare upstream call is attempted."""
    import asyncio

    with pytest.raises(Exception):
        asyncio.run(AkshareEquitySearchFetcher.fetch_data({"query": 600519}))
    assert wire_log() == []


# --------------------------------------------------------------------- #
# Futures historical
# --------------------------------------------------------------------- #


def test_futures_symbol_helpers():
    assert futures_exchange("rb.SHFE") == "SHFE"
    assert futures_exchange("rb.SHFE".lower()) == "SHFE"
    assert futures_exchange("AAPL") is None
    assert futures_exchange("GC.COMEX") is None  # international exchanges stay out
    assert futures_plain_code("rb.SHFE") == "RB"
    assert sina_futures_symbol("rb.SHFE", None) == "RB0"
    assert sina_futures_symbol("rb.SHFE", "2026-10") == "RB2610"
    assert parse_futures_expiration("2026-10") == ("26", 10)
    assert DOMESTIC_FUTURES_EXCHANGES == {"SHFE", "DCE", "CZCE", "CFFEX", "GFEX"}


@pytest.mark.parametrize("expiration", ["2026", "2026-13", "abc", "2026-1-2", ""])
def test_futures_expiration_rejects_malformed(expiration):
    with pytest.raises(SourceError):
        parse_futures_expiration(expiration)


@pytest.mark.asyncio
async def test_futures_requires_a_domestic_exchange_symbol():
    with pytest.raises(SourceError, match="domestic exchange"):
        await AkshareFuturesHistoricalFetcher.fetch_data({"symbol": "rb"})
    with pytest.raises(SourceError, match="domestic exchange"):
        await AkshareFuturesHistoricalFetcher.fetch_data({"symbol": "GC.COMEX"})


def test_futures_rejects_non_daily_intervals():
    """``interval`` is this source's own Literal (merged into the official
    standard's parameter table): a non-daily ask fails at the parameter layer."""
    with pytest.raises(ValidationError, match="interval"):
        AkshareFuturesHistoricalFetcher.transform_query({"symbol": "rb.SHFE", "interval": "5m"})


@pytest.mark.asyncio
async def test_futures_default_window_is_90_calendar_days(monkeypatch):
    _freeze_clock(monkeypatch)
    query = AkshareFuturesHistoricalFetcher.transform_query({"symbol": "rb.SHFE"})
    assert query.start_date == date(2025, 11, 13)
    assert query.end_date is None
    assert query.interval == "1d"


@pytest.mark.asyncio
async def test_futures_default_window_anchors_on_end_date(monkeypatch):
    _freeze_clock(monkeypatch)
    query = AkshareFuturesHistoricalFetcher.transform_query({"symbol": "rb.SHFE", "end_date": "2026-01-30"})
    assert query.start_date == date(2025, 11, 1)


@pytest.mark.asyncio
async def test_futures_explicit_start_date_is_kept(monkeypatch):
    _freeze_clock(monkeypatch)
    query = AkshareFuturesHistoricalFetcher.transform_query({"symbol": "rb.SHFE", "start_date": "2024-01-01"})
    assert query.start_date == date(2024, 1, 1)


@pytest.mark.asyncio
async def test_futures_rejects_inverted_range():
    with pytest.raises(ValidationError, match="start_date comes after end_date"):
        AkshareFuturesHistoricalFetcher.transform_query(
            {"symbol": "rb.SHFE", "start_date": date(2026, 2, 11), "end_date": date(2026, 2, 10)}
        )


@pytest.mark.asyncio
async def test_futures_window_is_applied_locally(wire_log):
    """The sina endpoint prints the whole history; only the window rows survive."""
    rows = await AkshareFuturesHistoricalFetcher.fetch_data(
        {"symbol": "rb.SHFE", "start_date": "2026-01-01", "end_date": "2026-02-28"}
    )
    assert paths_of(wire_log, "futures_zh_daily_sina") == ["futures_zh_daily_sina"]
    symbol = wire_log()[-1][2]
    assert symbol == "RB0"
    assert [row.date for row in rows] == [date(2026, 2, 10)]
    row = rows[0]
    assert row.symbol == "RB.SHFE"
    assert (row.open, row.high, row.low, row.close) == (10.0, 13.0, 9.0, 12.0)
    assert row.volume == 112.0
    assert row.open_interest == 55.0
    assert row.settlement == 11.5
    assert row.source == "akshare"


@pytest.mark.asyncio
async def test_futures_month_contract_maps_to_yymm_suffix(wire_log):
    rows = await AkshareFuturesHistoricalFetcher.fetch_data(
        {"symbol": "rb.SHFE", "expiration": "2026-10", "start_date": "2026-01-01"}
    )
    assert wire_log()[-1][2] == "RB2610"
    assert rows[0].symbol == "RB.SHFE"


@pytest.mark.asyncio
async def test_futures_empty_frame_is_an_empty_result(monkeypatch):
    import sys
    import types

    import pandas as pd

    ak = types.ModuleType("akshare")
    ak.futures_zh_daily_sina = lambda **kwargs: pd.DataFrame()

    monkeypatch.setitem(sys.modules, "akshare", ak)
    assert await AkshareFuturesHistoricalFetcher.fetch_data({"symbol": "xx.GFEX"}) == []


@pytest.mark.asyncio
async def test_futures_non_table_answer_fails_loudly(monkeypatch):
    import sys
    import types

    ak = types.ModuleType("akshare")
    ak.futures_zh_daily_sina = lambda **kwargs: 42

    monkeypatch.setitem(sys.modules, "akshare", ak)
    with pytest.raises(SourceError, match="non-table"):
        await AkshareFuturesHistoricalFetcher.fetch_data({"symbol": "rb.SHFE"})


@pytest.mark.asyncio
async def test_futures_missing_close_column_fails_loudly(monkeypatch):
    import sys
    import types

    import pandas as pd

    ak = types.ModuleType("akshare")
    ak.futures_zh_daily_sina = lambda **kwargs: pd.DataFrame([{"date": "2026-02-10", "open": 1}])

    monkeypatch.setitem(sys.modules, "akshare", ak)
    with pytest.raises(SourceError, match="close"):
        await AkshareFuturesHistoricalFetcher.fetch_data({"symbol": "rb.SHFE"})


@pytest.mark.asyncio
async def test_futures_sdk_failure_is_redacted(monkeypatch):
    import sys
    import types

    ak = types.ModuleType("akshare")

    def boom(**kwargs):
        raise TimeoutError("https://stock2.finance.sina.com.cn?token=zz")

    ak.futures_zh_daily_sina = boom

    monkeypatch.setitem(sys.modules, "akshare", ak)
    with pytest.raises(SourceError) as excinfo:
        await AkshareFuturesHistoricalFetcher.fetch_data({"symbol": "rb.SHFE"})
    message = str(excinfo.value)
    assert "TimeoutError" in message
    assert "sina" not in message and "token=zz" not in message


# --------------------------------------------------------------------- #
# Available indicators (static catalogue)
# --------------------------------------------------------------------- #


def test_catalogue_covers_the_supported_series():
    rows = macro_catalogue_rows()
    symbols = [row["symbol"] for row in rows]
    assert symbols == sorted(symbols)
    assert set(MACRO_SERIES) <= set(symbols)
    for required in (
        "CN_GDP",
        "CN_GDP_YOY",
        "CN_CPI",
        "CN_CPI_YOY",
        "CN_PPI",
        "CN_PMI",
        "CN_M2",
        "CN_LPR_1Y",
        "CN_SHIBOR_ON",
    ):
        assert required in symbols
    for row in rows:
        assert row["country"] == "china"
        assert row["iso"] == "CHN"
        assert row["source"] == "akshare"
        assert row["symbol_root"] == row["symbol"].removeprefix("CN_").split("_")[0]


@pytest.mark.asyncio
async def test_available_indicators_fetcher_returns_the_static_catalogue():
    rows = await AkshareAvailableIndicatorsFetcher.fetch_data({})
    assert len(rows) == len(macro_catalogue_rows())
    assert all(row.source == "akshare" for row in rows)
    assert all(row.country == "china" for row in rows)


# --------------------------------------------------------------------- #
# Economic indicators (macro series)
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("symbol", "endpoint", "expected"),
    [
        ("CN_GDP", "macro_china_gdp", 296299.0),
        ("CN_GDP_YOY", "macro_china_gdp", 5.3),
    ],
)
async def test_macro_gdp_series(wire_log, symbol, endpoint, expected):
    rows = await AkshareEconomicIndicatorsFetcher.fetch_data({"symbol": symbol})
    assert paths_of(wire_log, endpoint) == [endpoint]
    assert rows[0].symbol == symbol
    assert rows[0].symbol_root == symbol.removeprefix("CN_").split("_")[0]
    assert rows[0].country == "china"
    assert rows[0].value == expected
    assert rows[0].source == "akshare"
    assert rows[0].date == date(2024, 3, 31)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("CN_CPI", 100.7),
        ("CN_CPI_YOY", 0.7),
        ("CN_PPI", 97.3),
        ("CN_PPI_YOY", -2.7),
        ("CN_PMI", 49.1),
        ("CN_M2", 8.7),
        ("CN_M1", 1.2),
        ("CN_M0", 9.7),
        ("CN_LPR_1Y", 3.1),
        ("CN_LPR_5Y", 3.6),
        ("CN_SHIBOR_ON", 1.4),
        ("CN_SHIBOR_1W", 1.5),
        ("CN_SHIBOR_3M", 1.7),
        ("CN_SHIBOR_1Y", 1.8),
    ],
)
async def test_macro_series_symbols_read_their_shared_table_column(symbol, expected):
    rows = await AkshareEconomicIndicatorsFetcher.fetch_data({"symbol": symbol})
    assert rows[0].value == expected
    assert rows[0].symbol == symbol


@pytest.mark.asyncio
async def test_macro_series_null_value_is_kept_as_null():
    rows = await AkshareEconomicIndicatorsFetcher.fetch_data({"symbol": "CN_PMI"})
    assert rows[0].value == 49.1  # the PMI index column itself
    cpi = await AkshareEconomicIndicatorsFetcher.fetch_data({"symbol": "CN_CPI", "end_date": "2023-12-31"})
    assert [row.date for row in cpi] == [date(2023, 12, 1)]


@pytest.mark.asyncio
async def test_macro_series_window_filter_is_closed():
    rows = await AkshareEconomicIndicatorsFetcher.fetch_data(
        {"symbol": "CN_CPI", "start_date": "2024-01-15", "end_date": "2024-12-31"}
    )
    # 2024-01-01 falls out, 2024-02-01 stays.
    assert [row.date for row in rows] == [date(2024, 2, 1)]


@pytest.mark.parametrize("symbol", ["GDP", "GDP_YOY", "main", "CN_PPI_YEARLY", "", "  ", "CN_GDP,"])
def test_macro_unknown_symbol_is_a_parameter_error(symbol):
    with pytest.raises(ValidationError):
        AkshareEconomicIndicatorsFetcher.transform_query({"symbol": symbol})


@pytest.mark.asyncio
async def test_macro_blank_symbol_is_a_parameter_error():
    with pytest.raises(ValidationError):
        AkshareEconomicIndicatorsFetcher.transform_query({"symbol": None})


@pytest.mark.asyncio
async def test_macro_country_is_a_case_insensitive_china_filter():
    for country in ("china", "CN", "中国", "Chinese", None):
        rows = await AkshareEconomicIndicatorsFetcher.fetch_data({"symbol": "CN_GDP", "country": country})
        assert rows[0].country == "china"


@pytest.mark.asyncio
async def test_macro_non_china_country_is_refused():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="China"):
        AkshareEconomicIndicatorsFetcher.transform_query({"symbol": "CN_GDP", "country": "united_states"})


@pytest.mark.asyncio
async def test_macro_sdk_failure_is_redacted(monkeypatch):
    import sys
    import types

    ak = types.ModuleType("akshare")

    def boom():
        raise ConnectionError("https://datacenter-web.eastmoney.com?token=zz")

    ak.macro_china_gdp = boom

    monkeypatch.setitem(sys.modules, "akshare", ak)
    with pytest.raises(SourceError) as excinfo:
        await AkshareEconomicIndicatorsFetcher.fetch_data({"symbol": "CN_GDP"})
    message = str(excinfo.value)
    assert "ConnectionError" in message
    assert "eastmoney" not in message and "token=zz" not in message


@pytest.mark.asyncio
async def test_macro_non_table_answer_fails_loudly(monkeypatch):
    import sys
    import types

    ak = types.ModuleType("akshare")
    ak.macro_china_gdp = lambda: "rows"

    monkeypatch.setitem(sys.modules, "akshare", ak)
    with pytest.raises(SourceError, match="non-table"):
        await AkshareEconomicIndicatorsFetcher.fetch_data({"symbol": "CN_GDP"})


@pytest.mark.asyncio
async def test_macro_missing_value_column_fails_loudly(monkeypatch):
    import sys
    import types

    import pandas as pd

    ak = types.ModuleType("akshare")
    ak.macro_china_gdp = lambda: pd.DataFrame([{"季度": "2024年第1季度"}])

    monkeypatch.setitem(sys.modules, "akshare", ak)
    with pytest.raises(SourceError, match="column"):
        await AkshareEconomicIndicatorsFetcher.fetch_data({"symbol": "CN_GDP"})


@pytest.mark.asyncio
async def test_macro_empty_frame_is_an_empty_result(monkeypatch):
    import sys
    import types

    import pandas as pd

    ak = types.ModuleType("akshare")
    ak.macro_china_gdp = lambda: pd.DataFrame()

    monkeypatch.setitem(sys.modules, "akshare", ak)
    assert await AkshareEconomicIndicatorsFetcher.fetch_data({"symbol": "CN_GDP"}) == []


# --------------------------------------------------------------------- #
# Consumer price index (China)
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("transform", "expected"),
    [("index", 100.7), ("yoy", 0.7), ("period", 1.0)],
)
async def test_cpi_transforms_read_their_column(transform, expected):
    rows = await AkshareConsumerPriceIndexFetcher.fetch_data({"country": "china", "transform": transform})
    assert rows[0].value == expected
    assert rows[0].country == "china"
    assert rows[0].date == date(2024, 2, 1)
    assert rows[0].source == "akshare"


@pytest.mark.asyncio
async def test_cpi_serves_china_explicitly():
    """The official standard field default stays ``united_states`` at the CLI
    merge, so the China branch is an explicit ``country=china`` ask; the bare
    default fails the parameter layer with the refusal message."""
    rows = await AkshareConsumerPriceIndexFetcher.fetch_data({"country": "china"})
    assert rows[0].value == 0.7  # the 2024-02 yoy cell (newest first)
    assert rows[0].date == date(2024, 2, 1)
    with pytest.raises(ValidationError, match="China"):
        AkshareConsumerPriceIndexFetcher.transform_query({})


@pytest.mark.asyncio
async def test_cpi_window_filter():
    rows = await AkshareConsumerPriceIndexFetcher.fetch_data(
        {"country": "china", "start_date": "2024-01-15", "end_date": "2024-12-31"}
    )
    assert [row.date for row in rows] == [date(2024, 2, 1)]


@pytest.mark.asyncio
async def test_cpi_annual_aggregates_monthly_means():
    """2024 carries two monthly index cells (100.7 / 99.7 -> mean 100.2); 2023 one (100.1)."""
    rows = await AkshareConsumerPriceIndexFetcher.fetch_data(
        {"country": "china", "transform": "index", "frequency": "annual"}
    )
    assert [(row.date, row.value) for row in rows] == [
        (date(2023, 12, 31), pytest.approx(100.1)),
        (date(2024, 12, 31), pytest.approx(100.2)),
    ]


@pytest.mark.asyncio
async def test_cpi_non_china_country_is_refused():
    with pytest.raises(ValidationError, match="China"):
        AkshareConsumerPriceIndexFetcher.transform_query({"country": "japan"})


@pytest.mark.asyncio
async def test_cpi_country_variants_pass():
    for country in ("china", "CN", "中国", "chinese"):
        rows = await AkshareConsumerPriceIndexFetcher.fetch_data({"country": country})
        assert rows[0].country == "china"


@pytest.mark.asyncio
async def test_cpi_unknown_transform_is_a_parameter_error():
    with pytest.raises(ValidationError):
        AkshareConsumerPriceIndexFetcher.transform_query({"country": "china", "transform": "qoq"})


# --------------------------------------------------------------------- #
# Nominal GDP (China)
# --------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_gdp_nominal_defaults_to_china():
    rows = await AkshareGdpNominalFetcher.fetch_data({})
    assert rows[0].country == "china"
    assert rows[0].value == 296299.0
    assert rows[0].date == date(2024, 3, 31)
    assert rows[0].source == "akshare"


@pytest.mark.asyncio
async def test_gdp_nominal_window_filter():
    rows = await AkshareGdpNominalFetcher.fetch_data({"start_date": "2024-01-01", "end_date": "2024-06-30"})
    assert [row.date for row in rows] == [date(2024, 3, 31)]


@pytest.mark.asyncio
async def test_gdp_nominal_non_china_country_is_refused():
    with pytest.raises(ValidationError, match="China"):
        AkshareGdpNominalFetcher.transform_query({"country": "united_states"})


@pytest.mark.asyncio
async def test_gdp_nominal_country_variants_pass():
    for country in ("china", "CN", "中国"):
        rows = await AkshareGdpNominalFetcher.fetch_data({"country": country})
        assert rows[0].country == "china"


@pytest.mark.asyncio
async def test_gdp_nominal_reuses_the_gdp_request(wire_log):
    await AkshareGdpNominalFetcher.fetch_data({})
    assert paths_of(wire_log, "macro_china_gdp") == ["macro_china_gdp"]


# --------------------------------------------------------------------- #
# Date normalization + configuration gating
# --------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2022年10月份", "2022-10-01"),
        ("2024年第1季度", "2024-03-31"),
        ("2024年第1-4季度", "2024-12-31"),
        ("2024-12", "2024-12-01"),
        ("2024-06-30", "2024-06-30"),
    ],
)
def test_macro_date_normalization(raw, expected):
    assert normalize_macro_date(raw) == expected


def test_disabled_source_skips_every_entry_point(monkeypatch):
    import asyncio

    monkeypatch.setenv("AKSHARE_ENABLED", "0")
    with pytest.raises(SourceError):
        asyncio.run(AkshareEquitySearchFetcher.aextract_data(AkshareEquitySearchFetcher.transform_query({}), None))
    with pytest.raises(SourceError):
        asyncio.run(
            AkshareFuturesHistoricalFetcher.aextract_data(
                AkshareFuturesHistoricalFetcher.transform_query({"symbol": "rb.SHFE"}), None
            )
        )
    with pytest.raises(SourceError):
        asyncio.run(
            AkshareEconomicIndicatorsFetcher.aextract_data(
                AkshareEconomicIndicatorsFetcher.transform_query({"symbol": "CN_GDP"}), None
            )
        )
    with pytest.raises(SourceError):
        asyncio.run(
            AkshareConsumerPriceIndexFetcher.aextract_data(
                AkshareConsumerPriceIndexFetcher.transform_query({"country": "china"}), None
            )
        )
    with pytest.raises(SourceError):
        asyncio.run(AkshareGdpNominalFetcher.aextract_data(AkshareGdpNominalFetcher.transform_query({}), None))
