"""Unit tests for query validation, SQL pushdown accuracy, row normalization and failure handling."""

from __future__ import annotations

import json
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
    normalize_flow_row,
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
    assert q.alert_kind == "interval"
    assert q.interval_type is None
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


def test_sql_pushdown_default_interval_kind_excludes_hot() -> None:
    """Default alert_kind='interval' must exclude 'Hot' rows to avoid twin-alert double counting."""
    sql, args = build_unusual_sql(UnusualFlowQuery(start_date=date(2026, 5, 10), end_date=date(2026, 5, 15)))
    assert "LOWER(interval_type) <> 'hot'" in sql and "LOWER(interval_type) =" not in sql
    assert args == [
        datetime(2026, 5, 10, 4, 0, tzinfo=timezone.utc),
        datetime(2026, 5, 16, 3, 59, 59, 999999, tzinfo=timezone.utc),
        50,
    ]


def test_sql_pushdown_hot_kind_matches_hot_sentinel() -> None:
    sql, args = build_unusual_sql(
        UnusualFlowQuery(start_date=date(2026, 5, 10), end_date=date(2026, 5, 15), alert_kind="hot")
    )
    assert "LOWER(interval_type) = 'hot'" in sql
    assert "LOWER(interval_type) <>" not in sql
    assert args[-1] == 50


def test_sql_pushdown_interval_type_narrows_granularity() -> None:
    sql, args = build_unusual_sql(
        UnusualFlowQuery(start_date=date(2026, 5, 10), end_date=date(2026, 5, 15), interval_type="5Min")
    )
    assert "LOWER(interval_type) = $3" in sql
    assert args[2] == "5min"
    assert "LOWER(interval_type) <>" not in sql


def test_sql_pushdown_rejects_hot_plus_interval_type_and_bad_alert_kind() -> None:
    base = {"start_date": date(2026, 5, 10), "end_date": date(2026, 5, 15)}
    with pytest.raises(ValueError, match="interval_type cannot be combined with alert_kind='hot'"):
        build_unusual_sql(UnusualFlowQuery(**base, alert_kind="hot", interval_type="5Min"))
    with pytest.raises(ValueError, match="alert_kind must be 'interval' or 'hot'"):
        build_unusual_sql(UnusualFlowQuery(**base, alert_kind="all"))  # type: ignore[arg-type]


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
        alert_kind="interval",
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
        ({"interval_type": 5}, "interval_type must be a minute-window string"),
        ({"interval_type": "Hot"}, "interval_type does not accept 'Hot'"),
        ({"interval_type": "hot"}, "interval_type does not accept 'hot'"),
        ({"interval_type": "0min"}, "positive minute-window granularity"),
        ({"interval_type": "5m"}, "positive minute-window granularity"),
        ({"interval_type": "all"}, "interval_type does not accept 'all'"),
        ({"interval_type": True}, "interval_type must be a minute-window string"),
        ({"alert_kind": "all"}, "alert_kind must be 'interval' or 'hot'"),
        ({"alert_kind": None}, "alert_kind must be 'interval' or 'hot'"),
        ({"alert_kind": True}, "alert_kind must be 'interval' or 'hot'"),
        ({"alert_kind": 5}, "alert_kind must be 'interval' or 'hot'"),
        ({"alert_kind": "hot", "interval_type": "5Min"}, "interval_type cannot be combined with alert_kind='hot'"),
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


@pytest.mark.parametrize(
    ("raw_interval", "expected_interval_type"),
    [
        ("5min", "5Min"),
        ("5Min", "5Min"),
        ("10Min", "10Min"),
        ("15min", "15Min"),
        ("30Min", "30Min"),
        (" 5min ", "5Min"),
    ],
)
def test_query_normalizes_interval_type_granularity(raw_interval: str, expected_interval_type: str) -> None:
    q = OptionsflowUnusualQueryParams(interval_type=raw_interval)
    assert q.interval_type == expected_interval_type


@pytest.mark.parametrize("raw_kind", ["interval", "INTERVAL", " Interval ", "hot", "HOT", "Hot"])
def test_query_normalizes_alert_kind_case_insensitively(raw_kind: str) -> None:
    q = OptionsflowUnusualQueryParams(alert_kind=raw_kind)
    assert q.alert_kind == raw_kind.strip().lower()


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
    assert row.alert_kind == "interval"
    assert row.interval_type == "5Min"
    assert row.source == "optionsflow"
    assert annotated.metadata["returned"] == 1
    assert annotated.metadata["alert_kind"] == "interval"
    assert "interval_type" not in annotated.metadata
    assert len(pg_wire.calls) == 1
    assert pg_wire.calls[0].closed is True
    # interval rows push down the twin-dedup default predicate
    assert "LOWER(interval_type) <> 'hot'" in pg_wire.calls[0].sql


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
        "alert_kind": "interval",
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


# --------------------------------------------------------------------------- #
# alert_kind contract: serialization, metadata and upstream row-kind guard
# --------------------------------------------------------------------------- #


def test_hot_row_serialization_omits_interval_type_everywhere() -> None:
    """Hot rows must not carry interval_type in model_dump/model_dump_json/dict rounds."""
    hot = OptionsflowUnusualData.model_validate(normalize_flow_row(sample_db_row(interval_type="Hot")))
    assert hot.alert_kind == "hot"
    assert hot.interval_type is None
    dumped = hot.model_dump()
    assert "interval_type" not in dumped
    assert "intervalType" not in dumped
    assert "interval_type" not in json.loads(hot.model_dump_json())
    assert json.loads(hot.model_dump_json())["alert_kind"] == "hot"
    assert "interval_type" not in hot.model_dump(by_alias=True)
    # round-trip validation of a hot dict keeps the field absent
    assert "interval_type" not in OptionsflowUnusualData.model_validate(dumped).model_dump()


def test_interval_row_serialization_keeps_interval_type() -> None:
    row = OptionsflowUnusualData.model_validate(normalize_flow_row(sample_db_row(interval_type="5Min")))
    assert row.alert_kind == "interval"
    assert row.interval_type == "5Min"
    dumped = row.model_dump()
    assert dumped["interval_type"] == "5Min"
    assert json.loads(row.model_dump_json())["interval_type"] == "5Min"


def test_hot_row_interval_type_forced_none_on_validation() -> None:
    """A hot record carrying a stale DB interval_type value normalizes to None + no key."""
    hot = OptionsflowUnusualData.model_validate(
        normalize_flow_row(sample_db_row(interval_type="Hot")) | {"interval_type": "Hot"}
    )
    assert hot.interval_type is None
    assert "interval_type" not in hot.model_dump()


def test_interval_row_requires_non_hot_interval_type() -> None:
    base = normalize_flow_row(sample_db_row(interval_type="5Min"))
    for bad in (None, "", "  ", "Hot", "hot"):
        with pytest.raises(ValueError, match="requires a non-empty minute-window interval_type"):
            OptionsflowUnusualData.model_validate(base | {"interval_type": bad})


@pytest.mark.asyncio
async def test_hot_alert_kind_end_to_end(pg_wire: FakePgWire) -> None:
    pg_wire.rows = [sample_db_row(interval_type="Hot")]
    annotated = await OptionsflowUnusualFetcher.fetch_data({"alert_kind": "hot"}, credentials={})
    assert "LOWER(interval_type) = 'hot'" in pg_wire.calls[0].sql
    row = annotated.result[0]
    assert row.alert_kind == "hot"
    assert row.interval_type is None
    dumped = row.model_dump()
    assert "interval_type" not in dumped
    assert annotated.metadata["alert_kind"] == "hot"
    assert "interval_type" not in annotated.metadata
    # the hot predicate is a SQL literal, never a bind parameter
    assert "'hot'" in pg_wire.calls[0].sql
    assert "hot" not in [str(arg) for arg in pg_wire.calls[0].args]


@pytest.mark.asyncio
async def test_hot_rows_via_obbject_to_df_and_to_dict_have_no_interval_type(pg_wire: FakePgWire) -> None:
    from openbb_core.app.model.obbject import OBBject

    pg_wire.rows = [sample_db_row(interval_type="Hot")]
    annotated = await OptionsflowUnusualFetcher.fetch_data({"alert_kind": "hot"}, credentials={})
    obbject = OBBject(results=annotated.result, extra={"results_metadata": annotated.metadata})
    df = obbject.to_df()
    assert "interval_type" not in df.columns
    assert "interval_type" not in df.index.names
    records_dict = obbject.to_dict(orient="records")
    assert records_dict and all("interval_type" not in record for record in records_dict)
    # the nested results model dump used by the CLI/JSON pipeline is clean too
    assert all("interval_type" not in item for item in [r.model_dump() for r in obbject.results])


@pytest.mark.asyncio
async def test_interval_rows_via_obbject_to_df_keep_interval_type(pg_wire: FakePgWire) -> None:
    from openbb_core.app.model.obbject import OBBject

    pg_wire.rows = [sample_db_row(interval_type="5Min")]
    annotated = await OptionsflowUnusualFetcher.fetch_data({"interval_type": "5Min"}, credentials={})
    obbject = OBBject(results=annotated.result, extra={"results_metadata": annotated.metadata})
    df = obbject.to_df()
    assert "interval_type" in df.columns
    assert df["interval_type"].iloc[0] == "5Min"
    assert annotated.metadata["interval_type"] == "5Min"


@pytest.mark.asyncio
async def test_mismatched_db_alert_kind_raises_upstream_guard(pg_wire: FakePgWire) -> None:
    """A DB row whose alert_kind disagrees with the query must fail closed."""
    pg_wire.rows = [sample_db_row(interval_type="Hot")]
    with pytest.raises(OptionsflowUpstreamError, match="alert_kind='hot' rows for an alert_kind='interval' query"):
        await OptionsflowUnusualFetcher.fetch_data({}, credentials={})
    assert pg_wire.calls[0].closed is True

    pg_wire.calls.clear()
    pg_wire.rows = [sample_db_row(interval_type="5Min")]
    with pytest.raises(OptionsflowUpstreamError, match="alert_kind='interval' rows for an alert_kind='hot' query"):
        await OptionsflowUnusualFetcher.fetch_data({"alert_kind": "hot"}, credentials={})
    assert pg_wire.calls[0].closed is True


@pytest.mark.asyncio
async def test_hot_case_insensitive_db_values_match_guard(pg_wire: FakePgWire) -> None:
    pg_wire.rows = [sample_db_row(interval_type="HOT")]
    annotated = await OptionsflowUnusualFetcher.fetch_data({"alert_kind": "hot"}, credentials={})
    assert annotated.result[0].alert_kind == "hot"
    assert "interval_type" not in annotated.result[0].model_dump()
