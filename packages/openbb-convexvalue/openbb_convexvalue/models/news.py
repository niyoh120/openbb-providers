"""FMP news through ConvexValue, official openbb_fmp paging.

This is the FMP news library the CV proxy exposes, read as a *single source*:
no other source is consulted, no cross-source de-duplication happens, and
every row is stamped ``source="convexvalue"``. The paging contract is the
official openbb_fmp one — every call sends **one** upstream request whose
``page``/``limit`` are passed through verbatim and the returned page is what
the command answers:

Shared standard models (public commands, ``--provider convexvalue``):

- ``CompanyNews`` (``news.company``) — stock news (``news/stock`` /
  ``news/stock-latest``) by default; ``press_release=True`` selects press
  releases (``news/press-releases`` / ``news/press-releases-latest``).
- ``WorldNews`` (``news.world``) — market feeds selected via ``topic``
  (``general``, ``fmp_articles``, ``press_releases``, ``stocks``, ``forex``,
  ``crypto``). For ``forex``, ``crypto``, ``stocks``, and ``press_releases``,
  an optional ``symbol`` (e.g. ``EURUSD``, ``BTCUSD``, ``AAPL``) switches from
  the undated ``*-latest`` page to the dated symbol/pair endpoint.

``start_date``/``end_date`` pass through as ``from``/``to`` on dated feeds;
on the undated endpoints (latest pages, ``fmp-articles``) the official
openbb_fmp fetchers warn ``start_date and end_date are not supported for
this endpoint.`` and keep the request moving. Rows come back sorted newest
first; the metadata is ``{feed, page, limit, returned}``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.company_news import (
    CompanyNewsData,
)
from openbb_core.provider.standard_models.company_news import (
    CompanyNewsQueryParams as _StandardCompanyNewsQueryParams,
)
from openbb_core.provider.standard_models.world_news import (
    WorldNewsData,
)
from openbb_core.provider.standard_models.world_news import (
    WorldNewsQueryParams as _StandardWorldNewsQueryParams,
)
from pydantic import Field, field_validator, model_validator

from ..news_source import (
    MixedRows,
    fetch_fmp_articles_page_dated,
    fetch_news_page,
    fetch_world_feed_page,
    to_fmp_symbol,
)
from ..transport import command_scope
from ..window import (
    DEFAULT_NEWS_LIMIT,
    FMP_NEWS_MAX_PAGE,
    MAX_NEWS_LIMIT,
    to_utc,
)

WorldNewsTopic = Literal["fmp_articles", "general", "press_releases", "stocks", "forex", "crypto"]

_WORLD_TOPIC_TO_FEED: dict[str, str] = {
    "general": "general",
    "fmp_articles": "fmp_articles",
    "press_releases": "press-releases",
    "stocks": "stocks",
    "forex": "forex",
    "crypto": "crypto",
}

_MATCH_FEEDS = frozenset({"company", "stocks", "press-releases", "forex", "crypto"})


class CompanyNewsItem(CompanyNewsData):
    """One company-news row (official CompanyNewsData + the CV provenance columns)."""

    source: str = Field(default="convexvalue", description="Data source.")
    publisher: str | None = Field(default=None)
    body: str | None = Field(default=None)
    images: str | None = Field(default=None)
    match: str | None = Field(default=None, description="How the row matched a company feed (symbol/market_feed).")


class WorldNewsItem(WorldNewsData):
    """One world-news row (official WorldNewsData + the CV provenance columns)."""

    source: str = Field(default="convexvalue", description="Data source.")
    publisher: str | None = Field(default=None)
    symbols: str | None = Field(default=None)
    match: str | None = Field(default=None, description="How the row matched (symbol/market_feed).")


def _newest_first(row: dict[str, Any]) -> float:
    moment = row.get("date")
    if not isinstance(moment, datetime):
        return float("inf")
    aware = to_utc(moment)
    return -aware.timestamp()


def _prepare_rows(feed: str, symbol: str | None, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep dated rows, sort newest first, stamp the match provenance."""
    kept = [row for row in rows if row.get("date") is not None]
    kept.sort(key=_newest_first)
    if feed in _MATCH_FEEDS:
        # A dated symbol read matched by the requested symbol; the
        # market-wide latest pages matched by the feed itself.
        match = "market_feed" if symbol is None else "symbol"
        for row in kept:
            row["match"] = match
    return kept


def _news_metadata(feed: str, query: Any, count: int) -> dict[str, Any]:
    return {"feed": feed, "page": query.page, "limit": query.limit, "returned": count}


def _unset_to_defaults(params: dict[str, Any]) -> dict[str, Any]:
    """Drop the None values the injected dataclass always carries.

    The router injects every field of the merged param model, unset optional
    fields as ``None``; the strict ``limit``/``page`` fields must fall back to
    their own defaults instead of rejecting ``None``.
    """
    return {key: value for key, value in params.items() if value is not None}


class CompanyNewsQueryParams(_StandardCompanyNewsQueryParams):
    """The official CompanyNews query; CV reads stock news or press releases (symbol optional)."""

    limit: int = Field(
        default=DEFAULT_NEWS_LIMIT,
        ge=1,
        le=MAX_NEWS_LIMIT,
        strict=True,
        description="Rows per page (FMP's single-page cap is 250).",
    )
    page: int = Field(
        default=0,
        ge=0,
        le=FMP_NEWS_MAX_PAGE,
        strict=True,
        description="Page number of the results. Use in combination with limit (official FMP cap: 100).",
    )
    press_release: bool = Field(
        default=False,
        description="When true, read FMP press releases (news/press-releases or news/press-releases-latest) "
        "instead of stock news.",
    )

    @field_validator("symbol", mode="before")
    @classmethod
    def blank_symbol_is_absent(cls, value: Any) -> Any:
        """The official ``symbols_validate`` before-validator (``v.upper() if v
        else None``) upper-cases a present symbol and reads a blank one as "no
        symbol" (the latest page), matching the official CompanyNews semantics
        where ``None`` selects the latest page. The strict str-only check runs
        first: a non-string (the CLI's typed bare token) is a parameter error
        with the pure-digit quoting hint — the official validator would crash
        it with a raw ``AttributeError``."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a ticker string, got "
                f"{type(value).__name__}: {value!r}. On the CLI, quote pure digits like "
                """--symbol '"123456"' (or pass it through --batch)"""
            )
        if not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_window(self) -> CompanyNewsQueryParams:
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            raise ValueError(f"start_date {self.start_date.isoformat()} is after end_date {self.end_date.isoformat()}")
        return self


class WorldNewsQueryParams(_StandardWorldNewsQueryParams):
    """The official WorldNews query; ``topic`` picks the FMP feed and optional ``symbol`` narrows pair/ticker feeds."""

    topic: WorldNewsTopic = Field(
        default="general",
        description="FMP news topic: general, fmp_articles, press_releases, stocks, forex, or crypto.",
    )
    symbol: str | None = Field(
        default=None,
        description="Optional ticker or pair (e.g. EURUSD, BTCUSD, AAPL) for dated feeds "
        "(forex, crypto, stocks, press_releases). Rejected for general and fmp_articles.",
    )
    limit: int = Field(
        default=DEFAULT_NEWS_LIMIT,
        ge=1,
        le=MAX_NEWS_LIMIT,
        strict=True,
        description="Rows per page (FMP's single-page cap is 250).",
    )
    page: int = Field(
        default=0,
        ge=0,
        le=FMP_NEWS_MAX_PAGE,
        strict=True,
        description="Page number of the results. Use in combination with limit (official FMP cap: 100).",
    )

    @field_validator("start_date", mode="before")
    @classmethod
    def start_date_validate(cls, v: Any) -> Any:
        """Override the standard model's auto-populating validator so omitted start_date stays None."""
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return v

    @field_validator("end_date", mode="before")
    @classmethod
    def end_date_validate(cls, v: Any) -> Any:
        """Override the standard model's auto-populating validator so omitted end_date stays None."""
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return v

    @field_validator("symbol", mode="before")
    @classmethod
    def normalize_symbol(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            text = value.strip().upper()
            if not text:
                raise ValueError("symbol must contain a ticker")
            return text
        return value

    @model_validator(mode="after")
    def validate_window(self) -> WorldNewsQueryParams:
        if self.topic in ("general", "fmp_articles") and self.symbol:
            raise ValueError(f"{self.topic} is a market feed and takes no symbol")
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            raise ValueError(f"start_date {self.start_date.isoformat()} is after end_date {self.end_date.isoformat()}")
        return self


def _company_feed(query: CompanyNewsQueryParams) -> str:
    return "press-releases" if query.press_release else "company"


def _world_feed(query: WorldNewsQueryParams) -> str:
    return _WORLD_TOPIC_TO_FEED[query.topic]


class CompanyNewsFetcher(Fetcher[CompanyNewsQueryParams, list[CompanyNewsItem]]):
    """Fetch company news or press releases through ConvexValue (the standard CompanyNews model)."""

    require_credentials = False
    item_type = CompanyNewsItem

    @staticmethod
    def transform_query(params: dict[str, Any]) -> CompanyNewsQueryParams:
        return CompanyNewsQueryParams(**_unset_to_defaults(dict(params)))

    @staticmethod
    async def aextract_data(
        query: CompanyNewsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        feed = _company_feed(query)
        symbol = to_fmp_symbol(query.symbol) if query.symbol else None
        resolved = "press-releases" if query.press_release else "stock"
        with command_scope(credentials):
            try:
                rows = await fetch_news_page(
                    symbol,
                    limit=query.limit,
                    page=query.page,
                    start=query.start_date,
                    end=query.end_date,
                    feed=resolved,
                )
            except MixedRows as exc:
                rows = exc.rows
        return _prepare_rows(feed, symbol, rows)

    @staticmethod
    def transform_data(
        query: CompanyNewsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[CompanyNewsItem]]:
        del kwargs
        records = [CompanyNewsItem.model_validate(row) for row in data]
        return AnnotatedResult(result=records, metadata=_news_metadata(_company_feed(query), query, len(records)))


class WorldNewsFetcher(Fetcher[WorldNewsQueryParams, list[WorldNewsItem]]):
    """Fetch FMP world/topic news feeds through ConvexValue (the standard WorldNews model)."""

    require_credentials = False
    item_type = WorldNewsItem

    @staticmethod
    def transform_query(params: dict[str, Any]) -> WorldNewsQueryParams:
        return WorldNewsQueryParams(**_unset_to_defaults(dict(params)))

    @staticmethod
    async def aextract_data(
        query: WorldNewsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        feed = _world_feed(query)
        symbol = to_fmp_symbol(query.symbol) if query.symbol else None
        with command_scope(credentials):
            try:
                if query.topic == "fmp_articles":
                    rows = await fetch_fmp_articles_page_dated(
                        limit=query.limit,
                        page=query.page,
                        start=query.start_date,
                        end=query.end_date,
                    )
                elif query.topic in ("general", "forex", "crypto"):
                    rows = await fetch_world_feed_page(
                        feed=query.topic,
                        symbols=symbol,
                        limit=query.limit,
                        page=query.page,
                        start=query.start_date,
                        end=query.end_date,
                    )
                else:
                    resolved = "stock" if query.topic == "stocks" else "press-releases"
                    rows = await fetch_news_page(
                        symbol,
                        limit=query.limit,
                        page=query.page,
                        start=query.start_date,
                        end=query.end_date,
                        feed=resolved,
                    )
            except MixedRows as exc:
                rows = exc.rows
        return _prepare_rows(feed, symbol, rows)

    @staticmethod
    def transform_data(
        query: WorldNewsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[WorldNewsItem]]:
        del kwargs
        records = [WorldNewsItem.model_validate(row) for row in data]
        return AnnotatedResult(result=records, metadata=_news_metadata(_world_feed(query), query, len(records)))


__all__ = [
    "CompanyNewsFetcher",
    "CompanyNewsItem",
    "CompanyNewsQueryParams",
    "WorldNewsFetcher",
    "WorldNewsItem",
    "WorldNewsQueryParams",
    "WorldNewsTopic",
]
