"""Calendars, macro indicators, risk premium and Treasury rates (FMP stable through CV).

Six official OpenBB standard models, each read as a single source through the
CV ``fmp/stable`` proxy:

| fetcher | standard model | FMP stable endpoint | read shape |
|---|---|---|---|
| ``ConvexvalueEarningsCalendarFetcher`` | ``CalendarEarnings`` | ``earnings-calendar`` | <=7-day segments, each paged |
| ``ConvexvalueEconomicCalendarFetcher`` | ``EconomicCalendar`` | ``economic-calendar`` | <=7-day segments, each paged |
| ``ConvexvalueRiskPremiumFetcher`` | ``RiskPremium`` | ``market-risk-premium`` | whole snapshot |
| ``ConvexvalueEconomicIndicatorsFetcher`` | ``EconomicIndicators`` | ``economic-indicators`` | <=360-day segments |
| ``ConvexvalueTreasuryRatesFetcher`` | ``TreasuryRates`` | ``treasury-rates`` | <=90-day segments |
| ``ConvexvalueYieldCurveFetcher`` | ``YieldCurve`` | ``treasury-rates`` | one date, backwards in <=30-day segments |

Shared boundaries: an empty upstream list is a legal empty success
(``result=[]``); an FMP error payload or a malformed (non-list) body raises
:class:`ConvexValueError`; rows that arrive but none of which survives
normalization is a failed request, while rows dropped by the caller's own
``symbol`` / ``country`` / ``impact`` filters keep an empty success. Missing
figures read as ``None`` (``""`` / ``"N/A"`` included) and a real ``0`` stays
``0``. Long windows are split with :func:`day_segments`, results are
de-duplicated and sorted ascending, and ``limit`` truncates afterwards.

Units: FMP prints Treasury rates in percent points and the standard model is
documented in fractions (``1% = 0.01``), so every rate is divided by 100 — the
same conversion the official openbb_fmp fetcher applies, and the one the curve
``rate`` carries (4.94% -> 0.0494). Risk-premium figures pass through as
published (percent points), exactly like the official openbb_fmp fetcher.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.calendar_earnings import (
    CalendarEarningsData,
    CalendarEarningsQueryParams,
)
from openbb_core.provider.standard_models.economic_calendar import (
    EconomicCalendarData,
    EconomicCalendarQueryParams,
)
from openbb_core.provider.standard_models.economic_indicators import (
    EconomicIndicatorsData,
    EconomicIndicatorsQueryParams,
)
from openbb_core.provider.standard_models.risk_premium import (
    RiskPremiumData,
    RiskPremiumQueryParams,
)
from openbb_core.provider.standard_models.treasury_rates import (
    TreasuryRatesData,
    TreasuryRatesQueryParams,
)
from openbb_core.provider.standard_models.yield_curve import (
    YieldCurveData,
    YieldCurveQueryParams,
)
from pydantic import Field, model_validator

from ..errors import ConvexValueError
from ..fmp import (
    SOURCE_NAME,
    as_date,
    as_float,
    clean_text,
    day_segments,
    fetch_fmp_rows,
    finalize_rows,
    snake_keys,
    to_fmp_symbol,
)
from ..transport import command_scope
from ..window import utc_today

#: Longest calendar span (days) sent to a paginated FMP calendar endpoint per request.
CALENDAR_SEGMENT_DAYS = 7
#: Page cap of one calendar segment (FMP calendars answer up to a few thousand rows a page).
CALENDAR_MAX_PAGES = 50
#: Longest span (days) asked of ``economic-indicators`` per request; longer windows are split.
INDICATOR_SEGMENT_DAYS = 360
#: Look-back of the indicators series when only ``end_date`` is given.
INDICATOR_LOOKBACK_DAYS = 365
#: Longest span (days) asked of ``treasury-rates`` per request.
TREASURY_SEGMENT_DAYS = 90
#: Default look-back of treasury-rates when no window is given.
TREASURY_LOOKBACK_DAYS = 90
#: Forward window (days) of the earnings calendar when no bounds are given.
EARNINGS_WINDOW_DAYS = 7
#: Backward window (days) of the economic calendar when no bounds are given.
ECONOMIC_WINDOW_DAYS = 7
#: The treasury-rates endpoint truncates a longer window to its newest rows, so the curve's
#: backward search reads one slice of this size at a time.
CURVE_SEGMENT_DAYS = 30
#: Total backward search span of the yield curve for a requested date.
CURVE_LOOKBACK_DAYS = 90

#: FMP missing-value prints (package rule: blank and placeholder text read as null).
_MISSING_TEXT = frozenset({"NA", "N/A"})

#: Country spellings the US-only FMP indicator series accepts.
_US_COUNTRY_NAMES = frozenset({"US", "USA", "UNITED STATES", "UNITED_STATES", "UNITEDSTATES"})

#: FMP treasury-rates wide columns -> the standard model's maturity fields.
_TREASURY_MATURITIES: dict[str, str] = {
    "month1": "month_1",
    "month2": "month_2",
    "month3": "month_3",
    "month6": "month_6",
    "year1": "year_1",
    "year2": "year_2",
    "year3": "year_3",
    "year5": "year_5",
    "year7": "year_7",
    "year10": "year_10",
    "year20": "year_20",
    "year30": "year_30",
}
#: Canonical maturity order of the flattened curve (shortest first).
_MATURITY_ORDER: tuple[str, ...] = tuple(_TREASURY_MATURITIES.values())


# --------------------------------------------------------------------------- #
# shared helpers
# --------------------------------------------------------------------------- #


def _validate_window(start: date | None, end: date | None) -> None:
    """Reject a reversed window before any upstream request (ValueError -> parameter error)."""
    if start is not None and end is not None and start > end:
        raise ValueError(f"start_date {start.isoformat()} is after end_date {end.isoformat()}")


def _fail_if_all_malformed(endpoint: str, raw_count: int, kept: list[Any]) -> None:
    """Rows arrived but none survived normalization: a failed request, never an empty success."""
    if raw_count and not kept:
        raise ConvexValueError(f"FMP endpoint {endpoint} returned no usable row")


def _page_fingerprint(batch: list[dict[str, Any]]) -> str:
    """Ordered content identity of one page: a page that repeats its predecessor ends the chain."""
    return json.dumps(batch, sort_keys=True, default=str)


async def _read_calendar_pages(
    endpoint: str, *, start: date, end: date, country: str | None = None
) -> list[dict[str, Any]]:
    """Every page of one <=7-day segment: ``page=0..`` until an empty page or a repeated page.

    ``earnings-calendar`` paginates and ends with an empty page; ``economic-calendar``
    ignores ``page`` and answers every request with the same rows, so there the repeat
    *is* the end. Either way the rows read so far are kept.
    """
    rows: list[dict[str, Any]] = []
    previous: str | None = None
    for page in range(CALENDAR_MAX_PAGES + 1):
        batch = await fetch_fmp_rows(
            endpoint,
            **{"from": start.isoformat(), "to": end.isoformat(), "page": page, "country": country},
        )
        rows.extend(batch)
        fingerprint = _page_fingerprint(batch)
        if not batch or fingerprint == previous:
            break
        previous = fingerprint
    return rows


def _number_or_text(value: Any) -> float | str | None:
    """A finite number as given (a real ``0`` is data); a non-numeric text passes through; missing -> ``None``."""
    num = as_float(value)
    if num is not None:
        return num
    text = clean_text(value)
    return None if text is not None and text.upper() in _MISSING_TEXT else text


def _percent_fraction(value: Any) -> float | None:
    """A percent-point figure as a fraction (5.0 -> 0.05); missing or garbage -> ``None``."""
    num = as_float(value)
    return None if num is None else num / 100.0


def _positive(value: Any) -> float | None:
    """A finite number greater than zero (the standard field is ``PositiveFloat``); anything else -> ``None``."""
    num = as_float(value)
    return num if num is not None and num > 0 else None


def _non_negative(value: Any) -> float | None:
    """A finite number of at least zero (the standard field is ``NonNegativeFloat``); anything else -> ``None``."""
    num = as_float(value)
    return num if num is not None and num >= 0 else None


# --------------------------------------------------------------------------- #
# calendar_earnings (FMP earnings-calendar)
# --------------------------------------------------------------------------- #


class ConvexvalueEarningsCalendarQueryParams(CalendarEarningsQueryParams):
    """Earnings calendar query: report dates are inclusive; the default resolves to the coming week."""

    symbol: str | None = Field(default=None, description="Keep only this security (class shares as ``BRK.B``).")
    limit: int | None = Field(default=None, ge=1, description="Max records returned. Default: all.")

    @model_validator(mode="after")
    def _validate_query(self) -> ConvexvalueEarningsCalendarQueryParams:
        if self.symbol is not None:
            self.symbol = self.symbol.strip() or None
        _validate_window(self.start_date, self.end_date)
        return self


class ConvexvalueEarningsCalendarData(CalendarEarningsData):
    """One earnings event: the standard fields carry the FMP values, the extras keep the whole row."""

    __alias_dict__ = {
        "report_date": "date",
        "eps_consensus": "epsEstimated",
    }

    eps_actual: float | None = Field(default=None, description="The actual earnings per share reported.")
    eps_estimated: float | None = Field(default=None, description="The consensus EPS estimate before the report.")
    revenue_actual: float | None = Field(default=None, description="The actual reported revenue.")
    revenue_estimated: float | None = Field(default=None, description="The consensus revenue estimate.")
    last_updated: date | None = Field(default=None, description="The date the provider last refreshed the row.")


def _earnings_window(start: date | None, end: date | None) -> tuple[date, date]:
    """Closed report-date window: both bounds -> validated window; a lone end -> that day; a lone
    start -> the 7 days from it (earnings are forward-looking); none -> the 7 days ending today."""
    _validate_window(start, end)
    if start is None and end is None:
        day = utc_today()
        return day, day + timedelta(days=EARNINGS_WINDOW_DAYS - 1)
    if start is None:
        return end, end  # type: ignore[return-value]
    if end is None:
        return start, start + timedelta(days=EARNINGS_WINDOW_DAYS - 1)
    return start, end


def _normalize_earnings_row(row: dict[str, Any]) -> dict[str, Any]:
    """FMP calendar row -> model-ready row: figures cleaned, ``eps_consensus`` mirrors ``eps_estimated``."""
    out = snake_keys(row)
    estimated = as_float(out.get("eps_estimated"))
    out["report_date"] = as_date(out.pop("date", None))
    out["symbol"] = clean_text(out.get("symbol"))
    out["name"] = clean_text(out.get("name"))
    out["eps_actual"] = as_float(out.get("eps_actual"))
    out["eps_estimated"] = estimated
    out["eps_consensus"] = estimated
    out["eps_previous"] = as_float(out.get("eps_previous"))
    out["revenue_actual"] = as_float(out.get("revenue_actual"))
    out["revenue_estimated"] = as_float(out.get("revenue_estimated"))
    out["last_updated"] = as_date(out.get("last_updated"))
    return out


class ConvexvalueEarningsCalendarFetcher(
    Fetcher[ConvexvalueEarningsCalendarQueryParams, list[ConvexvalueEarningsCalendarData]]
):
    """Fetch the FMP earnings calendar through ConvexValue in <=7-day paged segments."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEarningsCalendarQueryParams:
        return ConvexvalueEarningsCalendarQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEarningsCalendarQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            start, end = _earnings_window(query.start_date, query.end_date)
            raw_count = 0
            normalized: list[dict[str, Any]] = []
            for seg_start, seg_end in day_segments(start, end, CALENDAR_SEGMENT_DAYS):
                batch = await _read_calendar_pages("earnings-calendar", start=seg_start, end=seg_end)
                raw_count += len(batch)
                normalized.extend(_normalize_earnings_row(raw) for raw in batch)
            valid = [row for row in normalized if row.get("report_date") is not None and row.get("symbol")]
            _fail_if_all_malformed("earnings-calendar", raw_count, valid)
            wanted = to_fmp_symbol(query.symbol) if query.symbol else None
            rows: list[dict[str, Any]] = []
            seen: set[tuple[date, str]] = set()
            for row in valid:
                report, symbol = row["report_date"], row["symbol"]
                # A row outside the requested window is an upstream overrun; the same
                # (report date, symbol) row repeated by a page or a neighbouring segment is one event.
                if not start <= report <= end or (report, symbol) in seen:
                    continue
                if wanted is not None and symbol != wanted:
                    continue
                seen.add((report, symbol))
                rows.append(row)
            return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueEarningsCalendarQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEarningsCalendarData]]:
        del kwargs
        records = [ConvexvalueEarningsCalendarData.model_validate(row) for row in data]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda record: (record.report_date, record.symbol),
            reverse=False,
            source=SOURCE_NAME,
        )


# --------------------------------------------------------------------------- #
# economic_calendar (FMP economic-calendar)
# --------------------------------------------------------------------------- #


class ConvexvalueEconomicCalendarQueryParams(EconomicCalendarQueryParams):
    """Economic calendar query: dates are UTC days, inclusive; the default resolves to the last 7 days."""

    country: str | None = Field(
        default=None,
        description="Keep this country only (FMP spelling, e.g. ``United States``); passed upstream as ``country``.",
    )
    impact: str | None = Field(
        default=None, description="Keep this impact level only (``High`` / ``Medium`` / ``Low``)."
    )
    limit: int | None = Field(default=None, ge=1, description="Max records returned. Default: all.")

    @model_validator(mode="after")
    def _validate_query(self) -> ConvexvalueEconomicCalendarQueryParams:
        _validate_window(self.start_date, self.end_date)
        return self


class ConvexvalueEconomicCalendarData(EconomicCalendarData):
    """One calendar event: FMP's ``impact``/``estimate`` map onto the standard fields,
    plus the change columns the official openbb_fmp fetcher declares."""

    __alias_dict__ = {
        "consensus": "estimate",
        "importance": "impact",
    }

    change: float | None = Field(default=None, description="Value change since the previous release.")
    change_percent: float | None = Field(
        default=None,
        description="Percentage change since the previous release, as a fraction.",
        json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100},
    )


def _economic_window(start: date | None, end: date | None) -> tuple[date, date]:
    """Closed UTC-day window: both bounds -> validated window; one bound -> that day (a lone start
    reads to today); none -> the last 7 days ending today."""
    _validate_window(start, end)
    if start is None and end is None:
        day = utc_today()
        return day - timedelta(days=ECONOMIC_WINDOW_DAYS - 1), day
    if start is None:
        return end, end  # type: ignore[return-value]
    if end is None:
        return start, max(start, utc_today())
    return start, end


def _parse_event_instant(value: Any) -> datetime | None:
    """FMP prints event instants in UTC; a date-only print becomes that day's midnight."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if len(text) < 10:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace(" ", "T", 1))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _normalize_economic_row(row: dict[str, Any]) -> dict[str, Any]:
    """FMP calendar row -> model-ready row: ``estimate``/``impact`` mapped onto the standard names."""
    out = snake_keys(row)
    out["date"] = _parse_event_instant(out.pop("date", None))
    out["consensus"] = (
        _number_or_text(out.pop("estimate")) if "estimate" in out else _number_or_text(out.get("consensus"))
    )
    out["importance"] = (
        _number_or_text(out.pop("impact")) if "impact" in out else _number_or_text(out.get("importance"))
    )
    out["category"] = clean_text(out.get("category"))
    out["country"] = clean_text(out.get("country"))
    out["event"] = clean_text(out.get("event"))
    out["currency"] = clean_text(out.get("currency"))
    out["unit"] = clean_text(out.get("unit"))
    out["previous"] = _number_or_text(out.get("previous"))
    out["revised"] = _number_or_text(out.get("revised"))
    out["actual"] = _number_or_text(out.get("actual"))
    out["change"] = as_float(out.get("change"))
    out["change_percent"] = _percent_fraction(out.get("change_percent"))
    out["source"] = SOURCE_NAME
    return out


class ConvexvalueEconomicCalendarFetcher(
    Fetcher[ConvexvalueEconomicCalendarQueryParams, list[ConvexvalueEconomicCalendarData]]
):
    """Fetch the FMP economic calendar through ConvexValue in <=7-day paged segments."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEconomicCalendarQueryParams:
        return ConvexvalueEconomicCalendarQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEconomicCalendarQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            start, end = _economic_window(query.start_date, query.end_date)
            country = query.country.strip().casefold() if query.country else None
            impact = query.impact.strip().casefold() if query.impact else None
            raw_count = 0
            normalized: list[dict[str, Any]] = []
            for seg_start, seg_end in day_segments(start, end, CALENDAR_SEGMENT_DAYS):
                batch = await _read_calendar_pages(
                    "economic-calendar", start=seg_start, end=seg_end, country=query.country
                )
                raw_count += len(batch)
                normalized.extend(_normalize_economic_row(raw) for raw in batch)
            valid = [row for row in normalized if row.get("date") is not None]
            _fail_if_all_malformed("economic-calendar", raw_count, valid)
            rows: list[dict[str, Any]] = []
            seen: set[tuple[datetime, str, str]] = set()
            for row in valid:
                moment = row["date"]
                # A row outside the requested window is an upstream overrun; the same instant,
                # region and event name repeated by a page or a neighbouring segment is one event.
                if not start <= moment.date() <= end:
                    continue
                if country is not None and str(row.get("country") or "").casefold() != country:
                    continue
                if impact is not None and str(row.get("importance") or "").casefold() != impact:
                    continue
                key = (moment, str(row.get("country") or "").casefold(), str(row.get("event") or "").casefold())
                if key in seen:
                    continue
                seen.add(key)
                rows.append(row)
            return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueEconomicCalendarQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueEconomicCalendarData]]:
        del kwargs

        def sort_key(record: ConvexvalueEconomicCalendarData) -> tuple[datetime, str, str] | None:
            if record.date is None:
                return None
            return record.date, str(record.country or "").casefold(), str(record.event or "").casefold()

        records = [ConvexvalueEconomicCalendarData.model_validate(row) for row in data]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=sort_key,
            reverse=False,
            source=SOURCE_NAME,
        )


# --------------------------------------------------------------------------- #
# risk_premium (FMP market-risk-premium)
# --------------------------------------------------------------------------- #


class ConvexvalueRiskPremiumQueryParams(RiskPremiumQueryParams):
    """Risk premium query: the whole country snapshot is read once and filtered locally."""

    country: str | None = Field(default=None, description="Keep this country only (case-insensitive).")
    limit: int | None = Field(default=None, ge=1, description="Max records returned. Default: all.")


class ConvexvalueRiskPremiumFetcher(Fetcher[ConvexvalueRiskPremiumQueryParams, list[RiskPremiumData]]):
    """Fetch the FMP market-risk-premium snapshot through ConvexValue (values as published)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueRiskPremiumQueryParams:
        return ConvexvalueRiskPremiumQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueRiskPremiumQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            batch = await fetch_fmp_rows("market-risk-premium")
            rows: list[dict[str, Any]] = []
            for raw in batch:
                out = snake_keys(raw)
                country = clean_text(out.get("country"))
                if country is None:  # the standard field is required: an unnamed market is malformed
                    continue
                rows.append(
                    {
                        "country": country,
                        "continent": clean_text(out.get("continent")),
                        "total_equity_risk_premium": _positive(out.get("total_equity_risk_premium")),
                        "country_risk_premium": _non_negative(out.get("country_risk_premium")),
                    }
                )
            _fail_if_all_malformed("market-risk-premium", len(batch), rows)
        if query.country:
            needle = query.country.strip().casefold()
            rows = [row for row in rows if row["country"].casefold() == needle]
        return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueRiskPremiumQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[RiskPremiumData]]:
        del kwargs
        records = [RiskPremiumData.model_validate(row) for row in data]
        return finalize_rows(
            records,
            limit=query.limit,
            sort_key=lambda record: record.country,
            reverse=False,
            source=SOURCE_NAME,
        )


# --------------------------------------------------------------------------- #
# economic_indicators (FMP economic-indicators)
# --------------------------------------------------------------------------- #


class ConvexvalueEconomicIndicatorsQueryParams(EconomicIndicatorsQueryParams):
    """Economic indicators query: one FMP series name; the endpoint serves US series and takes no frequency."""

    @model_validator(mode="after")
    def _validate_query(self) -> ConvexvalueEconomicIndicatorsQueryParams:
        if not (self.symbol or "").strip():
            raise ValueError("symbol must name one series")
        self.symbol = self.symbol.strip()
        if self.frequency is not None:
            raise ValueError("the FMP economic-indicators endpoint has no frequency parameter")
        country = (self.country or "").strip()
        if country and country.upper() not in _US_COUNTRY_NAMES:
            raise ValueError("the FMP economic-indicators endpoint serves US series only (country=US or omitted)")
        _validate_window(self.start_date, self.end_date)
        return self


def _indicator_window(start: date | None, end: date | None) -> tuple[date, date] | None:
    """``(start, end)`` of the series window, or ``None`` when no bound is given (the upstream's
    latest stretch, one request): a lone end looks back a year; a lone start reads to today."""
    _validate_window(start, end)
    if start is None and end is None:
        return None
    if start is None:
        try:
            return end - timedelta(days=INDICATOR_LOOKBACK_DAYS - 1), end  # type: ignore[operator]
        except OverflowError as exc:
            raise ValueError(f"end_date {end.isoformat()} is out of range for a 365-day look-back") from exc  # type: ignore[union-attr]
    day = utc_today()
    if end is None:
        if start > day:
            raise ValueError(f"start_date {start.isoformat()} is in the future (today is {day.isoformat()})")
        return start, day
    return start, end


def _normalize_indicator_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """One observation: the series ``name`` becomes ``symbol``; an undated or unnamed row is malformed."""
    out = snake_keys(row)
    symbol = clean_text(out.get("name")) or clean_text(out.get("symbol"))
    day = as_date(out.get("date"))
    if symbol is None or day is None:
        return None
    return {
        "date": day,
        "symbol": symbol,
        "symbol_root": clean_text(out.get("symbol_root")),
        "country": "US",
        "value": as_float(out.get("value")),
    }


class ConvexvalueEconomicIndicatorsFetcher(
    Fetcher[ConvexvalueEconomicIndicatorsQueryParams, list[EconomicIndicatorsData]]
):
    """Fetch one FMP economic-indicators series through ConvexValue in <=360-day segments."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueEconomicIndicatorsQueryParams:
        return ConvexvalueEconomicIndicatorsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueEconomicIndicatorsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            window = _indicator_window(query.start_date, query.end_date)
            raw_count = 0
            normalized: list[dict[str, Any]] = []
            if window is None:
                batch = await fetch_fmp_rows("economic-indicators", name=query.symbol)
                raw_count = len(batch)
                normalized = [row for row in (_normalize_indicator_row(raw) for raw in batch) if row is not None]
            else:
                for seg_start, seg_end in day_segments(window[0], window[1], INDICATOR_SEGMENT_DAYS):
                    batch = await fetch_fmp_rows(
                        "economic-indicators",
                        name=query.symbol,
                        **{"from": seg_start.isoformat(), "to": seg_end.isoformat()},
                    )
                    raw_count += len(batch)
                    normalized.extend(
                        row for row in (_normalize_indicator_row(raw) for raw in batch) if row is not None
                    )
            _fail_if_all_malformed("economic-indicators", raw_count, normalized)
            rows: list[dict[str, Any]] = []
            seen: set[tuple[date, str]] = set()
            for row in normalized:
                if window is not None and not window[0] <= row["date"] <= window[1]:
                    continue  # an upstream overrun under a window the caller did not ask for
                key = (row["date"], row["symbol"])
                if key in seen:
                    continue
                seen.add(key)
                rows.append(row)
            return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueEconomicIndicatorsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[EconomicIndicatorsData]]:
        del kwargs
        records = [EconomicIndicatorsData.model_validate(row) for row in data]
        return finalize_rows(
            records,
            sort_key=lambda record: (record.date, record.symbol or ""),
            reverse=False,
            source=SOURCE_NAME,
        )


# --------------------------------------------------------------------------- #
# treasury_rates and yield_curve (FMP treasury-rates)
# --------------------------------------------------------------------------- #


class ConvexvalueTreasuryRatesQueryParams(TreasuryRatesQueryParams):
    """Treasury rates query: the default window is the last 90 days ending today."""

    @model_validator(mode="after")
    def _validate_query(self) -> ConvexvalueTreasuryRatesQueryParams:
        _validate_window(self.start_date, self.end_date)
        return self


def _treasury_window(start: date | None, end: date | None) -> tuple[date, date]:
    """Closed observation window: both bounds -> validated window; a lone end looks back 90 days;
    a lone start reads to today (a future start is a parameter error); none -> the last 90 days."""
    _validate_window(start, end)
    if start is None and end is None:
        day = utc_today()
        return day - timedelta(days=TREASURY_LOOKBACK_DAYS - 1), day
    if start is None:
        try:
            return end - timedelta(days=TREASURY_LOOKBACK_DAYS - 1), end  # type: ignore[operator]
        except OverflowError as exc:
            raise ValueError(f"end_date {end.isoformat()} is out of range for a 90-day look-back") from exc  # type: ignore[union-attr]
    day = utc_today()
    if end is None:
        if start > day:
            raise ValueError(f"start_date {start.isoformat()} is in the future (today is {day.isoformat()})")
        return start, day
    return start, end


def _normalize_treasury_row(row: dict[str, Any]) -> dict[str, Any]:
    """One day of par yields: percent points -> fractions (a real ``0`` stays ``0.0``)."""
    out = snake_keys(row)
    record: dict[str, Any] = {"date": as_date(out.get("date"))}
    for wide, standard in _TREASURY_MATURITIES.items():
        rate = as_float(out.get(wide))
        record[standard] = None if rate is None else rate / 100.0
    return record


class ConvexvalueTreasuryRatesFetcher(Fetcher[ConvexvalueTreasuryRatesQueryParams, list[TreasuryRatesData]]):
    """Fetch the FMP treasury-rates daily series through ConvexValue in <=90-day segments."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueTreasuryRatesQueryParams:
        return ConvexvalueTreasuryRatesQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueTreasuryRatesQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            start, end = _treasury_window(query.start_date, query.end_date)
            raw_count = 0
            normalized: list[dict[str, Any]] = []
            for seg_start, seg_end in day_segments(start, end, TREASURY_SEGMENT_DAYS):
                batch = await fetch_fmp_rows(
                    "treasury-rates", **{"from": seg_start.isoformat(), "to": seg_end.isoformat()}
                )
                raw_count += len(batch)
                normalized.extend(_normalize_treasury_row(raw) for raw in batch)
            dated = [row for row in normalized if row.get("date") is not None]
            _fail_if_all_malformed("treasury-rates", raw_count, dated)
            rows: list[dict[str, Any]] = []
            seen: set[date] = set()
            for row in dated:
                # A row outside the requested window is an upstream overrun; the same day
                # answered by two segments is one observation.
                if not start <= row["date"] <= end or row["date"] in seen:
                    continue
                seen.add(row["date"])
                rows.append(row)
            return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueTreasuryRatesQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[TreasuryRatesData]]:
        del kwargs
        records = [TreasuryRatesData.model_validate(row) for row in data]
        return finalize_rows(records, sort_key=lambda record: record.date, reverse=False, source=SOURCE_NAME)


class ConvexvalueYieldCurveQueryParams(YieldCurveQueryParams):
    """Yield curve query: one date (or comma-separated dates); the default reads the latest observation."""

    __json_schema_extra__ = {"date": {"multiple_items_allowed": True}}


class ConvexvalueYieldCurveData(YieldCurveData):
    """One point of the curve: the observed date, the maturity and the par yield as a fraction."""

    rate: float | None = Field(
        default=None,
        description="Par yield as a fraction (4.94% -> 0.0494).",
        json_schema_extra={"x-unit_measurement": "percent", "x-frontend_multiply": 100},
    )


def _requested_dates(value: Any) -> list[date]:
    """The requested curve dates (the standard query folds comma-separated dates into one string)."""
    days: list[date] = []
    for part in str(value).split(","):
        text = part.strip()
        if not text:
            continue
        try:
            day = date.fromisoformat(text[:10])
        except ValueError as exc:
            raise ValueError(f"invalid curve date: {text!r}") from exc
        if day not in days:
            days.append(day)
    if not days:
        raise ValueError("date names no usable curve date")
    return sorted(days)


async def _read_curve_for_day(day: date) -> dict[str, Any] | None:
    """The latest treasury-rates observation on or before *day*, searched backwards in <=30-day slices.

    The endpoint truncates a long window to its newest rows, so the search reads one slice at a
    time, newest first; a slice that answers nothing on or before the day proves nothing about
    older days and the search continues, within ``CURVE_LOOKBACK_DAYS`` in total.
    """
    try:
        floor = day - timedelta(days=CURVE_LOOKBACK_DAYS - 1)
    except OverflowError:
        floor = date.min
    cursor_end = day
    while cursor_end >= floor:
        seg_start = max(floor, cursor_end - timedelta(days=CURVE_SEGMENT_DAYS - 1))
        batch = await fetch_fmp_rows("treasury-rates", **{"from": seg_start.isoformat(), "to": cursor_end.isoformat()})
        usable = [
            row
            for row in (_normalize_treasury_row(raw) for raw in batch)
            if row.get("date") is not None and seg_start <= row["date"] <= cursor_end and row["date"] <= day
        ]
        if usable:
            observed = max(row["date"] for row in usable)
            return next(row for row in usable if row["date"] == observed)
        try:
            cursor_end = seg_start - timedelta(days=1)
        except OverflowError:
            break
    return None


def _flatten_curve(curve: dict[str, Any]) -> list[dict[str, Any]]:
    """The wide one-day row -> one long-table row per maturity, shortest maturity first."""
    return [{"date": curve["date"], "maturity": maturity, "rate": curve.get(maturity)} for maturity in _MATURITY_ORDER]


class ConvexvalueYieldCurveFetcher(Fetcher[ConvexvalueYieldCurveQueryParams, list[ConvexvalueYieldCurveData]]):
    """Fetch the par-yield curve for one day (or the latest) through ConvexValue, wide table flattened."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueYieldCurveQueryParams:
        return ConvexvalueYieldCurveQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueYieldCurveQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            if query.date is None:
                # No date: the upstream answers its latest stretch in one request; the newest
                # observation is the curve.
                snapshot = await fetch_fmp_rows("treasury-rates")
                dated = [
                    row for row in (_normalize_treasury_row(raw) for raw in snapshot) if row.get("date") is not None
                ]
                if not dated:
                    return []
                observed = max(row["date"] for row in dated)
                return _flatten_curve(next(row for row in dated if row["date"] == observed))
            rows: list[dict[str, Any]] = []
            for day in _requested_dates(query.date):
                curve = await _read_curve_for_day(day)
                if curve is not None:
                    rows.extend(_flatten_curve(curve))
            return rows

    @staticmethod
    def transform_data(
        query: ConvexvalueYieldCurveQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueYieldCurveData]]:
        del kwargs
        records = [ConvexvalueYieldCurveData.model_validate(row) for row in data]
        return finalize_rows(
            records,
            sort_key=lambda record: (record.date, _MATURITY_ORDER.index(record.maturity)),
            reverse=False,
            source=SOURCE_NAME,
        )


__all__ = [
    "CALENDAR_MAX_PAGES",
    "CALENDAR_SEGMENT_DAYS",
    "CURVE_LOOKBACK_DAYS",
    "CURVE_SEGMENT_DAYS",
    "ConvexvalueEarningsCalendarData",
    "ConvexvalueEarningsCalendarFetcher",
    "ConvexvalueEarningsCalendarQueryParams",
    "ConvexvalueEconomicCalendarData",
    "ConvexvalueEconomicCalendarFetcher",
    "ConvexvalueEconomicCalendarQueryParams",
    "ConvexvalueEconomicIndicatorsFetcher",
    "ConvexvalueEconomicIndicatorsQueryParams",
    "ConvexvalueRiskPremiumFetcher",
    "ConvexvalueRiskPremiumQueryParams",
    "ConvexvalueTreasuryRatesFetcher",
    "ConvexvalueTreasuryRatesQueryParams",
    "ConvexvalueYieldCurveData",
    "ConvexvalueYieldCurveFetcher",
    "ConvexvalueYieldCurveQueryParams",
    "INDICATOR_LOOKBACK_DAYS",
    "INDICATOR_SEGMENT_DAYS",
    "TREASURY_LOOKBACK_DAYS",
    "TREASURY_SEGMENT_DAYS",
]
