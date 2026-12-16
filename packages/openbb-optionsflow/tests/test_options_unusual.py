"""Unit tests for query validation, SQL pushdown accuracy, row normalization and failure handling."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

import pytest
from openbb_optionsflow.errors import OptionsflowConfigError, OptionsflowUpstreamError
from openbb_optionsflow.models import (
    OptionsflowUnusualData,
    OptionsflowUnusualFetcher,
    OptionsflowUnusualQueryParams,
)
from openbb_optionsflow.source import (
    OptionsflowSource,
    UnusualFlowQuery,
    build_contract_symbol,
    build_unusual_sql,
    et_day_utc_bounds,
    infer_sentiment,
)

from .conftest import FakePgWire, sample_db_row


def test_et_day_utc_bounds_handles_edt_and_est() -> None:
    # Summer (EDT, UTC-4): 2026-05-15 00:00 ET -> 04:00 UTC; 23:59:59.999999 ET -> next day 03:59:59.999999 UTC
    start_edt, end_edt = et_day_utc_bounds(date(2026, 5, 15), date(2026, 5, 15))
    assert start_edt == datetime(2026, 5, 15, 4, 0, 0, tzinfo=timezone.utc)
    assert end_edt == datetime(2026, 5, 16, 3, 59, 59, 999999, tzinfo=timezone.utc)

    # Winter (EST, UTC-5): 2026-01-15 00:00 ET -> 05:00 UTC; 23:59:59.999999 ET -> next day 04:59:59.999999 UTC
    start_est, end_est = et_day_utc_bounds(date(2026, 1, 15), date(2026, 1, 15))
    assert start_est == datetime(2026, 1, 15, 5, 0, 0, tzinfo=timezone.utc)
    assert end_est == datetime(2026, 1, 16, 4, 59, 59, 999999, tzinfo=timezone.utc)


def test_query_defaults_seven_day_et_window() -> None:
    q = OptionsflowUnusualQueryParams(end_date="2026-05-20")
    assert q.end_date == date(2026, 5, 20)
    assert q.start_date == date(2026, 5, 13)
    assert q.limit == 50
    assert q.sort_by == "timestamp"
    assert q.sort_dir == "desc"


@pytest.mark.parametrize(
    ("side", "opt", "expected"),
    [
        ("Ask", "call", "bullish"),
        ("Ask", "C", "bullish"),
        ("Bid", "call", "bearish"),
        ("Bid", "C", "bearish"),
        ("Ask", "put", "bearish"),
        ("Ask", "P", "bearish"),
        ("Bid", "put", "bullish"),
        ("Bid", "P", "bullish"),
    ],
)
def test_infer_sentiment_unusual_whales_truth_table(side: str, opt: str, expected: str) -> None:
    assert infer_sentiment(side, opt) == expected


def test_build_contract_symbol_is_occ_compatible() -> None:
    sym = build_contract_symbol(" mstr ", date(2026, 4, 17), "put", 145.0)
    assert sym == "MSTR260417P00145000"
    fractional = build_contract_symbol("SPY", date(2026, 9, 18), "call", 602.5)
    assert fractional == "SPY260918C00602500"


def test_sql_pushdown_predicates_and_stable_ordering() -> None:
    req_bull = UnusualFlowQuery(
        start_date=date(2026, 5, 10),
        end_date=date(2026, 5, 15),
        symbol="TSLA",
        option_type="call",
        side="Ask",
        sentiment="bullish",
        expiration=date(2026, 6, 19),
        min_premium=250000.0,
        min_vol_oi=3.5,
        dte_min=5,
        dte_max=45,
        max_multileg_percent=0.1,
        interval_type="5Min",
        sort_by="premium",
        sort_dir="desc",
        limit=25,
    )
    sql, args = build_unusual_sql(req_bull)
    assert "((option_type = 'C' AND side = 'Ask') OR (option_type = 'P' AND side = 'Bid'))" in sql
    assert "symbol = $3" in sql
    assert "option_type = $4" in sql
    assert "side = $5" in sql
    assert "expiry = $6" in sql
    assert "premium >= $7" in sql
    assert "vol_oi >= $8" in sql
    assert "dte >= $9" in sql
    assert "dte <= $10" in sql
    assert "multileg_percent <= $11" in sql
    assert "LOWER(interval_type) = $12" in sql
    assert "ORDER BY premium DESC, timestamp DESC, id DESC LIMIT $13" in sql
    assert args[2:] == [
        "TSLA",
        "C",
        "Ask",
        date(2026, 6, 19),
        250000.0,
        3.5,
        5,
        45,
        0.1,
        "5min",
        25,
    ]

    req_bear = UnusualFlowQuery(
        start_date=date(2026, 5, 10),
        end_date=date(2026, 5, 15),
        sentiment="bearish",
        sort_by="timestamp",
        sort_dir="asc",
        limit=10,
    )
    sql_bear, args_bear = build_unusual_sql(req_bear)
    assert "((option_type = 'C' AND side = 'Bid') OR (option_type = 'P' AND side = 'Ask'))" in sql_bear
    assert "ORDER BY timestamp ASC, id ASC LIMIT $3" in sql_bear
    assert args_bear[2] == 10


@pytest.mark.parametrize(
    ("raw_opt", "expected_opt"),
    [("call", "call"), ("CALL", "call"), ("C", "call"), (" c ", "call"), ("put", "put"), ("PUT", "put"), ("P", "put")],
)
def test_query_normalizes_option_type_spellings(raw_opt: str, expected_opt: str) -> None:
    q = OptionsflowUnusualQueryParams(option_type=raw_opt)
    assert q.option_type == expected_opt


@pytest.mark.parametrize(
    ("raw_side", "expected_side"),
    [("Bid", "Bid"), ("bid", "Bid"), (" BID ", "Bid"), ("Ask", "Ask"), ("ask", "Ask"), ("ASK", "Ask")],
)
def test_query_normalizes_side_spellings(raw_side: str, expected_side: str) -> None:
    q = OptionsflowUnusualQueryParams(side=raw_side)
    assert q.side == expected_side


@pytest.mark.parametrize(
    ("bad_params", "match"),
    [
        ({"symbol": 600519}, "symbol must be a string"),
        ({"symbol": True}, "symbol must be a string"),
        ({"symbol": "   "}, "symbol must contain a ticker"),
        ({"start_date": "2026-05-20", "end_date": "2026-05-10"}, "start_date cannot be after end_date"),
        ({"start_date": 20260510}, "start_date must be a YYYY-MM-DD date"),
        ({"start_date": "20260510"}, "start_date must be in YYYY-MM-DD format"),
        ({"expiration": "2026/05/16"}, "expiration must be in YYYY-MM-DD format"),
        ({"expiration": True}, "expiration must be a YYYY-MM-DD date"),
        ({"option_type": "straddle"}, "option_type must be 'call' or 'put'"),
        ({"option_type": 1}, "option_type must be a string"),
        ({"side": "mid"}, "side must be 'Bid' or 'Ask'"),
        ({"sentiment": "neutral"}, "sentiment must be 'bullish' or 'bearish'"),
        ({"max_multileg_percent": 10}, "decimal ratio between 0.0 and 1.0"),
        ({"max_multileg_percent": -0.01}, "decimal ratio between 0.0 and 1.0"),
        ({"max_multileg_percent": float("nan")}, "must be a finite number"),
        ({"min_premium": True}, "must be a number, not a bool"),
        ({"min_premium": "true"}, "must be a number, not a bool"),
        ({"min_vol_oi": float("inf")}, "must be a finite number"),
        ({"dte_min": 30, "dte_max": 10}, "dte_min 30 is greater than dte_max 10"),
        ({"dte_min": False}, "must be a number, not a bool"),
        ({"interval_type": "   "}, "interval_type must be a non-empty string"),
        ({"interval_type": 5}, "interval_type must be a string"),
        ({"limit": 0}, "greater than or equal to 1"),
        ({"limit": 1001}, "less than or equal to 1000"),
        ({"limit": True}, "must be a number, not a bool"),
    ],
)
def test_invalid_query_params_rejected_with_zero_db_calls(
    pg_wire: FakePgWire,
    bad_params: dict[str, Any],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        OptionsflowUnusualFetcher.transform_query(bad_params)
    assert pg_wire.connect_attempts == 0


@pytest.mark.asyncio
async def test_fetcher_end_to_end_maps_put_bid_as_bullish(pg_wire: FakePgWire) -> None:
    pg_wire.rows = [
        sample_db_row(
            symbol="MSTR",
            expiry=date(2026, 4, 17),
            option_type="P",
            strike=145.0,
            side="Bid",
            avg_fill=4.56,
            premium=123000.0,
            dte=92,
            interval_volume=1234,
            open_interest=432,
            vol_oi=2.86,
            otm_percent=0.10,
            bid_percent=70,
            ask_percent=30,
            multileg_percent=0.125,
            interval_type="5Min",
        )
    ]

    annotated = await OptionsflowUnusualFetcher.fetch_data(
        {"symbol": "mstr", "start_date": "2026-01-01", "end_date": "2026-01-06"},
        credentials={},
    )
    assert len(annotated.result) == 1
    row = annotated.result[0]
    assert isinstance(row, OptionsflowUnusualData)
    assert row.underlying_symbol == "MSTR"
    assert row.contract_symbol == "MSTR260417P00145000"
    assert row.option_type == "put"
    assert row.side == "Bid"
    # Put @ Bid -> seller aggressor on puts -> bullish
    assert row.sentiment == "bullish"
    assert row.average_price == 4.56
    assert row.total_value == 123000.0
    assert row.otm_percent == 0.10
    assert row.multileg_percent == 0.125
    assert row.bid_percent == 70
    assert row.ask_percent == 30
    assert row.interval_type == "5Min"
    assert row.source == "optionsflow"
    assert annotated.metadata["returned"] == 1
    assert len(pg_wire.calls) == 1
    assert pg_wire.calls[0].closed is True


@pytest.mark.asyncio
async def test_empty_result_returns_empty_list_without_raising(pg_wire: FakePgWire) -> None:
    pg_wire.rows = []
    annotated = await OptionsflowUnusualFetcher.fetch_data(
        {"symbol": "NVDA", "start_date": "2026-04-01", "end_date": "2026-04-05"},
        credentials={},
    )
    assert annotated.result == []
    assert annotated.metadata == {
        "returned": 0,
        "limit": 50,
        "start_date": "2026-04-01",
        "end_date": "2026-04-05",
        "sort_by": "timestamp",
        "sort_dir": "desc",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad_override", "match"),
    [
        ({"premium": float("nan")}, "non-numeric premium"),
        ({"strike": float("inf")}, "non-numeric strike"),
        ({"strike": -10.0}, "negative strike"),
        ({"option_type": "X"}, "invalid option_type"),
        ({"side": "Mid"}, "invalid side"),
        ({"dte": True}, "non-integer dte"),
        ({"symbol": ""}, "empty symbol"),
    ],
)
async def test_malformed_db_row_raises_upstream_error_and_closes_conn(
    pg_wire: FakePgWire,
    bad_override: dict[str, Any],
    match: str,
) -> None:
    pg_wire.rows = [sample_db_row(**bad_override)]
    with pytest.raises(OptionsflowUpstreamError, match=match):
        await OptionsflowUnusualFetcher.fetch_data(
            {"start_date": "2026-04-20", "end_date": "2026-04-27"},
            credentials={},
        )
    assert pg_wire.calls[0].closed is True


@pytest.mark.asyncio
async def test_connection_and_query_failures_close_and_redact() -> None:
    import uuid

    pw = "secretpw_" + uuid.uuid4().hex[:12]
    wire_conn_err = FakePgWire(connect_error=OSError(f"{pw} connection refused"))
    src1 = OptionsflowSource(
        database_url=f"postgresql://admin:{pw}@127.0.0.1:5432/finance",
        connect_fn=wire_conn_err.connect,
    )
    req = UnusualFlowQuery(start_date=date(2026, 4, 20), end_date=date(2026, 4, 27))
    with pytest.raises(OptionsflowUpstreamError, match="connection failed: OSError") as exc1:
        await src1.fetch_unusual(req)
    assert pw not in str(exc1.value)

    wire_query_err = FakePgWire(fetch_error=RuntimeError("relation options_flow does not exist"))
    src2 = OptionsflowSource(
        database_url=f"postgresql://admin:{pw}@127.0.0.1:5432/finance",
        connect_fn=wire_query_err.connect,
    )
    with pytest.raises(OptionsflowUpstreamError, match="query failed: RuntimeError"):
        await src2.fetch_unusual(req)
    assert wire_query_err.calls[0].closed is True

    src_unconfigured = OptionsflowSource(database_url=None)
    with pytest.raises(OptionsflowConfigError, match="OPTIONSFLOW_DATABASE_URL"):
        await src_unconfigured.fetch_unusual(req)
