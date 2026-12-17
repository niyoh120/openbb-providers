"""Acceptance-run asyncpg connection stub for ``openbb-optionsflow`` (zero network, deterministic rows).

When ``FA_PROBE_FIXTURE=1`` and ``asyncpg`` is installed in the target venv,
``asyncpg.connect`` is replaced with an in-memory stub that appends a
``{"host": "optionsflow-db", "method": "SQL", "path": "options_flow", ...}``
entry to ``wire.ndjson`` for every executed query and returns deterministic
``options_flow`` rows.
"""

from __future__ import annotations

import importlib.util
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


def _wire_path() -> Path:
    return Path(os.environ["FA_PROBE_HOME"]) / "wire.ndjson"


def _record(entry: dict[str, Any]) -> None:
    with _wire_path().open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry) + "\n")


def _sample_rows() -> list[dict[str, Any]]:
    # Twin alert pair: the same large TSLA trade posted as an Interval (5 Min)
    # alert and a Hot Contract alert seconds apart, plus an MSTR interval row.
    return [
        {
            "id": 101,
            "symbol": "TSLA",
            "expiry": date(2026, 5, 16),
            "option_type": "C",
            "strike": 300.0,
            "timestamp": datetime(2026, 2, 10, 15, 30, tzinfo=timezone.utc),
            "side": "Ask",
            "avg_fill": 12.34,
            "premium": 980000.0,
            "dte": 20,
            "interval_volume": 5678,
            "open_interest": 120,
            "vol_oi": 47.3,
            "otm_percent": 0.035,
            "bid_percent": 25,
            "ask_percent": 75,
            "multileg_percent": 0.0,
            "interval_type": "5Min",
        },
        {
            # twin of id=101: same trade, Hot Contract alert (cumulative daily volume)
            "id": 103,
            "symbol": "TSLA",
            "expiry": date(2026, 5, 16),
            "option_type": "C",
            "strike": 300.0,
            "timestamp": datetime(2026, 2, 10, 15, 30, 12, tzinfo=timezone.utc),
            "side": "Ask",
            "avg_fill": 12.34,
            "premium": 980000.0,
            "dte": 20,
            "interval_volume": 18240,
            "open_interest": 120,
            "vol_oi": 47.3,
            "otm_percent": 0.035,
            "bid_percent": 25,
            "ask_percent": 75,
            "multileg_percent": 0.0,
            "interval_type": "Hot",
        },
        {
            "id": 102,
            "symbol": "MSTR",
            "expiry": date(2026, 4, 17),
            "option_type": "P",
            "strike": 145.0,
            "timestamp": datetime(2026, 2, 10, 14, 45, tzinfo=timezone.utc),
            "side": "Bid",
            "avg_fill": 4.56,
            "premium": 123000.0,
            "dte": 66,
            "interval_volume": 1234,
            "open_interest": 432,
            "vol_oi": 2.86,
            "otm_percent": 0.10,
            "bid_percent": 70,
            "ask_percent": 30,
            "multileg_percent": 0.125,
            "interval_type": "5Min",
        },
    ]


def _row_interval_type(row: dict[str, Any]) -> str:
    value = row.get("interval_type")
    return value.strip().lower() if isinstance(value, str) else ""


def _matches_alert_kind_predicate(sql: str, args: tuple[Any, ...], row: dict[str, Any]) -> bool:
    """Mirror the pushed-down ``LOWER(interval_type)`` predicate (hot / <> hot / = $k)."""
    interval_kind = _row_interval_type(row)
    if "LOWER(interval_type) = 'hot'" in sql:
        return interval_kind == "hot"
    if "LOWER(interval_type) <> 'hot'" in sql:
        return interval_kind != "hot"
    for arg in args:
        if isinstance(arg, str) and arg.endswith("min") and "LOWER(interval_type) =" in sql:
            return interval_kind == arg
    return True


class _StubConnection:
    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        _record(
            {
                "host": "optionsflow-db",
                "method": "SQL",
                "path": "options_flow",
                "query": {"sql": sql, "args": [str(arg) for arg in args]},
                "body": {},
            }
        )
        str_args = {arg for arg in args if isinstance(arg, str)}
        if "EMPTY" in str_args:
            return []
        if "NONFINITE" in str_args:
            bad = _sample_rows()[0].copy()
            bad["symbol"] = "NONFINITE"
            bad["premium"] = float("nan")
            return [bad]
        rows = _sample_rows()
        known_symbols = {row["symbol"] for row in rows}
        requested_symbols = str_args & known_symbols
        if requested_symbols:
            rows = [row for row in rows if row["symbol"] in requested_symbols]
        return [row for row in rows if _matches_alert_kind_predicate(sql, args, row)]

    async def close(self) -> None:
        return None


async def _stub_connect(dsn: str | None = None, **kwargs: Any) -> _StubConnection:
    del dsn, kwargs
    return _StubConnection()


def install_optionsflow_stub() -> None:
    """Patch ``asyncpg.connect`` when ``asyncpg`` is installed in the probe venv."""
    if importlib.util.find_spec("asyncpg") is None:
        return
    import asyncpg

    asyncpg.connect = _stub_connect
