"""Futu earnings calendar (``equity.calendar.earnings`` with ``--provider futunn``).

Standard-model identity: the fetcher registers under the shared official key
``CalendarEarnings`` (route ``equity.calendar.earnings`` in the official
OpenBB V5 ``openbb-equity`` router package).

The endpoint (``tabs=1``, ``marketList`` 1/2/4 for US/HK/CN) groups rows by
the report date in the listing market's time zone and paginates 20 rows per
page with a ``seqMark`` cursor. A window wider than seven days is silently
truncated upstream, so the query window is read in segments of at most
:data:`MAX_CALENDAR_SEGMENT_DAYS` days and each segment's cursor chain runs
to its last page (a last page may carry next-day rows, which are dropped).
Rows read before a failed page are kept and the failure is reported as a
coverage gap (``status=partial``); a chain that answered nothing at all fails
the command (single source, no fallback).

Rows are filtered by the row's own upstream listing (``stockMarket`` -> its
market label): the page can mix venues, so a row of another market inside a
segment is dropped, never mislabelled. The endpoint publishes no EPS or
revenue figures — those standard cells stay ``None`` — and no symbol filter:
Futu offers none, so none is invented.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.calendar_earnings import (
    CalendarEarningsData,
    CalendarEarningsQueryParams,
)
from pydantic import Field

from .. import source as futu_source
from ..calendar import (
    MARKET_BY_LISTING,
    earnings_calendar_params,
    event_identity,
    normalize_earnings,
)
from ..errors import parameter_error
from ..source import get_calendar_pages
from ..window import MAX_CALENDAR_SEGMENT_DAYS, day_segments, resolve_calendar_window

EarningsMarket = Literal["us", "hk", "cn"]

#: Hard cap of one call: the pages are 20 rows, so 1000 rows is at most 50
#: pages — the most a single command invocation may pull from upstream.
MAX_EARNINGS_LIMIT = 1000
DEFAULT_EARNINGS_LIMIT = 200


class FutunnCalendarEarningsQueryParams(CalendarEarningsQueryParams):
    """Earnings calendar query: report dates are inclusive; the default resolves to UTC today."""

    market: EarningsMarket = Field(default="hk", description="Listing market: us, hk (default) or cn.")
    limit: int | None = Field(
        default=None,
        ge=1,
        le=MAX_EARNINGS_LIMIT,
        description=f"Max records returned (after sorting); default {DEFAULT_EARNINGS_LIMIT}, at most "
        f"{MAX_EARNINGS_LIMIT}.",
    )


class FutunnCalendarEarningsData(CalendarEarningsData):
    """One earnings event from Futu: the standard fields stay empty (the endpoint publishes none).

    Provider columns: the listing venue the row really belongs to (the page
    can mix venues), the publication session code and the price change as
    Futu prints them, all raw.
    """

    market: str = Field(description="Listing market the row was selected by: us / hk / cn.")
    listing_market: str | None = Field(default=None, description="Upstream venue code of the row (US/HK/SH/SZ).")
    pub_type: Any | None = Field(default=None, description="Publication session code as given by Futu (raw).")
    change_ratio: Any | None = Field(default=None, description="Price change ratio as given by Futu (raw).")
    change_price: Any | None = Field(default=None, description="Price change as given by Futu (raw).")


class FutunnCalendarEarningsFetcher(Fetcher[FutunnCalendarEarningsQueryParams, list[FutunnCalendarEarningsData]]):
    """Fetch the Futu earnings calendar for one listing market."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> FutunnCalendarEarningsQueryParams:
        query = FutunnCalendarEarningsQueryParams(**params)
        try:
            resolve_calendar_window(query.start_date, query.end_date)
        except ValueError as exc:
            raise parameter_error("start_date", str(exc)) from None
        return query

    @staticmethod
    async def aextract_data(
        query: FutunnCalendarEarningsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del credentials, kwargs
        start, end = resolve_calendar_window(query.start_date, query.end_date)
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        gaps: list[dict[str, str]] = []
        complete = True
        for seg_start, seg_end in day_segments(start, end, MAX_CALENDAR_SEGMENT_DAYS):
            label = seg_start.isoformat() if seg_start == seg_end else f"{seg_start.isoformat()}..{seg_end.isoformat()}"
            chain = await get_calendar_pages(
                what="Futu earnings calendar",
                params_for=lambda seq_mark, _seg=(seg_start, seg_end): (
                    earnings_calendar_params(_seg[0], _seg[1], market=query.market)
                    + ([("seqMark", seq_mark)] if seq_mark else [])
                ),
            )
            seg_rows, seg_gaps, seg_complete = _segment_rows(chain, query.market, seg_start, seg_end, seen)
            rows.extend(seg_rows)
            gaps.extend({**gap, "scope": f"{label}/{gap['scope']}"} for gap in seg_gaps)
            complete = complete and seg_complete
        if not rows and not complete:
            # Nothing answered at all: a failed request, never a valid empty page.
            raise futu_source.FutuError(f"Futu earnings calendar failed: {gaps[-1]['message'] if gaps else 'no data'}")
        return _with_metadata(rows, gaps, complete)

    @staticmethod
    def transform_data(
        query: FutunnCalendarEarningsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[FutunnCalendarEarningsData]]:
        del kwargs
        rows = [row for row in data if isinstance(row, dict) and "_calendar_meta" not in row]
        records = sorted(
            (FutunnCalendarEarningsData.model_validate(row) for row in rows),
            key=lambda record: (record.report_date, record.symbol),
        )
        limit = query.limit if query.limit is not None else DEFAULT_EARNINGS_LIMIT
        limited = records[:limit]
        metadata: dict[str, Any] = {
            "returned": len(limited),
            "total": len(records),
            "truncated": len(limited) < len(records),
        }
        for row in data:
            if isinstance(row, dict) and row.get("_calendar_meta"):
                metadata.update(row["_calendar_meta"])
        return AnnotatedResult(result=limited, metadata=metadata)


def _segment_rows(
    chain: Any,
    market: str,
    seg_start: date,
    seg_end: date,
    seen: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, str]], bool]:
    """``(rows, gaps, complete)`` of one segment's cursor chain.

    A row enters the result when its own upstream listing is confirmed for
    the requested market, its report date lies inside the segment (a last
    page may carry next-day rows) and its identity is new. One malformed item
    drops itself and is counted; the other rows survive.
    """
    rows: list[dict[str, Any]] = []
    gaps: list[dict[str, str]] = []
    dropped = chain.malformed
    rejected = 0
    for item in chain.records:
        identity = event_identity(item)
        if identity in seen:
            continue
        try:
            row = normalize_earnings(item, market=market)
        except Exception:  # noqa: BLE001 — a malformed item drops itself, never the pages before it
            dropped += 1
            continue
        if row is None:
            dropped += 1
            continue
        row_market = MARKET_BY_LISTING.get(str(row.get("listing_market") or ""))
        if row_market != market:
            rejected += 1  # a row of another venue inside this page: it belongs to that market's query
            continue
        report = row["report_date"]
        if report < seg_start or report > seg_end:
            rejected += 1  # a next-day overflow row of the last page (or a stale one): outside the window
            continue
        seen.add(identity)
        rows.append(row)
    if dropped:
        gaps.append(
            {"scope": "malformed rows", "category": "data", "message": f"{dropped} malformed item(s) were dropped"}
        )
    if rejected:
        gaps.append(
            {
                "scope": "rows outside the window or market",
                "category": "data",
                "message": f"{rejected} row(s) of another venue or date were excluded",
            }
        )
    if chain.error is not None:
        gaps.append({"scope": "upstream", "category": "upstream", "message": chain.error})
    complete = chain.complete and chain.pages > 0
    return rows, gaps, complete


def _with_metadata(rows: list[dict[str, Any]], gaps: list[dict[str, str]], complete: bool) -> list[dict[str, Any]]:
    """Attach the coverage block to the row list (always present: the news commands carry it too)."""
    status = "complete" if complete and not gaps else "partial" if rows else "failed"
    coverage: dict[str, Any] = {"source": "futunn", "status": status}
    if gaps:
        coverage["gaps"] = gaps
    rows.append({"_calendar_meta": {"coverage": [coverage]}})
    return rows
