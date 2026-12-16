"""News command: FMP feeds consolidated onto official CompanyNews and WorldNews.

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
    WorldNewsFetcher,
    WorldNewsQueryParams,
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

    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert request["path"] == "/api/data/fmp/stable/news/stock"
    assert request["body"] == {
        "symbols": "AAPL",
        "from": "2026-04-14",
        "to": "2026-04-14",
        "page": 0,
        "limit": 5,
    }
    rows = result.result
    assert [row.title for row in rows] == ["Common headline", "Old"]
    assert rows[0].source == "convexvalue"
    assert rows[0].match == "symbol"
    assert result.metadata == {"feed": "company", "page": 0, "limit": 5, "returned": 2}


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
async def test_company_press_release_with_and_without_symbol(wire):
    wire.add("/api/data/fmp/stable/news/press-releases", _page(ARTICLE))
    wire.add("/api/data/fmp/stable/news/press-releases-latest", _page(LATER_ARTICLE))

    by_symbol = await CompanyNewsFetcher.fetch_data({"symbol": "AAPL", "press_release": True})
    assert wire.requests[0]["path"] == "/api/data/fmp/stable/news/press-releases"
    assert wire.requests[0]["body"]["symbols"] == "AAPL"
    assert by_symbol.result[0].match == "symbol"
    assert by_symbol.metadata["feed"] == "press-releases"

    latest = await CompanyNewsFetcher.fetch_data({"press_release": True})
    assert wire.requests[1]["path"] == "/api/data/fmp/stable/news/press-releases-latest"
    assert latest.result[0].match == "market_feed"
    assert latest.metadata["feed"] == "press-releases"


@pytest.mark.anyio
async def test_world_snapshot_sends_no_dates(wire):
    wire.add("/api/data/fmp/stable/news/general-latest", _page(ARTICLE, LATER_ARTICLE))

    # The standard WorldNews model auto-populates a 2-week window when dates are
    # omitted; the CV override keeps them None so the undated latest page gets a
    # clean page/limit-only read with zero warnings.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        result = await WorldNewsFetcher.fetch_data({"limit": 1})

    assert wire.requests[0]["body"] == {"page": 0, "limit": 1}
    assert result.metadata == {"feed": "general", "page": 0, "limit": 1, "returned": 2}
    assert [row.title for row in result.result] == ["Later headline", "Common headline"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("topic", "symbol", "path", "expected_feed"),
    [
        ("forex", "eurusd", "/api/data/fmp/stable/news/forex", "forex"),
        ("crypto", "btcusd", "/api/data/fmp/stable/news/crypto", "crypto"),
        ("stocks", "aapl", "/api/data/fmp/stable/news/stock", "stocks"),
        ("press_releases", "aapl", "/api/data/fmp/stable/news/press-releases", "press-releases"),
    ],
)
async def test_world_topic_with_symbol_uses_dated_endpoint(wire, topic, symbol, path, expected_feed):
    wire.add(path, _page({**ARTICLE, "symbol": symbol.upper()}))

    result = await WorldNewsFetcher.fetch_data(
        {"topic": topic, "symbol": symbol, "start_date": "2026-04-14", "end_date": "2026-04-14", "page": 2, "limit": 7}
    )

    assert len(wire.requests) == 1
    assert wire.requests[0]["path"] == path
    assert wire.requests[0]["body"] == {
        "symbols": symbol.upper(),
        "from": "2026-04-14",
        "to": "2026-04-14",
        "page": 2,
        "limit": 7,
    }
    assert all(row.match == "symbol" for row in result.result)
    assert result.metadata == {"feed": expected_feed, "page": 2, "limit": 7, "returned": 1}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("topic", "path"),
    [
        ("forex", "/api/data/fmp/stable/news/forex-latest"),
        ("crypto", "/api/data/fmp/stable/news/crypto-latest"),
        ("stocks", "/api/data/fmp/stable/news/stock-latest"),
        ("press_releases", "/api/data/fmp/stable/news/press-releases-latest"),
    ],
)
async def test_world_topic_without_symbol_reads_latest_and_warns_on_dates(wire, topic, path):
    wire.add(path, _page(ARTICLE))

    with pytest.warns(UserWarning, match="not supported for this endpoint"):
        result = await WorldNewsFetcher.fetch_data(
            {"topic": topic, "start_date": "2026-04-14", "end_date": "2026-04-14"}
        )

    assert wire.requests[0]["path"] == path
    assert wire.requests[0]["body"] == {"page": 0, "limit": 100, "from": "2026-04-14", "to": "2026-04-14"}
    assert result.result[0].match == "market_feed"


@pytest.mark.anyio
async def test_world_fmp_articles_warns_on_dates_and_sends_page_limit_only(wire):
    wire.add(
        "/api/data/fmp/stable/fmp-articles",
        _page(
            {
                "date": "2026-04-14 11:00:00",
                "title": "Editorial",
                "link": "https://example.invalid/e",
                "site": "FMP",
                "content": "<p>Full body</p>",
            }
        ),
    )

    with pytest.warns(UserWarning, match="not supported for this endpoint"):
        result = await WorldNewsFetcher.fetch_data(
            {"topic": "fmp_articles", "start_date": "2026-04-14", "end_date": "2026-04-14"}
        )

    assert wire.requests[0]["path"] == "/api/data/fmp/stable/fmp-articles"
    assert wire.requests[0]["body"] == {"page": 0, "limit": 100}
    assert result.result[0].title == "Editorial"
    assert result.result[0].body == "<p>Full body</p>"
    assert result.result[0].source == "convexvalue"
    assert result.metadata["feed"] == "fmp_articles"


@pytest.mark.anyio
async def test_world_fmp_articles_without_dates_sends_no_warning(wire):
    wire.add(
        "/api/data/fmp/stable/fmp-articles",
        _page(
            {"date": "2026-04-14 11:00:00", "title": "Editorial", "link": "https://example.invalid/e", "site": "FMP"}
        ),
    )

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        result = await WorldNewsFetcher.fetch_data({"topic": "fmp_articles"})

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
        CompanyNewsFetcher.transform_query({"page": 1.0})
    with pytest.raises(ValidationError):
        CompanyNewsFetcher.transform_query({"limit": "50"})
    assert wire.requests == []


def test_world_market_topics_reject_symbol():
    with pytest.raises(ValidationError, match="takes no symbol"):
        WorldNewsFetcher.transform_query({"topic": "general", "symbol": "AAPL"})
    with pytest.raises(ValidationError, match="takes no symbol"):
        WorldNewsFetcher.transform_query({"topic": "fmp_articles", "symbol": "AAPL"})


def test_world_news_query_keeps_unset_dates_none_and_rejects_blank_symbol():
    params = WorldNewsQueryParams(start_date=None, end_date=None)
    assert params.start_date is None
    assert params.end_date is None
    assert CompanyNewsFetcher.transform_query({"symbol": "   "}).symbol is None
    with pytest.raises(ValidationError, match="must contain a ticker"):
        WorldNewsFetcher.transform_query({"topic": "forex", "symbol": "   "})


def test_reversed_window_is_rejected_before_any_request():
    with pytest.raises(ValidationError, match="is after"):
        CompanyNewsFetcher.transform_query({"symbol": "AAPL", "start_date": "2026-04-15", "end_date": "2026-04-14"})
    with pytest.raises(ValidationError, match="is after"):
        WorldNewsFetcher.transform_query(
            {"topic": "forex", "symbol": "EURUSD", "start_date": "2026-04-15", "end_date": "2026-04-14"}
        )


@pytest.mark.anyio
async def test_429_stops_the_command_as_a_failure(wire):
    wire.add("/api/data/fmp/stable/news/stock", json_response({"error": "rate limited"}, status=429))

    with pytest.raises(Exception, match="429"):
        await CompanyNewsFetcher.fetch_data({"symbol": "AAPL"})

    assert len(wire.requests) == 1


@pytest.mark.anyio
async def test_mixed_page_keeps_valid_rows(wire):
    wire.add("/api/data/fmp/stable/news/general-latest", _page(ARTICLE, {"title": "", "url": ""}))

    result = await WorldNewsFetcher.fetch_data({})

    assert [row.title for row in result.result] == ["Common headline"]
    assert result.metadata["returned"] == 1


def test_unsupported_dates_warning_text_matches_the_official_fetcher():
    assert UNSUPPORTED_DATES_WARNING == "start_date and end_date are not supported for this endpoint."


def test_company_news_symbol_rejects_int_bool_with_zero_requests(wire):
    """The standard model's ``symbols_validate`` calls ``v.upper()`` and would
    crash the CLI's typed bare token with a raw AttributeError; the strict
    str-only validator turns it into a clean parameter error instead."""
    from openbb_convexvalue.models.news import CompanyNewsFetcher as _CompanyNewsFetcher

    for bad in (1067983, 5, True, False):
        with pytest.raises(ValidationError, match="quote pure digits"):
            _CompanyNewsFetcher.transform_query({"symbol": bad})
    assert wire.requests == []
