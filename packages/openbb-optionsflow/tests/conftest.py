"""Offline PostgreSQL connection stub and sample fixtures for ``openbb-optionsflow``."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

import openbb_optionsflow.source as optionsflow_source
import pytest


def sample_db_row(**overrides: Any) -> dict[str, Any]:
    """One valid ``options_flow`` table row matching the production schema."""
    base: dict[str, Any] = {
        "id": 101,
        "symbol": "TSLA",
        "expiry": date(2026, 5, 16),
        "option_type": "C",
        "strike": 300.0,
        "timestamp": datetime(2026, 4, 26, 14, 35, tzinfo=timezone.utc),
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
        "interval_type": "Hot",
    }
    base.update(overrides)
    return base


@dataclass
class FakePgCall:
    dsn: str
    sql: str
    args: tuple[Any, ...]
    closed: bool = False


@dataclass
class FakePgWire:
    """In-memory ``asyncpg.connect`` replacement recording every connection and query."""

    rows: list[Any] = field(default_factory=lambda: [sample_db_row()])
    connect_error: Exception | None = None
    fetch_error: Exception | None = None
    close_error: Exception | None = None
    connect_attempts: int = 0
    calls: list[FakePgCall] = field(default_factory=list)

    async def connect(self, *, dsn: str, **kwargs: Any) -> Any:
        del kwargs
        self.connect_attempts += 1
        if self.connect_error is not None:
            raise self.connect_error

        wire = self
        record = FakePgCall(dsn=dsn, sql="", args=())

        class _FakeConn:
            async def fetch(self, sql: str, *args: Any) -> Any:
                record.sql = sql
                record.args = args
                wire.calls.append(record)
                if wire.fetch_error is not None:
                    raise wire.fetch_error
                return list(wire.rows)

            async def close(self) -> None:
                record.closed = True
                if wire.close_error is not None:
                    raise wire.close_error

        return _FakeConn()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPTIONSFLOW_DATABASE_URL", raising=False)
    monkeypatch.delenv("FA_DATABASE_URL", raising=False)


@pytest.fixture
def pg_wire(monkeypatch: pytest.MonkeyPatch) -> FakePgWire:
    wire = FakePgWire()
    patched = optionsflow_source.OptionsflowSource(
        database_url="postgresql://probe:probe-secret@127.0.0.1:5432/finance",
        connect_fn=wire.connect,
    )
    monkeypatch.setattr(optionsflow_source, "get_source", lambda credentials=None: patched)
    return wire
