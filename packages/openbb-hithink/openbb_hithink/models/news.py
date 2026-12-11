"""Official OpenBB V5 ``openbb-news`` standard-model fetchers backed by HiThink News REST API."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.company_news import (
    CompanyNewsData as StandardCompanyNewsData,
)
from openbb_core.provider.standard_models.company_news import (
    CompanyNewsQueryParams as StandardCompanyNewsQueryParams,
)
from openbb_core.provider.standard_models.world_news import (
    WorldNewsData as StandardWorldNewsData,
)
from openbb_core.provider.standard_models.world_news import (
    WorldNewsQueryParams as StandardWorldNewsQueryParams,
)
from pydantic import Field, field_validator

from ..errors import HithinkParameterError
from ..symbols import ms_to_utc_datetime, normalize_a_share_symbol
from ..transport import EnvelopeResult, fetch_hithink
from .base import extract_envelope_metadata, extract_records

#: Public HiThink flash-news channel IDs.
FlashTagId = Literal[21103, 34843, 33775, 21111, 21105, 21107]


# --------------------------------------------------------------------------- #
# 25. news.company -> GET /api/news/stock/timeline-list
# --------------------------------------------------------------------------- #


class HithinkCompanyNewsQueryParams(StandardCompanyNewsQueryParams):
    """Per-stock timeline news for one A-share thscode."""

    symbol: str = Field(description="Single A-share thscode (e.g. '300033.SZ').")
    limit: int | None = Field(default=None, ge=1, le=100, description="Items per page (1-100).")
    offset: str | None = Field(default="first", description="Pagination cursor ('first' for initial page).")

    @field_validator("symbol", mode="before")
    @classmethod
    def symbols_validate(cls, value: Any) -> str:
        return normalize_a_share_symbol(value, field_name="symbol")

    @field_validator("offset", mode="before")
    @classmethod
    def validate_offset(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("offset must be a cursor string (e.g. 'first') for provider 'hithink'")
        return value


class HithinkCompanyNewsData(StandardCompanyNewsData):
    """HiThink per-stock timeline news item."""


class HithinkCompanyNewsFetcher(Fetcher[HithinkCompanyNewsQueryParams, HithinkCompanyNewsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkCompanyNewsQueryParams:
        return HithinkCompanyNewsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkCompanyNewsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        if query.start_date and query.end_date and query.start_date > query.end_date:
            raise HithinkParameterError("start_date must not come after end_date")
        params: dict[str, Any] = {
            "thscode": query.symbol,
            "offset": (query.offset or "first").strip() or "first",
        }
        if query.limit is not None:
            params["size"] = query.limit
        return await fetch_hithink("/api/news/stock/timeline-list", params, credentials=credentials)

    @staticmethod
    def transform_data(
        query: HithinkCompanyNewsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkCompanyNewsData]]:
        del kwargs
        rows = extract_records(data, items_mode="items", path="/api/news/stock/timeline-list")
        records: list[HithinkCompanyNewsData] = []
        for row in rows:
            published = ms_to_utc_datetime(row.get("publish_time_ms")) or datetime.now(tz=timezone.utc)
            if query.start_date and published.date() < query.start_date:
                continue
            if query.end_date and published.date() > query.end_date:
                continue
            title = row.get("title")
            url = row.get("jump_url")
            if not title or not url:
                continue
            pic = row.get("pic_url")
            records.append(
                HithinkCompanyNewsData.model_validate(
                    {
                        "date": published,
                        "title": str(title),
                        "url": str(url),
                        "excerpt": row.get("summary"),
                        "author": row.get("author"),
                        "publisher": row.get("source"),
                        "images": [{"url": str(pic)}] if pic else None,
                        "symbols": query.symbol,
                        "id": row.get("id"),
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 26. news.world -> GET /api/news/flash/list
# --------------------------------------------------------------------------- #


class HithinkWorldNewsQueryParams(StandardWorldNewsQueryParams):
    """HiThink real-time financial flash news (default channel 21103: A-share)."""

    tag_id: FlashTagId = Field(
        default=21103,
        description=(
            "Channel ID: 21103 (A-share), 34843 (Notice), 33775 (Futures), 21111 (Anomaly), 21105 (HK), 21107 (US)."
        ),
    )
    seq: str = Field(
        default="0",
        description="Decimal pagination cursor ('0' for first screen; pass previous last item's seq for older items).",
    )
    limit: int | None = Field(default=None, ge=1, le=200, description="Maximum items returned.")

    @field_validator("start_date", mode="before")
    @classmethod
    def start_date_validate(cls, value: Any) -> Any:
        return value

    @field_validator("end_date", mode="before")
    @classmethod
    def end_date_validate(cls, value: Any) -> Any:
        return value


class HithinkWorldNewsData(StandardWorldNewsData):
    """HiThink flash news item."""


class HithinkWorldNewsFetcher(Fetcher[HithinkWorldNewsQueryParams, HithinkWorldNewsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkWorldNewsQueryParams:
        return HithinkWorldNewsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkWorldNewsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        if query.start_date and query.end_date and query.start_date > query.end_date:
            raise HithinkParameterError("start_date must not come after end_date")
        seq = query.seq.strip()
        if not seq.isdigit():
            raise HithinkParameterError("seq must be a decimal digit string (e.g. '0')")
        return await fetch_hithink(
            "/api/news/flash/list",
            {"tag_id": query.tag_id, "seq": seq},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkWorldNewsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkWorldNewsData]]:
        del kwargs
        rows = extract_records(data, items_mode="items", path="/api/news/flash/list")
        records: list[HithinkWorldNewsData] = []
        for row in rows:
            created = ms_to_utc_datetime(row.get("create_time_ms")) or datetime.now(tz=timezone.utc)
            if query.start_date and created.date() < query.start_date:
                continue
            if query.end_date and created.date() > query.end_date:
                continue
            title = row.get("title")
            if not title:
                continue
            pic = row.get("pic_url")
            records.append(
                HithinkWorldNewsData.model_validate(
                    {
                        "date": created,
                        "title": str(title),
                        "url": row.get("encoded_url"),
                        "excerpt": row.get("summary"),
                        "images": [{"url": str(pic)}] if pic else None,
                        "id": row.get("id"),
                        "seq": row.get("seq"),
                        "tags": row.get("tags"),
                        "tag_id": query.tag_id,
                        "source": "hithink",
                    }
                )
            )
        if query.limit is not None:
            records = records[: query.limit]
        next_seq = rows[-1].get("seq") if rows else None
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(
                data,
                extra={"tag_id": query.tag_id, "next_seq": next_seq, "returned": len(records)},
            ),
        )
