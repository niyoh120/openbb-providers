"""FMP news through ConvexValue, official openbb_fmp paging.

This is the FMP news library the CV proxy exposes, read as a *single source*:
no other source is consulted, no cross-source de-duplication happens, and
every row is stamped ``source="convexvalue"``. The paging contract is the
official openbb_fmp one — every call sends **one** upstream request whose
``page``/``limit`` are passed through verbatim and the returned page is what
the command answers:

Shared standard models (public commands, ``--provider convexvalue``):

- ``CompanyNews`` — a symbol feed: company news (``news/stock``) by default;
  press releases through the dedicated query variant.
- ``WorldNews`` — a market feed: the ``general`` latest page by default.

CV-only query variants (``convexvalue.news.<command>``) pick the other feeds:
``press_releases`` / ``forex`` / ``crypto`` (each reads the dated feed with a
symbol, its latest page without) and ``articles`` (FMP's editorial articles,
page/limit only). No command asks the user for a ``--feed``: the feed is the
command itself.

``start_date``/``end_date`` pass through as ``from``/``to`` on dated feeds;
on the undated endpoints (latest pages, ``articles``) the official
openbb_fmp fetchers warn ``start_date and end_date are not supported for
this endpoint.`` and keep the request moving. Rows come back sorted newest
first; the metadata is ``{feed, page, limit, returned}``.
"""

from __future__ import annotations

from datetime import date, datetime
from types import new_class
from typing import Any, ClassVar, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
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

MARKET_FEEDS = ("general", "forex", "crypto")


class _CvNewsQueryParams(QueryParams):
    """Shared fields of the CV-only news queries; ``feed`` is the command itself.

    ``feed`` is a plain ``ClassVar[str]`` (declared via annotation only): the
    four per-feed query classes carry it as a class attribute that drives the
    endpoint selection and the metadata — it stays out of ``model_fields``,
    so the CLI, REST OpenAPI and SDK signatures expose no ``--feed`` flag on
    those commands.
    """

    feed: ClassVar[str]
    symbol: str | None = Field(
        default=None, description="Ticker for company/press feeds; optional pair for forex/crypto."
    )
    start_date: date | None = Field(default=None, description="Window start (UTC day, inclusive).")
    end_date: date | None = Field(default=None, description="Window end (UTC day, inclusive).")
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

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip().upper()
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text

    @model_validator(mode="after")
    def validate_query(self) -> _CvNewsQueryParams:
        if self.feed in ("general", "articles") and self.symbol:
            raise ValueError(f"{self.feed} is a market feed and takes no symbol")
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            raise ValueError(f"start_date {self.start_date.isoformat()} is after end_date {self.end_date.isoformat()}")
        return self


class ConvexvalueNewsItem(Data):
    """One news article (CV-only command shape: carries the match provenance)."""

    date: datetime = Field(description="Publication instant (UTC).")
    title: str = Field(description="Headline.")
    source: str = Field(default="convexvalue", description="Data source.")
    publisher: str | None = Field(default=None)
    author: str | None = Field(default=None)
    excerpt: str | None = Field(default=None)
    body: str | None = Field(default=None)
    images: str | None = Field(default=None)
    url: str | None = Field(default=None)
    symbols: str | None = Field(default=None)
    match: str | None = Field(default=None, description="How the row matched a company feed (symbol/market_feed).")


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


async def _fetch_page(query: Any) -> tuple[str, list[dict[str, Any]]]:
    """The one upstream request of this call (official openbb_fmp endpoint selection).

    Returns ``(feed, rows)``: the feed that was actually read (the company
    default ``stock`` for the standard CompanyNews model).
    """
    symbol = getattr(query, "symbol", None)
    symbol = to_fmp_symbol(symbol) if symbol else None
    feed = getattr(query, "feed", "company")
    try:
        if feed == "articles":
            return feed, await fetch_fmp_articles_page_dated(
                limit=query.limit, page=query.page, start=query.start_date, end=query.end_date
            )
        if feed in MARKET_FEEDS:
            return feed, await fetch_world_feed_page(
                feed=feed,
                symbols=symbol,
                limit=query.limit,
                page=query.page,
                start=query.start_date,
                end=query.end_date,
            )
        resolved = "stock" if feed == "company" else feed
        return feed, await fetch_news_page(
            symbol,
            limit=query.limit,
            page=query.page,
            start=query.start_date,
            end=query.end_date,
            feed=resolved,
        )
    except MixedRows as exc:
        # A mixed page is a valid answer: keep its good rows (the malformed
        # ones are reported by the error's own message on a strict read).
        return feed, exc.rows


def _newest_first(row: dict[str, Any]) -> float:
    moment = row.get("date")
    if not isinstance(moment, datetime):
        return float("inf")
    aware = to_utc(moment)
    return -aware.timestamp()


def _prepare_rows(query: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep dated rows, sort newest first, stamp the match provenance."""
    kept = [row for row in rows if row.get("date") is not None]
    kept.sort(key=_newest_first)
    feed = getattr(query, "feed", "company")
    if feed in ("company", "press-releases", "forex", "crypto"):
        # A dated symbol read matched by the requested symbol; the
        # market-wide latest pages matched by the feed itself.
        match = "market_feed" if getattr(query, "symbol", None) is None else "symbol"
        for row in kept:
            row["match"] = match
    return kept


def _news_metadata(query: Any, count: int) -> dict[str, Any]:
    return {"feed": getattr(query, "feed", "company"), "page": query.page, "limit": query.limit, "returned": count}


def _unset_to_defaults(params: dict[str, Any]) -> dict[str, Any]:
    """Drop the None values the injected dataclass always carries.

    The router injects every field of the merged param model, unset optional
    fields as ``None``; the strict ``limit``/``page`` fields must fall back to
    their own defaults instead of rejecting ``None``.
    """
    return {key: value for key, value in params.items() if value is not None}


class CompanyNewsQueryParams(_StandardCompanyNewsQueryParams):
    """The official CompanyNews query; CV reads the stock feed (symbol optional)."""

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

    @field_validator("symbol", mode="before")
    @classmethod
    def blank_symbol_is_absent(cls, value: Any) -> Any:
        """The official before-validator upper-cases a present symbol; a blank
        one means "no symbol" (the latest page), matching the official
        CompanyNews semantics where ``None`` selects the latest page.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_window(self) -> CompanyNewsQueryParams:
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            raise ValueError(f"start_date {self.start_date.isoformat()} is after end_date {self.end_date.isoformat()}")
        return self


class WorldNewsQueryParams(_StandardWorldNewsQueryParams):
    """The official WorldNews query; CV reads the general latest page."""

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

    @model_validator(mode="after")
    def validate_window(self) -> WorldNewsQueryParams:
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            raise ValueError(f"start_date {self.start_date.isoformat()} is after end_date {self.end_date.isoformat()}")
        return self


class CompanyNewsFetcher(Fetcher[CompanyNewsQueryParams, list[CompanyNewsItem]]):
    """Fetch company news through ConvexValue (the standard CompanyNews model)."""

    require_credentials = False
    item_type = CompanyNewsItem

    @staticmethod
    def transform_query(params: dict[str, Any]) -> CompanyNewsQueryParams:
        merged = _unset_to_defaults(dict(params))
        merged.setdefault("feed", "company")
        return CompanyNewsQueryParams(**merged)

    @staticmethod
    async def aextract_data(
        query: CompanyNewsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            feed, rows = await _fetch_page(query)
        if "feed" in type(query).model_fields:  # explicit-feed form; ClassVar forms are fixed
            query.feed = feed
        return _prepare_rows(query, rows)

    @staticmethod
    def transform_data(
        query: CompanyNewsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[CompanyNewsItem]]:
        del kwargs
        records = [CompanyNewsItem.model_validate(row) for row in data]
        return AnnotatedResult(result=records, metadata=_news_metadata(query, len(records)))


class WorldNewsFetcher(Fetcher[WorldNewsQueryParams, list[WorldNewsItem]]):
    """Fetch the general news feed through ConvexValue (the standard WorldNews model)."""

    require_credentials = False
    item_type = WorldNewsItem

    @staticmethod
    def transform_query(params: dict[str, Any]) -> WorldNewsQueryParams:
        merged = _unset_to_defaults(dict(params))
        merged.setdefault("feed", "general")
        return WorldNewsQueryParams(**merged)

    @staticmethod
    async def aextract_data(
        query: WorldNewsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            feed, rows = await _fetch_page(query)
        if "feed" in type(query).model_fields:  # explicit-feed form; ClassVar forms are fixed
            query.feed = feed
        return _prepare_rows(query, rows)

    @staticmethod
    def transform_data(
        query: WorldNewsQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[WorldNewsItem]]:
        del kwargs
        records = [WorldNewsItem.model_validate(row) for row in data]
        return AnnotatedResult(result=records, metadata=_news_metadata(query, len(records)))


def _feed_variant(name: str, feed: Literal["press-releases", "forex", "crypto", "articles"]) -> type:
    """One CV-only query class per news feed (the feed is the command).

    ``feed`` rides as a ``ClassVar`` from :class:`_CvNewsQueryParams`: it
    stays out of ``model_fields``, so the merged route parameters (CLI,
    REST OpenAPI, SDK) never carry a ``--feed`` flag.
    """

    namespace: dict[str, Any] = {
        "__doc__": f"CV-only news query: the {feed} feed through the ConvexValue proxy.",
        "__module__": __name__,
        "feed": feed,
    }

    return type(name, (_CvNewsQueryParams,), namespace)


ConvexvalueNewsPressReleasesQueryParams = _feed_variant("ConvexvalueNewsPressReleasesQueryParams", "press-releases")
ConvexvalueNewsForexQueryParams = _feed_variant("ConvexvalueNewsForexQueryParams", "forex")
ConvexvalueNewsCryptoQueryParams = _feed_variant("ConvexvalueNewsCryptoQueryParams", "crypto")
ConvexvalueNewsArticlesQueryParams = _feed_variant("ConvexvalueNewsArticlesQueryParams", "articles")


class _FeedVariantFetcher(Fetcher[Any, Any]):
    """Shared fetch logic for the feed-variant news commands."""

    require_credentials = False
    item_type = ConvexvalueNewsItem

    query_params_type: Any = None
    feed: str = ""

    @classmethod
    def transform_query(cls, params: dict[str, Any]) -> Any:
        return cls.query_params_type(**_unset_to_defaults(dict(params)))

    @classmethod
    async def aextract_data(
        cls,
        query: Any,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        with command_scope(credentials):
            feed, rows = await _fetch_page(query)
        if "feed" in type(query).model_fields:  # explicit-feed form; ClassVar forms are fixed
            query.feed = feed
        return _prepare_rows(query, rows)

    @classmethod
    def transform_data(cls, query: Any, data: list[dict[str, Any]], **kwargs: Any) -> AnnotatedResult:
        del kwargs
        records = [cls.item_type.model_validate(row) for row in data]
        return AnnotatedResult(result=records, metadata=_news_metadata(query, len(records)))


def _feed_fetcher(name: str, params_type: type, feed: str) -> type:
    """One fetcher class per feed with the exact Fetcher type arguments.

    ``RegistryMap`` reads ``Fetcher[Q, R]`` from ``__orig_bases__``; the
    concrete class must carry its own parameterized base so the query/data
    models resolve. ``types.new_class`` resolves the generic base at class
    creation (plain ``type()`` cannot).
    """

    namespace = {
        "__module__": __name__,
        "require_credentials": False,
        "item_type": ConvexvalueNewsItem,
        "query_params_type": params_type,
        "feed": feed,
        "transform_query": classmethod(_FeedVariantFetcher.transform_query.__func__),
        "aextract_data": classmethod(_FeedVariantFetcher.aextract_data.__func__),
        "transform_data": classmethod(_FeedVariantFetcher.transform_data.__func__),
    }
    return new_class(
        name,
        (Fetcher[params_type, list[ConvexvalueNewsItem]],),  # type: ignore[valid-type]
        {},
        lambda ns: ns.update(namespace) or ns,
    )


ConvexvalueNewsPressReleasesFetcher = _feed_fetcher(
    "ConvexvalueNewsPressReleasesFetcher", ConvexvalueNewsPressReleasesQueryParams, "press-releases"
)
ConvexvalueNewsForexFetcher = _feed_fetcher("ConvexvalueNewsForexFetcher", ConvexvalueNewsForexQueryParams, "forex")
ConvexvalueNewsCryptoFetcher = _feed_fetcher("ConvexvalueNewsCryptoFetcher", ConvexvalueNewsCryptoQueryParams, "crypto")
ConvexvalueNewsArticlesFetcher = _feed_fetcher(
    "ConvexvalueNewsArticlesFetcher", ConvexvalueNewsArticlesQueryParams, "articles"
)


__all__ = [
    "CompanyNewsFetcher",
    "CompanyNewsItem",
    "CompanyNewsQueryParams",
    "ConvexvalueNewsArticlesFetcher",
    "ConvexvalueNewsArticlesQueryParams",
    "ConvexvalueNewsCryptoFetcher",
    "ConvexvalueNewsCryptoQueryParams",
    "ConvexvalueNewsForexFetcher",
    "ConvexvalueNewsForexQueryParams",
    "ConvexvalueNewsItem",
    "ConvexvalueNewsPressReleasesFetcher",
    "ConvexvalueNewsPressReleasesQueryParams",
    "WorldNewsFetcher",
    "WorldNewsItem",
    "WorldNewsQueryParams",
]
