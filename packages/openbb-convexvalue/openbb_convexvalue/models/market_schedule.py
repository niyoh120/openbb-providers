"""Global exchange market hours and holiday calendars (FMP stable through CV).

Two CV-only fetchers over the ``fmp/stable`` proxy, mounted on the
``convexvalue.market`` router:

| fetcher | command | FMP stable endpoint(s) |
|---|---|---|
| ``...MarketHoursFetcher`` | ``convexvalue.market.hours`` | ``exchange-market-hours`` / ``all-exchange-market-hours`` |
| ``...MarketHolidaysFetcher`` | ``convexvalue.market.holidays`` | ``holidays-by-exchange`` |

(the ``...`` prefix of the fetcher stands for ``Convexvalue``; the hours
command reads the single-exchange endpoint with ``exchange`` and the
all-exchanges endpoint without.)

Shared boundaries (the package-wide contract): FMP answering an empty list
is a legitimate empty success (``result=[]``); an error payload or a
malformed (non-list) body raises :class:`ConvexValueError`; rows that
arrive but none of which survives normalization is a failed read, never an
empty success. Missing values read as ``None`` while a real ``0`` /
``False`` survives.
"""

from __future__ import annotations

from datetime import date as dateType
from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field, field_validator, model_validator

from ..errors import ConvexValueError
from ..fmp import SOURCE_NAME, as_date, clean_text, fetch_fmp_rows, finalize_rows
from ..transport import command_scope
from .strict_text import reject_message

#: FMP missing-value prints (package rule: blank and placeholder text read as null).
_MISSING_MARKERS = frozenset({"", "NA", "N/A"})


def _is_missing(value: Any) -> bool:
    """True when a raw upstream value is an absence (``None`` or a blank /
    placeholder text). A real ``0`` / ``False`` is a value."""
    if value is None:
        return True
    return isinstance(value, str) and value.strip().upper() in _MISSING_MARKERS


def _text(value: Any) -> str | None:
    """Stripped text; FMP's missing prints (``""`` / ``"NA"`` / ``"N/A"``) read as ``None``."""
    if _is_missing(value):
        return None
    return clean_text(value)


def _normalize_rows(
    endpoint: str,
    rows: list[dict[str, Any]],
    transform: Any,
) -> list[dict[str, Any]]:
    """Normalize every row of a page through *transform*; a row whose values
    will not normalize (a container under a text key) is malformed and is
    dropped — while rows that arrived but none of which survived is a failed
    read, never an empty success."""
    kept: list[dict[str, Any]] = []
    for row in rows:
        try:
            kept.append(transform(row))
        except (ValueError, TypeError):
            continue
    if rows and not kept:
        raise ConvexValueError(f"FMP endpoint {endpoint} returned no usable row")
    return kept


# --------------------------------------------------------------------------- #
# 1. market hours (FMP exchange-market-hours | all-exchange-market-hours)
# --------------------------------------------------------------------------- #


class ConvexvalueMarketHoursQueryParams(QueryParams):
    """Exchange market-hours query: with ``exchange`` the one exchange's
    schedule, without it every exchange's schedule."""

    exchange: str | None = Field(
        default=None, description="Exchange short name (e.g. NASDAQ). Omitted reads every exchange."
    )
    timestamp: int | str | None = Field(
        default=None, description="Unix epoch (seconds) the schedule is answered for; passed through upstream."
    )

    @field_validator("exchange", mode="before", check_fields=False)
    @classmethod
    def _clean_exchange(cls, value: Any) -> Any:
        """``None`` reads every exchange; a strict str-only check rejects the
        CLI's typed bare token with the pure-digit quoting hint, a blank
        string is absent and a short name upper-cases."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(reject_message("exchange", value))
        text = value.strip().upper()
        return text or None

    @field_validator("timestamp", mode="before", check_fields=False)
    @classmethod
    def _clean_timestamp(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("timestamp must be an int or a string, not a bool")
        if isinstance(value, str):
            text = value.strip()
            return text or None
        return value

    @model_validator(mode="after")
    def _typed_timestamp(self) -> ConvexvalueMarketHoursQueryParams:
        """Keep the wire spelling: an epoch must travel as an int, an
        exchange-specific code as the given text."""
        if isinstance(self.timestamp, str):
            digits = self.timestamp[1:] if self.timestamp.startswith("-") else self.timestamp
            if digits.isdigit():
                self.timestamp = int(self.timestamp)
            return self
        if self.timestamp is not None:
            if isinstance(self.timestamp, int) or (isinstance(self.timestamp, float) and self.timestamp.is_integer()):
                self.timestamp = int(self.timestamp)
                return self
            raise ValueError("timestamp must be an int or a string, not a float")
        return self


class ConvexvalueMarketHoursData(Data):
    """One exchange's market-hours snapshot."""

    __alias_dict__ = {
        "opening_hour": "openingHour",
        "closing_hour": "closingHour",
        "is_market_open": "isMarketOpen",
    }

    exchange: str | None = Field(default=None, description="Exchange short name (e.g. NASDAQ).")
    name: str | None = Field(default=None, description="Exchange full name.")
    opening_hour: str | None = Field(default=None, description="Regular-session open (exchange-local).")
    closing_hour: str | None = Field(default=None, description="Regular-session close (exchange-local).")
    timezone: str | None = Field(default=None, description="IANA time zone of the exchange.")
    is_market_open: bool | None = Field(default=None, description="True when the market is open at the asked moment.")
    source: str = Field(default="convexvalue", description="Data source.")


def _flag(value: Any) -> bool | None:
    """A boolean flag cell: a real ``False`` survives, an absence (``None`` /
    blank / ``"NA"``) reads ``None`` and a container is a malformed row."""
    if _is_missing(value):
        return None
    if not isinstance(value, bool):
        raise ValueError(f"flag is not a bool: {value!r}")
    return value


def _market_hours_row(row: dict[str, Any]) -> dict[str, Any]:
    """One market-hours row: the schedule fields are textual and the open
    flag is a bool. A container under any key is a malformed row."""
    out = {**row}
    for key in ("exchange", "name", "openingHour", "closingHour", "timezone"):
        out[key] = _text(out.get(key))
    out["isMarketOpen"] = _flag(out.get("isMarketOpen"))
    return out


class ConvexvalueMarketHoursFetcher(Fetcher[ConvexvalueMarketHoursQueryParams, list[ConvexvalueMarketHoursData]]):
    """Fetch exchange market hours through ConvexValue (one exchange, or all)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueMarketHoursQueryParams:
        return ConvexvalueMarketHoursQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueMarketHoursQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        endpoint = "exchange-market-hours" if query.exchange else "all-exchange-market-hours"
        with command_scope(credentials):
            rows = await fetch_fmp_rows(endpoint, exchange=query.exchange, timestamp=query.timestamp)
        return _normalize_rows(endpoint, rows, _market_hours_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueMarketHoursQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueMarketHoursData]]:
        del kwargs
        records = [ConvexvalueMarketHoursData.model_validate(row) for row in data]
        # With a single exchange asked the answer is that one exchange; the
        # ascending sort only orders the all-exchanges snapshot.
        endpoint = "exchange-market-hours" if query.exchange else "all-exchange-market-hours"
        return finalize_rows(
            records,
            sort_key=lambda record: record.exchange,
            reverse=False,
            source=SOURCE_NAME,
            endpoint=endpoint,
        )


# --------------------------------------------------------------------------- #
# 2. market holidays (FMP holidays-by-exchange)
# --------------------------------------------------------------------------- #


class ConvexvalueMarketHolidaysQueryParams(QueryParams):
    """One exchange's holiday calendar (FMP ``holidays-by-exchange``)."""

    exchange: str = Field(description="Exchange short name (e.g. NASDAQ).")
    start_date: dateType | None = Field(
        default=None, description="Calendar start (YYYY-MM-DD, sent upstream as ``from``)."
    )
    end_date: dateType | None = Field(default=None, description="Calendar end (YYYY-MM-DD, sent upstream as ``to``).")
    limit: int | None = Field(default=None, ge=1, description="Max holidays to return after the date sort.")

    @field_validator("exchange", mode="before", check_fields=False)
    @classmethod
    def _require_exchange(cls, value: Any) -> Any:
        """The holidays read is exchange-keyed: a strict str-only check
        rejects the CLI's typed bare token with the pure-digit quoting hint
        and a blank string is a parameter error."""
        if value is None:
            raise ValueError("exchange is required (an exchange short name)")
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(reject_message("exchange", value))
        text = value.strip().upper()
        if not text:
            raise ValueError("exchange must contain an exchange short name")
        return text

    @model_validator(mode="after")
    def _ordered_window(self) -> ConvexvalueMarketHolidaysQueryParams:
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            raise ValueError(f"start_date {self.start_date.isoformat()} is after end_date {self.end_date.isoformat()}")
        return self


class ConvexvalueMarketHolidaysData(Data):
    """One holiday (or adjusted session) of one exchange."""

    __alias_dict__ = {
        "is_closed": "isClosed",
        "adj_open_time": "adjOpenTime",
        "adj_close_time": "adjCloseTime",
    }

    exchange: str | None = Field(default=None, description="Exchange short name.")
    date: dateType | None = Field(default=None, description="The holiday day (or adjusted session day).")
    name: str | None = Field(default=None, description="Holiday name.")
    is_closed: bool | None = Field(default=None, description="True when the exchange is closed the whole day.")
    adj_open_time: str | None = Field(default=None, description="Adjusted open on a shortened session.")
    adj_close_time: str | None = Field(default=None, description="Adjusted close on a shortened session.")
    source: str = Field(default="convexvalue", description="Data source.")


def _market_holidays_row(row: dict[str, Any]) -> dict[str, Any]:
    """One holiday row: the day becomes a date, the open/close times are
    textual and the closed flag is a bool."""
    out = {**row}
    out["date"] = as_date(out.get("date"))
    for key in ("exchange", "name", "adjOpenTime", "adjCloseTime"):
        out[key] = _text(out.get(key))
    out["isClosed"] = _flag(out.get("isClosed"))
    return out


class ConvexvalueMarketHolidaysFetcher(
    Fetcher[ConvexvalueMarketHolidaysQueryParams, list[ConvexvalueMarketHolidaysData]]
):
    """Fetch one exchange's holiday calendar through ConvexValue."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueMarketHolidaysQueryParams:
        return ConvexvalueMarketHolidaysQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueMarketHolidaysQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        fixed: dict[str, Any] = {"exchange": query.exchange}
        if query.start_date is not None:
            fixed["from"] = query.start_date.isoformat()
        if query.end_date is not None:
            fixed["to"] = query.end_date.isoformat()
        with command_scope(credentials):
            rows = await fetch_fmp_rows("holidays-by-exchange", **fixed)
        return _normalize_rows("holidays-by-exchange", rows, _market_holidays_row)

    @staticmethod
    def transform_data(
        query: ConvexvalueMarketHolidaysQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueMarketHolidaysData]]:
        del kwargs
        records = [ConvexvalueMarketHolidaysData.model_validate(row) for row in data]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda record: record.date,
            reverse=False,
            source=SOURCE_NAME,
        )


__all__ = [
    "ConvexvalueMarketHoursData",
    "ConvexvalueMarketHoursFetcher",
    "ConvexvalueMarketHoursQueryParams",
    "ConvexvalueMarketHolidaysData",
    "ConvexvalueMarketHolidaysFetcher",
    "ConvexvalueMarketHolidaysQueryParams",
]
