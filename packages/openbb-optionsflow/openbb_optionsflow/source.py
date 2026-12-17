"""PostgreSQL ``options_flow`` read-only adapter for ``openbb_optionsflow``."""

from __future__ import annotations

import contextlib
import math
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

import asyncpg

from .config import DATABASE_URL_ENV, optionsflow_settings
from .errors import OptionsflowConfigError, OptionsflowUpstreamError
from .redact import normalize_database_url, register_dsn_secrets

_ET = ZoneInfo("America/New_York")

CONNECT_TIMEOUT = 15.0
COMMAND_TIMEOUT = 30.0

_SORT_COLUMNS: dict[str, str] = {
    "timestamp": "timestamp",
    "premium": "premium",
    "vol_oi": "vol_oi",
}
_SORT_DIRS: dict[str, str] = {
    "asc": "ASC",
    "desc": "DESC",
}

#: Mutually exclusive alert categories multiplexed onto the DB ``interval_type``
#: column: minute-window aggregation alerts (``'5Min'`` ...) vs Hot Contract alerts
#: (``interval_type = 'Hot'``). There is intentionally no ``'all'`` mode: querying
#: both at once would double-count the same trade posted as twin alerts.
_ALERT_KINDS: frozenset[str] = frozenset({"interval", "hot"})

_SELECT_COLUMNS = (
    "id, symbol, expiry, option_type, strike, timestamp, side, "
    "avg_fill, premium, dte, interval_volume, open_interest, vol_oi, "
    "otm_percent, bid_percent, ask_percent, multileg_percent, interval_type"
)


def market_today_et(now: datetime | None = None) -> date:
    """Current US equity/options market calendar date in ``America/New_York``."""
    current = now or datetime.now(_ET)
    if current.tzinfo is None:
        current = current.replace(tzinfo=_ET)
    return current.astimezone(_ET).date()


def et_day_utc_bounds(start_date: date, end_date: date) -> tuple[datetime, datetime]:
    """Closed ``[00:00:00 ET, 23:59:59.999999 ET]`` window converted to UTC."""
    start_dt = datetime.combine(start_date, time.min, tzinfo=_ET).astimezone(timezone.utc)
    end_dt = datetime.combine(end_date, time.max, tzinfo=_ET).astimezone(timezone.utc)
    return start_dt, end_dt


@dataclass(frozen=True)
class UnusualFlowQuery:
    """Normalized query specification pushed down to PostgreSQL."""

    start_date: date
    end_date: date
    symbol: str | None = None
    option_type: Literal["call", "put"] | None = None
    side: Literal["Bid", "Ask"] | None = None
    sentiment: Literal["bullish", "bearish"] | None = None
    expiration: date | None = None
    min_premium: float | None = None
    min_vol_oi: float | None = None
    dte_min: int | None = None
    dte_max: int | None = None
    max_multileg_percent: float | None = None
    alert_kind: Literal["interval", "hot"] = "interval"
    interval_type: str | None = None
    sort_by: Literal["timestamp", "premium", "vol_oi"] = "timestamp"
    sort_dir: Literal["desc", "asc"] = "desc"
    limit: int = 50


def build_unusual_sql(req: UnusualFlowQuery) -> tuple[str, list[Any]]:
    """Build parameterized ``SELECT ... FROM options_flow`` SQL and positional bind values."""
    if req.sort_by not in _SORT_COLUMNS:
        raise ValueError(f"Unsupported sort_by: {req.sort_by!r}")
    if req.sort_dir not in _SORT_DIRS:
        raise ValueError(f"Unsupported sort_dir: {req.sort_dir!r}")
    if req.alert_kind not in _ALERT_KINDS:
        raise ValueError(f"alert_kind must be 'interval' or 'hot', got {req.alert_kind!r}")
    if req.alert_kind == "hot" and req.interval_type is not None:
        raise ValueError(
            "interval_type cannot be combined with alert_kind='hot'; "
            "use alert_kind='interval' to filter by minute-window granularity"
        )

    start_dt, end_dt = et_day_utc_bounds(req.start_date, req.end_date)
    clauses: list[str] = ["timestamp >= $1", "timestamp <= $2"]
    args: list[Any] = [start_dt, end_dt]

    def add_param(value: Any) -> str:
        args.append(value)
        return f"${len(args)}"

    if req.symbol:
        clauses.append(f"symbol = {add_param(req.symbol)}")
    if req.option_type:
        db_opt = "C" if req.option_type == "call" else "P"
        clauses.append(f"option_type = {add_param(db_opt)}")
    if req.side:
        clauses.append(f"side = {add_param(req.side)}")
    if req.sentiment == "bullish":
        clauses.append("((option_type = 'C' AND side = 'Ask') OR (option_type = 'P' AND side = 'Bid'))")
    elif req.sentiment == "bearish":
        clauses.append("((option_type = 'C' AND side = 'Bid') OR (option_type = 'P' AND side = 'Ask'))")
    if req.expiration is not None:
        clauses.append(f"expiry = {add_param(req.expiration)}")
    if req.min_premium is not None:
        clauses.append(f"premium >= {add_param(req.min_premium)}")
    if req.min_vol_oi is not None:
        clauses.append(f"vol_oi >= {add_param(req.min_vol_oi)}")
    if req.dte_min is not None:
        clauses.append(f"dte >= {add_param(req.dte_min)}")
    if req.dte_max is not None:
        clauses.append(f"dte <= {add_param(req.dte_max)}")
    if req.max_multileg_percent is not None:
        clauses.append(f"multileg_percent <= {add_param(req.max_multileg_percent)}")
    if req.alert_kind == "hot":
        # Hot Contract alerts carry the 'Hot' sentinel in interval_type.
        clauses.append("LOWER(interval_type) = 'hot'")
    elif req.interval_type is not None:
        # Interval mode narrowed to one minute-window granularity (e.g. '5Min').
        clauses.append(f"LOWER(interval_type) = {add_param(req.interval_type.lower())}")
    else:
        # Default interval mode excludes Hot Contract rows: the same large trade
        # is usually posted as both a '5Min' Interval alert and a 'Hot Contract'
        # alert within seconds, and keeping both would double-count the trade
        # and mix 5-minute window volume with cumulative daily volume.
        clauses.append("LOWER(interval_type) <> 'hot'")

    col_sql = _SORT_COLUMNS[req.sort_by]
    dir_sql = _SORT_DIRS[req.sort_dir]
    if req.sort_by == "timestamp":
        order_sql = f"timestamp {dir_sql}, id {dir_sql}"
    else:
        order_sql = f"{col_sql} {dir_sql}, timestamp DESC, id DESC"

    limit_placeholder = add_param(int(req.limit))
    where_sql = " AND ".join(clauses)
    sql = f"SELECT {_SELECT_COLUMNS} FROM options_flow WHERE {where_sql} ORDER BY {order_sql} LIMIT {limit_placeholder}"
    return sql, args


def infer_sentiment(
    side: Literal["Bid", "Ask"] | str,
    option_type: Literal["call", "put"] | str | None,
) -> Literal["bullish", "bearish", "neutral"]:
    """Unusual Whales aggressor x contract-direction sentiment convention.

    - Call @ Ask -> buyer aggressor -> bullish
    - Call @ Bid -> seller aggressor -> bearish
    - Put  @ Ask -> buyer aggressor -> bearish
    - Put  @ Bid -> seller aggressor -> bullish
    """
    opt = (option_type or "").strip().lower()
    is_call = opt in ("call", "c")
    is_put = opt in ("put", "p")
    side_norm = side.strip().capitalize() if isinstance(side, str) else ""
    if side_norm == "Ask":
        return "bullish" if is_call else "bearish" if is_put else "neutral"
    if side_norm == "Bid":
        return "bearish" if is_call else "bullish" if is_put else "neutral"
    return "neutral"


def build_contract_symbol(
    symbol: str,
    expiry: date,
    option_type: Literal["call", "put"] | str,
    strike: float,
) -> str:
    """Build compact OCC option contract symbol (e.g. ``TSLA260516C00300000``)."""
    root = re.sub(r"\s+", "", symbol.strip().upper())
    opt_char = "C" if option_type.strip().lower() in ("call", "c") else "P"
    strike_part = int(round(strike * 1000))
    return f"{root}{expiry.strftime('%y%m%d')}{opt_char}{strike_part:08d}"


def normalize_flow_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and map one ``options_flow`` row to the standard output dictionary."""
    raw_symbol = row.get("symbol")
    if not isinstance(raw_symbol, str) or not raw_symbol.strip():
        raise OptionsflowUpstreamError("options_flow returned an empty symbol")
    underlying_symbol = raw_symbol.strip().upper()

    expiry = _require_date(row.get("expiry"), "expiry")
    option_type = _normalize_db_option_type(row.get("option_type"))
    side = _normalize_db_side(row.get("side"))
    strike = _finite_float(row.get("strike"), "strike")
    if strike < 0:
        raise OptionsflowUpstreamError("options_flow returned a negative strike")

    trade_timestamp = _require_utc_datetime(row.get("timestamp"), "timestamp")
    average_price = _finite_float(row.get("avg_fill"), "avg_fill")
    total_value = _finite_float(row.get("premium"), "premium")
    dte = _strict_int(row.get("dte"), "dte")
    interval_volume = _strict_int(row.get("interval_volume"), "interval_volume")
    open_interest = _strict_int(row.get("open_interest"), "open_interest")
    vol_oi = _finite_float(row.get("vol_oi"), "vol_oi")
    otm_percent = _finite_float(row.get("otm_percent"), "otm_percent")
    bid_percent = _strict_int(row.get("bid_percent"), "bid_percent")
    ask_percent = _strict_int(row.get("ask_percent"), "ask_percent")
    multileg_percent = _finite_float(row.get("multileg_percent"), "multileg_percent")

    raw_interval = row.get("interval_type")
    if not isinstance(raw_interval, str) or not raw_interval.strip():
        raise OptionsflowUpstreamError("options_flow returned an empty interval_type")
    interval_kind = raw_interval.strip()

    record: dict[str, Any] = {
        "underlying_symbol": underlying_symbol,
        "contract_symbol": build_contract_symbol(underlying_symbol, expiry, option_type, strike),
        "trade_timestamp": trade_timestamp,
        "expiration": expiry,
        "strike": strike,
        "option_type": option_type,
        "side": side,
        "sentiment": infer_sentiment(side, option_type),
        "average_price": average_price,
        "total_value": total_value,
        "dte": dte,
        "interval_volume": interval_volume,
        "open_interest": open_interest,
        "vol_oi": vol_oi,
        "otm_percent": otm_percent,
        "bid_percent": bid_percent,
        "ask_percent": ask_percent,
        "multileg_percent": multileg_percent,
        "source": "optionsflow",
    }
    if interval_kind.lower() == "hot":
        # Hot Contract rows: the alert kind replaces the multiplexed column and
        # interval_type is dropped entirely from the output row.
        record["alert_kind"] = "hot"
    else:
        record["alert_kind"] = "interval"
        record["interval_type"] = interval_kind
    return record


class OptionsflowSource:
    """Short-lived asyncpg client reading ``options_flow`` without cross-loop global pools."""

    name = "optionsflow"

    def __init__(
        self,
        *,
        database_url: str | None = None,
        connect_fn: Callable[..., Awaitable[Any]] | None = None,
    ) -> None:
        resolved = optionsflow_settings().database_url if database_url is None else database_url
        register_dsn_secrets(resolved)
        self.dsn, self._config_error = _validated_dsn(resolved)
        register_dsn_secrets(self.dsn)
        self._connect_fn = connect_fn

    @property
    def enabled(self) -> bool:
        return bool(self.dsn)

    async def fetch_unusual(self, req: UnusualFlowQuery) -> list[dict[str, Any]]:
        """Execute a single parameterized ``SELECT`` against ``options_flow``."""
        if self._config_error:
            raise OptionsflowConfigError(self._config_error) from None
        if not self.dsn:
            raise OptionsflowConfigError(f"OptionsFlow database URL is not configured (set {DATABASE_URL_ENV})")

        sql, args = build_unusual_sql(req)
        connect = self._connect_fn or asyncpg.connect
        try:
            conn = await connect(
                dsn=self.dsn,
                timeout=CONNECT_TIMEOUT,
                command_timeout=COMMAND_TIMEOUT,
                statement_cache_size=0,
            )
        except OptionsflowConfigError:
            raise
        except Exception as exc:
            raise OptionsflowUpstreamError(f"optionsflow database connection failed: {type(exc).__name__}") from None

        try:
            rows = await conn.fetch(sql, *args)
        except Exception as exc:
            raise OptionsflowUpstreamError(f"optionsflow database query failed: {type(exc).__name__}") from None
        finally:
            with contextlib.suppress(Exception):
                await conn.close()

        if not isinstance(rows, list):
            raise OptionsflowUpstreamError("optionsflow database returned a non-list row set")
        normalized: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, Mapping):
                try:
                    mapped = dict(row)
                except Exception:
                    raise OptionsflowUpstreamError("optionsflow database returned a non-mapping row") from None
            else:
                mapped = row
            normalized.append(normalize_flow_row(mapped))
        for record in normalized:
            if record["alert_kind"] != req.alert_kind:
                raise OptionsflowUpstreamError(
                    f"options_flow returned alert_kind={record['alert_kind']!r} rows "
                    f"for an alert_kind={req.alert_kind!r} query"
                )
        return normalized


def get_source(credentials: Mapping[str, str] | None = None) -> OptionsflowSource:
    """Construct an :class:`OptionsflowSource` from OpenBB credentials or environment variables."""
    settings = optionsflow_settings(credentials)
    return OptionsflowSource(database_url=settings.database_url)


def _validated_dsn(raw: str | None) -> tuple[str, str | None]:
    if raw is None:
        return "", None
    try:
        normalized = normalize_database_url(raw)
    except ValueError:
        return "", (
            f"{DATABASE_URL_ENV} is not a valid PostgreSQL DSN "
            "(expected postgresql://, postgres://, or postgresql+asyncpg:// with a valid host and port)"
        )
    return normalized, None


def _normalize_db_option_type(value: Any) -> Literal["call", "put"]:
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ("c", "call"):
            return "call"
        if norm in ("p", "put"):
            return "put"
    raise OptionsflowUpstreamError("options_flow returned an invalid option_type")


def _normalize_db_side(value: Any) -> Literal["Bid", "Ask"]:
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm == "bid":
            return "Bid"
        if norm == "ask":
            return "Ask"
    raise OptionsflowUpstreamError("options_flow returned an invalid side")


def _require_date(value: Any, field: str) -> date:
    if isinstance(value, datetime) or isinstance(value, bool):
        raise OptionsflowUpstreamError(f"options_flow returned an invalid {field} date")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            try:
                return date.fromisoformat(text)
            except ValueError:
                pass
    raise OptionsflowUpstreamError(f"options_flow returned an invalid {field} date")


def _require_utc_datetime(value: Any, field: str) -> datetime:
    if isinstance(value, bool):
        raise OptionsflowUpstreamError(f"options_flow returned an invalid {field} timestamp")
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, str):
        text = value.strip()
        if text:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
                return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
            except ValueError:
                pass
    raise OptionsflowUpstreamError(f"options_flow returned an invalid {field} timestamp")


def _finite_float(value: Any, field: str) -> float:
    if value is None or isinstance(value, bool):
        raise OptionsflowUpstreamError(f"options_flow returned a non-numeric {field} value")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise OptionsflowUpstreamError(f"options_flow returned a non-numeric {field} value") from None
    if not math.isfinite(number):
        raise OptionsflowUpstreamError(f"options_flow returned a non-numeric {field} value")
    return number


def _strict_int(value: Any, field: str) -> int:
    if value is None or isinstance(value, bool):
        raise OptionsflowUpstreamError(f"options_flow returned a non-integer {field} value")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        raise OptionsflowUpstreamError(f"options_flow returned a non-integer {field} value")
    if isinstance(value, str):
        text = value.strip()
        if text and (text.isdigit() or (text[0] in "+-" and text[1:].isdigit())):
            return int(text)
    raise OptionsflowUpstreamError(f"options_flow returned a non-integer {field} value")
