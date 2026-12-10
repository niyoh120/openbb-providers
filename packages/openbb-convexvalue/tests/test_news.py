"""News command: FMP feeds through CV, official openbb_fmp page+limit passthrough.

Every call sends exactly one upstream request; ``page``/``limit`` travel
verbatim; undated endpoints warn on dates like the official openbb_fmp
world_news fetcher; HTTP 200 error payloads stay failures; an empty page is
an empty success.
"""

from __future__ import annotations

import warnings

import pytest
from openbb_convexvalue.models.news import (
    CompanyNewsFetcher,
    ConvexvalueNewsArticlesFetcher,
    ConvexvalueNewsCryptoFetcher,
    ConvexvalueNewsForexFetcher,
    ConvexvalueNewsPressReleasesFetcher,
    WorldNewsFetcher,
)
from openbb_convexvalue.news_source import UNSUPPORTED_DATES_WARNING
from pydantic import ValidationError

from .conftest import json_response

ARTICLE = {
    "publishedDate": "2026-04-14 11:00:00",
    "title": "Common headline",
    "url": "https://example.invalid/a",
    "publisher": "Wire A",
    "symbol": "AAPL",
    "text": "summary",
}

LATER_ARTICLE = {
    "publishedDate": "2026-04-14 13:00:00",
    "title": "Later headline",
    "url": "https://example.invalid/b",
    "publisher": "Wire A",
    "symbol": "AAPL",
    "text": "summary",
}


def _page(*rows):
    return json_response(list(rows))


@pytest.mark.anyio
async def test_company_feed_passes_page_and_limit_through(wire):
    out_of_window = {**ARTICLE, "title": "Old", "publishedDate": "2026-04-01 11:00:00"}
    wire.add("/api/data/fmp/stable/news/stock", _page(out_of_window, ARTICLE))

    result = await CompanyNewsFetcher.fetch_data(
        {"symbol": "aapl", "start_date": "2026-04-14", "end_date": "2026-04-14", "limit": 5}
    )

    assert len(wire.requests) == 1  # one request per call
    request = wire.requests[0]
    assert request["path"] == "/api/data/fmp/stable/news/stock"
    assert request["body"] == {
        "symbols": "AAPL",
        # Dates pass through exactly as asked (no shift, no NY cover window).
        "from": "2026-04-14",
        "to": "2026-04-14",
        "page": 0,
        "limit": 5,
    }
    rows = result.result
    assert [row.title for row in rows] == ["Common headline", "Old"]  # newest first, window untouched
    assert rows[0].source == "convexvalue"
    assert rows[0].match == "symbol"
    metadata = result.metadata
    assert metadata == {"feed": "company", "page": 0, "limit": 5, "returned": 2}


@pytest.mark.anyio
async def test_explicit_page_travels_verbatim(wire):
    wire.add("/api/data/fmp/stable/news/stock", _page({**ARTICLE, "title": "Page 2 item"}))

    result = await CompanyNewsFetcher.fetch_data({"symbol": "AAPL", "page": 1, "limit": 1})

    assert wire.requests[0]["body"] == {"symbols": "AAPL", "page": 1, "limit": 1}
    assert result.metadata == {"feed": "company", "page": 1, "limit": 1, "returned": 1}


@pytest.mark.anyio
async def test_company_feed_without_symbol_reads_the_latest_page(wire):
    wire.add("/api/data/fmp/stable/news/stock-latest", _page(ARTICLE))

    result = await CompanyNewsFetcher.fetch_data({})

    assert wire.requests[0]["path"] == "/api/data/fmp/stable/news/stock-latest"
    assert wire.requests[0]["body"] == {"page": 0, "limit": 100}
    assert result.result[0].match == "market_feed"
    assert result.metadata["feed"] == "company"


@pytest.mark.anyio
async def test_world_snapshot_sends_no_dates(wire):
    wire.add("/api/data/fmp/stable/news/general-latest", _page(ARTICLE, LATER_ARTICLE))

    result = await WorldNewsFetcher.fetch_data({"limit": 1})

    assert wire.requests[0]["body"] == {"page": 0, "limit": 1}
    assert result.metadata["returned"] == 2  # the whole upstream page ships
    assert [row.title for row in result.result] == ["Later headline", "Common headline"]  # newest first


@pytest.mark.anyio
async def test_press_releases_symbol_feed(wire):
    wire.add("/api/data/fmp/stable/news/press-releases", _page(ARTICLE))

    result = await ConvexvalueNewsPressReleasesFetcher.fetch_data({"symbol": "AAPL"})

    assert wire.requests[0]["path"] == "/api/data/fmp/stable/news/press-releases"
    assert wire.requests[0]["body"]["symbols"] == "AAPL"
    assert result.result[0].match == "symbol"


@pytest.mark.anyio
async def test_forex_feed_uses_the_pair_when_given(wire):
    wire.add("/api/data/fmp/stable/news/forex", _page({**ARTICLE, "symbol": "EURUSD"}))

    result = await ConvexvalueNewsForexFetcher.fetch_data(
        {"symbol": "eurusd", "start_date": "2026-04-14", "end_date": "2026-04-14"}
    )

    assert wire.requests[0]["path"] == "/api/data/fmp/stable/news/forex"
    assert wire.requests[0]["body"]["symbols"] == "EURUSD"
    assert all(row.match == "symbol" for row in result.result)


@pytest.mark.anyio
async def test_forex_without_symbol_reads_the_latest_page_and_warns_on_dates(wire):
    wire.add("/api/data/fmp/stable/news/forex-latest", _page(ARTICLE))

    with pytest.warns(UserWarning, match="not supported for this endpoint"):
        result = await ConvexvalueNewsForexFetcher.fetch_data({"start_date": "2026-04-14", "end_date": "2026-04-14"})

    assert wire.requests[0]["path"] == "/api/data/fmp/stable/news/forex-latest"
    # The official openbb_fmp fetcher still sends from/to with the warning.
    assert wire.requests[0]["body"] == {"page": 0, "limit": 100, "from": "2026-04-14", "to": "2026-04-14"}
    assert result.result[0].match == "market_feed"


@pytest.mark.anyio
async def test_articles_warn_on_dates_and_send_page_limit_only(wire):
    wire.add(
        "/api/data/fmp/stable/fmp-articles",
        _page(
            {"date": "2026-04-14 11:00:00", "title": "Editorial", "link": "https://example.invalid/e", "site": "FMP"}
        ),
    )

    with pytest.warns(UserWarning, match="not supported for this endpoint"):
        result = await ConvexvalueNewsArticlesFetcher.fetch_data({"start_date": "2026-04-14", "end_date": "2026-04-14"})

    assert wire.requests[0]["path"] == "/api/data/fmp/stable/fmp-articles"
    assert wire.requests[0]["body"] == {"page": 0, "limit": 100}  # page/limit only
    assert [row.title for row in result.result] == ["Editorial"]
    assert result.result[0].source == "convexvalue"


@pytest.mark.anyio
async def test_articles_without_dates_send_no_warning(wire):
    wire.add(
        "/api/data/fmp/stable/fmp-articles",
        _page(
            {"date": "2026-04-14 11:00:00", "title": "Editorial", "link": "https://example.invalid/e", "site": "FMP"}
        ),
    )

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        result = await ConvexvalueNewsArticlesFetcher.fetch_data({})

    assert wire.requests[0]["body"] == {"page": 0, "limit": 100}
    assert result.result[0].title == "Editorial"


@pytest.mark.anyio
async def test_empty_page_is_an_empty_success(wire):
    wire.add("/api/data/fmp/stable/news/stock", _page())

    result = await CompanyNewsFetcher.fetch_data(
        {"symbol": "AAPL", "start_date": "2026-04-14", "end_date": "2026-04-14"}
    )

    assert result.result == []
    assert len(wire.requests) == 1
    assert result.metadata["returned"] == 0


@pytest.mark.anyio
async def test_page_bounds_are_validated_before_any_request(wire):
    with pytest.raises(ValidationError):
        CompanyNewsFetcher.transform_query({"limit": 0})
    with pytest.raises(ValidationError):
        CompanyNewsFetcher.transform_query({"limit": 251})
    with pytest.raises(ValidationError):
        CompanyNewsFetcher.transform_query({"page": -1})
    with pytest.raises(ValidationError):
        CompanyNewsFetcher.transform_query({"page": 101})
    with pytest.raises(ValidationError):
        CompanyNewsFetcher.transform_query({"page": 1.0})  # strict int
    with pytest.raises(ValidationError):
        CompanyNewsFetcher.transform_query({"limit": "50"})  # strict int
    assert wire.requests == []


def test_market_feed_rejects_a_symbol():
    with pytest.raises(ValidationError, match="takes no symbol"):
        ConvexvalueNewsArticlesFetcher.transform_query({"symbol": "AAPL"})


def test_blank_symbol_is_rejected_on_the_cv_only_commands():
    """The standard CompanyNews model treats a blank symbol as absent (official
    semantics); the CV-only commands keep the stricter rejection."""
    from openbb_convexvalue.models.news import ConvexvalueNewsPressReleasesFetcher

    assert CompanyNewsFetcher.transform_query({"symbol": "   "}).symbol is None
    with pytest.raises(ValidationError, match="must contain a ticker"):
        ConvexvalueNewsPressReleasesFetcher.transform_query({"symbol": "   "})


def test_reversed_window_is_rejected_before_any_request():
    with pytest.raises(ValidationError, match="is after"):
        CompanyNewsFetcher.transform_query({"symbol": "AAPL", "start_date": "2026-04-15", "end_date": "2026-04-14"})


@pytest.mark.anyio
async def test_429_stops_the_command_as_a_failure(wire):
    wire.add("/api/data/fmp/stable/news/stock", json_response({"error": "rate limited"}, status=429))

    with pytest.raises(Exception, match="429"):
        await CompanyNewsFetcher.fetch_data({"symbol": "AAPL"})

    assert len(wire.requests) == 1  # the fatal status stops the source


@pytest.mark.anyio
async def test_mixed_page_keeps_valid_rows(wire):
    wire.add("/api/data/fmp/stable/news/general-latest", _page(ARTICLE, {"title": "", "url": ""}))

    result = await WorldNewsFetcher.fetch_data({})

    assert [row.title for row in result.result] == ["Common headline"]
    assert result.metadata["returned"] == 1


def test_unsupported_dates_warning_text_matches_the_official_fetcher():
    assert UNSUPPORTED_DATES_WARNING == "start_date and end_date are not supported for this endpoint."


# --------------------------------------------------------------------------- #
# The feed is the command, never a flag (contract close-out).


def test_per_feed_query_params_expose_no_feed_field():
    """``feed`` stays out of ``model_fields``: no ``--feed`` on the CLI/REST/SDK signatures."""
    from openbb_convexvalue.models.news import (
        ConvexvalueNewsArticlesQueryParams,
        ConvexvalueNewsCryptoQueryParams,
        ConvexvalueNewsForexQueryParams,
        ConvexvalueNewsPressReleasesQueryParams,
    )

    for cls in (
        ConvexvalueNewsPressReleasesQueryParams,
        ConvexvalueNewsForexQueryParams,
        ConvexvalueNewsCryptoQueryParams,
        ConvexvalueNewsArticlesQueryParams,
    ):
        assert "feed" not in cls.model_fields, cls.__name__


def test_per_feed_commands_drive_their_own_feed():
    from openbb_convexvalue.models.news import (
        ConvexvalueNewsArticlesQueryParams,
        ConvexvalueNewsCryptoQueryParams,
        ConvexvalueNewsForexQueryParams,
        ConvexvalueNewsPressReleasesQueryParams,
    )

    assert ConvexvalueNewsPressReleasesQueryParams().feed == "press-releases"
    assert ConvexvalueNewsForexQueryParams().feed == "forex"
    assert ConvexvalueNewsCryptoQueryParams().feed == "crypto"
    assert ConvexvalueNewsArticlesQueryParams().feed == "articles"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("params_type", "path"),
    [
        ("ConvexvalueNewsPressReleasesQueryParams", "/api/data/fmp/stable/news/press-releases"),
        ("ConvexvalueNewsForexQueryParams", "/api/data/fmp/stable/news/forex"),
        ("ConvexvalueNewsCryptoQueryParams", "/api/data/fmp/stable/news/crypto"),
    ],
)
async def test_per_feed_commands_hit_their_own_endpoint_without_a_feed_flag(wire, params_type, path):
    """Symbol + dates + page/limit travel; no ``feed`` key in the model fields or the call."""
    import importlib

    params_module = importlib.import_module("openbb_convexvalue.models.news")
    params_type = getattr(params_module, params_type)
    wire.add(path, _page(ARTICLE))

    query = params_type(symbol="aapl", start_date="2026-04-14", end_date="2026-04-14", page=2, limit=7)
    assert "feed" not in type(query).model_fields

    from openbb_convexvalue.models.news import (
        ConvexvalueNewsArticlesFetcher,
        ConvexvalueNewsForexFetcher,
        ConvexvalueNewsPressReleasesFetcher,
    )

    fetcher = {
        "ConvexvalueNewsPressReleasesQueryParams": ConvexvalueNewsPressReleasesFetcher,
        "ConvexvalueNewsForexQueryParams": ConvexvalueNewsForexFetcher,
        "ConvexvalueNewsCryptoQueryParams": ConvexvalueNewsCryptoFetcher,
        "ConvexvalueNewsArticlesQueryParams": ConvexvalueNewsArticlesFetcher,
    }[params_type.__name__]

    result = await fetcher.fetch_data(query.model_dump(exclude={"feed"}))

    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert request["path"] == path
    assert request["body"]["symbols"] == "AAPL"
    assert request["body"]["page"] == 2 and request["body"]["limit"] == 7
    assert "feed" not in request["body"]
    assert result.result[0].source == "convexvalue"
    assert result.metadata["feed"] == path.rsplit("/", 1)[-1]


def test_articles_rejects_a_symbol():
    from openbb_convexvalue.models.news import ConvexvalueNewsArticlesQueryParams
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="takes no symbol"):
        ConvexvalueNewsArticlesQueryParams(symbol="AAPL")
