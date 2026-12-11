"""Futu economic calendar (``economy.calendar`` with ``--provider futunn``).

Standard-model identity: the fetcher registers under the shared official key
``EconomicCalendar`` (route ``economy.calendar`` in the official OpenBB V5
``openbb-economy`` router package).

The endpoint (``tabs=4``) groups events by their UTC day; ``nation[]`` /
``star[]`` are repeated array keys and the pages follow a ``seqMark`` cursor.
Without an explicit country the combined ``nation[]=0..11`` query is
**checked against per-region chains** (verified live: the combined array is
answered with a subset of regions), so every known nation code is read on its
own and events the combined chain missed are added by event identity; a
mapped country (``US`` -> nation 5, ``CN`` -> 1, ...) reads one exact chain
and needs no check. A failed region chain is a coverage gap carrying the
region name.

Dates are UTC calendar days, closed on both ends; a window wider than seven
days is silently truncated upstream, so the window is read in segments of at
most :data:`MAX_CALENDAR_SEGMENT_DAYS` days. Rows read before a failed page
are kept and the failure is reported (``status=partial``); a segment that
answered nothing at all fails the command (single source, no fallback).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.economic_calendar import (
    EconomicCalendarData,
    EconomicCalendarQueryParams,
)
from pydantic import Field

from .. import source as futu_source
from ..calendar import (
    ALL_NATION_CODES,
    NATION_BY_REGION,
    economic_calendar_params,
    event_identity,
    normalize_economic,
)
from ..errors import parameter_error
from ..source import get_calendar_pages
from ..window import MAX_CALENDAR_SEGMENT_DAYS, day_segments, resolve_calendar_window

#: Hard cap of one call (per-region verification multiplies the page count: a
#: regionless day can hold 60+ pages of 20 rows).
MAX_ECONOMIC_LIMIT = 2000
DEFAULT_ECONOMIC_LIMIT = 500


class FutunnEconomicCalendarQueryParams(EconomicCalendarQueryParams):
    """Economic calendar query: dates are UTC calendar days, closed on both ends; the default is UTC today."""

    country: str | None = Field(
        default=None,
        description="ISO code or mapped region (US, CN, HK, TW, GB, DE, FR, JP, KR, CA, AU, SG, EU, NZ, IN, ES, "
        "CH, RU, IT). Omit for every available region.",
    )
    limit: int | None = Field(
        default=None,
        ge=1,
        le=MAX_ECONOMIC_LIMIT,
        description=f"Max records returned (after merging and sorting); default {DEFAULT_ECONOMIC_LIMIT}, at most "
        f"{MAX_ECONOMIC_LIMIT}.",
    )


class FutunnEconomicCalendarData(EconomicCalendarData):
    """One economic event from Futu: the standard fields carry the Futu values."""

    event_id: str | None = Field(default=None, description="Stable upstream identity of the event.")


class FutunnEconomicCalendarFetcher(Fetcher[FutunnEconomicCalendarQueryParams, list[FutunnEconomicCalendarData]]):
    """Fetch the Futu economic calendar (economic data, ``tabs=4``)."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> FutunnEconomicCalendarQueryParams:
        query = FutunnEconomicCalendarQueryParams(**params)
        if query.country is not None and not query.country.strip():
            query.country = None
        elif query.country is not None and query.country.strip().upper() not in NATION_BY_REGION:
            raise parameter_error(
                "country",
                "futunn economic calendar maps these regions only: " + ", ".join(sorted(NATION_BY_REGION)),
            )
        try:
            resolve_calendar_window(query.start_date, query.end_date)
        except ValueError as exc:
            raise parameter_error("start_date", str(exc)) from None
        return query

    @staticmethod
    async def aextract_data(
        query: FutunnEconomicCalendarQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del credentials, kwargs
        start, end = resolve_calendar_window(query.start_date, query.end_date)
        region = (query.country or "").strip().upper() or None
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        gaps: list[dict[str, str]] = []
        complete = True
        for seg_start, seg_end in day_segments(start, end, MAX_CALENDAR_SEGMENT_DAYS):
            label = seg_start.isoformat() if seg_start == seg_end else f"{seg_start.isoformat()}..{seg_end.isoformat()}"
            if region is not None and region in NATION_BY_REGION:
                # One exact chain: a mapped region has its own nation code.
                codes: tuple[str, ...] = (NATION_BY_REGION[region],)
                keep_region = region
            else:
                # Regionless (or the shared "other" nation): the combined
                # chain is checked against per-region chains below.
                codes = ALL_NATION_CODES if region is None else ()
                keep_region = None
            if codes:
                chain = await _read_chain(seg_start, seg_end, codes)
                seg_rows, seg_gaps, seg_complete = _segment_rows(chain, seg_start, seg_end, seen, keep=keep_region)
                rows.extend(seg_rows)
                gaps.extend({**gap, "scope": f"{label}/{gap['scope']}"} for gap in seg_gaps)
                complete = complete and seg_complete
            if region is None:
                # Per-region verification: the live endpoint answers the
                # combined array with a subset of regions, so each known
                # nation code is paged on its own and its events are added
                # (by identity; exact repeats are dropped). A failed region
                # chain is a gap carrying the region name.
                for code in ALL_NATION_CODES:
                    region_chain = await _read_chain(seg_start, seg_end, (code,))
                    region_rows, region_gaps, region_complete = _segment_rows(
                        region_chain,
                        seg_start,
                        seg_end,
                        seen,
                        keep=None,
                        label=f"nation {code}",
                    )
                    rows.extend(region_rows)
                    gaps.extend({**gap, "scope": f"{label}/region {gap['scope']}"} for gap in region_gaps)
                    complete = complete and region_complete
        if not rows and not complete:
            raise futu_source.FutuError(f"Futu economic calendar failed: {gaps[-1]['message'] if gaps else 'no data'}")
        return _with_metadata(rows, gaps, complete)

    @staticmethod
    def transform_data(
        query: FutunnEconomicCalendarQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[FutunnEconomicCalendarData]]:
        del kwargs
        rows = [row for row in data if isinstance(row, dict) and "_calendar_meta" not in row]
        records = sorted(
            (FutunnEconomicCalendarData.model_validate(row) for row in rows),
            key=lambda record: (
                record.date.timestamp() if isinstance(record.date, datetime) else 0.0,
                str(record.country or ""),
                str(record.event or ""),
            ),
        )
        limit = query.limit if query.limit is not None else DEFAULT_ECONOMIC_LIMIT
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


async def _read_chain(seg_start: date, seg_end: date, nation_codes: tuple[str, ...]) -> Any:
    """One cursor chain: the window's query for the given nation codes."""
    return await get_calendar_pages(
        what="Futu economic calendar",
        params_for=lambda seq_mark, _codes=nation_codes: (
            economic_calendar_params(seg_start, seg_end, nation_codes=_codes)
            + ([("seqMark", seq_mark)] if seq_mark else [])
        ),
    )


def _segment_rows(
    chain: Any,
    seg_start: date,
    seg_end: date,
    seen: set[str],
    *,
    keep: str | None,
    label: str = "combined",
) -> tuple[list[dict[str, Any]], list[dict[str, str]], bool]:
    """``(rows, gaps, complete)`` of one chain, optionally kept to one region.

    A row enters the result when its instant parses, lies inside the segment
    and is new. With ``keep`` set, a row whose normalized region differs is
    excluded (an explicit country filters on the row's real region). One
    malformed item drops itself and is counted; the other rows survive. The
    exclusions (region filter, window overflow) are reported as gaps, never
    silent.
    """
    rows: list[dict[str, Any]] = []
    gaps: list[dict[str, str]] = []
    dropped = chain.malformed
    outside = 0
    for item in chain.records:
        identity = event_identity(item)
        if identity in seen:
            continue
        try:
            row = normalize_economic(item)
        except Exception:  # noqa: BLE001 — a malformed event drops itself, never the pages before it
            dropped += 1
            continue
        if row is None:
            dropped += 1  # no usable instant: an undated event is never stamped "now"
            continue
        if keep is not None and row.get("country") != keep:
            outside += 1
            continue
        moment = row["date"]
        day = moment.date() if isinstance(moment, datetime) else moment
        if day < seg_start or day > seg_end:
            outside += 1
            continue
        seen.add(identity)
        rows.append(row)
    if dropped:
        scope = "malformed rows" if label == "combined" else f"nation {label} malformed rows"
        gaps.append({"scope": scope, "category": "data", "message": f"{dropped} malformed item(s) were dropped"})
    if outside:
        scope = "rows outside the window" if label == "combined" else f"nation {label} rows outside the window"
        gaps.append(
            {"scope": scope, "category": "data", "message": f"{outside} row(s) outside the window were excluded"}
        )
    if chain.error is not None:
        scope = "upstream" if label == "combined" else f"nation {label}"
        gaps.append({"scope": scope, "category": "upstream", "message": chain.error})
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
