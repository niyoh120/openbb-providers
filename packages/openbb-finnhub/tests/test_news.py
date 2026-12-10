"""News commands: request shape, UTC window contract, market gate, paging, errors.

Two shared keys, one source: ``CompanyNews`` (``news.company``) reads the
company-news endpoint with a required US symbol; ``WorldNews``
(``news.general``) reads the general snapshot without a ``--feed`` argument —
the feed is the command. The per-fetcher contract (window default, match
stamp, metadata ``feed``) is asserted on both fetchers; the source-level
behaviors (redaction, UTC-day window, malformed pages) are covered through
the company fetcher and the general endpoint where they differ.
"""

from __future__ import annotations

import logging

import pytest
from openbb_finnhub.models.news import CompanyNewsFetcher, WorldNewsFetcher
from pydantic import ValidationError

from .conftest import json_response

ARTICLE = {
    "datetime": 1776169200,  # 2026-04-14 11:00:00 UTC
    "headline": "Common headline",
    "source": "Wire A",
    "summary": "A",
    "url": "https://example.invalid/a",
    "related": "AAPL",
    "image": "https://example.invalid/img",
}


@pytest.mark.anyio
async def test_company_feed_sends_symbol_and_window_and_tags_rows(wire):
    wire.add("/api/v1/company-news", json_response([ARTICLE]))

    result = await CompanyNewsFetcher.fetch_data(
        {"symbol": "aapl", "start_date": "2026-04-14", "end_date": "2026-04-14"}
    )

    assert [(request["path"], request["params"]) for request in wire.requests] == [
        ("/api/v1/company-news", {"symbol": "AAPL", "from": "2026-04-14", "to": "2026-04-14"})
    ]
    row = result.result[0]
    assert row.source == "finnhub"
    assert row.match == "symbol"
    assert row.publisher == "Wire A"
    assert row.symbols == "AAPL"
    metadata = result.metadata
    assert metadata["coverage"][0]["status"] == "complete"
    assert metadata["page"]["total"] == 1
    assert metadata["page"]["has_more"] is False
    assert metadata["feed"] == "company"


@pytest.mark.anyio
async def test_token_travels_in_the_header_never_in_the_url(wire):
    wire.add("/api/v1/company-news", json_response([ARTICLE]))

    await CompanyNewsFetcher.fetch_data({"symbol": "AAPL", "start_date": "2026-04-14", "end_date": "2026-04-14"})

    request = wire.requests[0]
    assert request["headers"]["x-finnhub-token"] == "test-api-key"
    assert "token" not in request["params"]


@pytest.mark.anyio
async def test_library_info_log_does_not_expose_the_token(wire, caplog):
    wire.add("/api/v1/company-news", json_response([ARTICLE]))

    with caplog.at_level(logging.INFO, logger="httpx"):
        await CompanyNewsFetcher.fetch_data({"symbol": "AAPL", "start_date": "2026-04-14", "end_date": "2026-04-14"})

    assert "test-api-key" not in caplog.text


@pytest.mark.anyio
async def test_company_feed_drops_rows_outside_the_utc_day_and_invalid_entries(wire):
    rows = [
        {"headline": "Apr14 open", "datetime": 1776124800, "related": "AAPL"},
        {"headline": "Apr15 UTC", "datetime": 1776211200, "related": "AAPL"},
        {"headline": "Apr13 from offset", "datetime": "2026-04-14T00:00:00+08:00", "related": "AAPL"},
        {"headline": "Apr14 from offset", "datetime": "2026-04-15T07:59:59+08:00", "related": "AAPL"},
        {"headline": "Apr14 close", "datetime": 1776211199, "related": "AAPL"},
        7,
        {"headline": "unknown time"},
        {"headline": "unrepresentable", "datetime": "9999-12-31T23:59:59-05:00"},
    ]
    wire.add("/api/v1/company-news", json_response(rows))

    result = await CompanyNewsFetcher.fetch_data(
        {"symbol": "AAPL", "start_date": "2026-04-14", "end_date": "2026-04-14"}
    )

    # Closed UTC-day window: 00:00Z and 23:59:59Z stay, the neighbouring days' rows and
    # malformed/unrepresentable entries are dropped without failing the page.
    assert sorted(row.title for row in result.result) == ["Apr14 close", "Apr14 from offset", "Apr14 open"]
    assert result.metadata["coverage"][0]["status"] == "complete"


@pytest.mark.anyio
async def test_company_feed_defaults_to_one_week_ending_today(wire):
    wire.add("/api/v1/company-news", json_response([ARTICLE]))

    await CompanyNewsFetcher.fetch_data({"symbol": "AAPL"})

    from datetime import timedelta

    from openbb_finnhub.window import utc_today

    params = wire.requests[0]["params"]
    today = utc_today()
    assert params["to"] == today.isoformat()
    assert params["from"] == (today - timedelta(days=6)).isoformat()


@pytest.mark.anyio
async def test_general_feed_without_dates_reads_the_snapshot_whole(wire):
    wire.add("/api/v1/news", json_response([ARTICLE]))

    result = await WorldNewsFetcher.fetch_data({"limit": 10})

    assert [(request["path"], request["params"]) for request in wire.requests] == [
        ("/api/v1/news", {"category": "general"})
    ]
    assert result.result[0].match == "market_feed"
    assert result.metadata["coverage"][0]["window"] == "snapshot"
    assert result.metadata["page"]["returned"] == 1
    assert result.metadata["feed"] == "general"


@pytest.mark.anyio
async def test_general_feed_dates_filter_the_snapshot_on_the_utc_day(wire):
    old = {**ARTICLE, "datetime": 1775046000, "headline": "Old"}  # 2026-04-01 11:00 UTC
    wire.add("/api/v1/news", json_response([old, ARTICLE]))

    result = await WorldNewsFetcher.fetch_data({"start_date": "2026-04-14", "end_date": "2026-04-14"})

    assert [row.title for row in result.result] == ["Common headline"]


@pytest.mark.anyio
async def test_offset_pages_without_a_new_upstream_request(wire):
    second = {**ARTICLE, "headline": "Second", "url": "https://example.invalid/b", "datetime": 1776160000}
    wire.add("/api/v1/company-news", json_response([ARTICLE, second]))

    first = await CompanyNewsFetcher.fetch_data(
        {"symbol": "AAPL", "limit": 1, "start_date": "2026-04-14", "end_date": "2026-04-14"}
    )
    page2 = await CompanyNewsFetcher.fetch_data(
        {
            "symbol": "AAPL",
            "limit": 1,
            "offset": 1,
            "start_date": "2026-04-08",
            "end_date": "2026-04-14",
        }
    )

    assert len(wire.requests) == 2  # one request per command invocation, never per page
    assert [row.title for row in first.result] == ["Common headline"]
    assert [row.title for row in page2.result] == ["Second"]
    assert page2.metadata["page"]["offset"] == 1
    assert page2.metadata["page"]["has_more"] is False


@pytest.mark.anyio
async def test_has_more_is_false_when_the_next_offset_would_be_refused(wire):
    wire.add(
        "/api/v1/company-news",
        json_response(
            [{**ARTICLE, "headline": f"row {index}", "datetime": 1776124800 + index} for index in range(502)]
        ),
    )

    last = await CompanyNewsFetcher.fetch_data(
        {
            "symbol": "AAPL",
            "start_date": "2026-04-14",
            "end_date": "2026-04-14",
            "offset": 500,
            "limit": 1,
        }
    )

    assert last.metadata["page"]["returned"] == 1
    assert last.metadata["page"]["total"] == 502
    # offset 501 is outside the validator's bound: the next page is not requestable.
    assert last.metadata["page"]["has_more"] is False


@pytest.mark.anyio
async def test_has_more_is_true_when_the_next_page_is_requestable(wire):
    wire.add(
        "/api/v1/company-news",
        json_response(
            [{**ARTICLE, "headline": f"row {index}", "datetime": 1776124800 + index} for index in range(502)]
        ),
    )

    first = await CompanyNewsFetcher.fetch_data(
        {"symbol": "AAPL", "start_date": "2026-04-14", "end_date": "2026-04-14", "limit": 100}
    )

    assert first.metadata["page"]["has_more"] is True


@pytest.mark.anyio
async def test_empty_answer_is_a_success_with_zero_rows(wire):
    wire.add("/api/v1/company-news", json_response([]))

    result = await CompanyNewsFetcher.fetch_data({"symbol": "AAPL"})

    assert result.result == []
    assert result.metadata["coverage"][0]["status"] == "complete"
    assert result.metadata["page"]["total"] == 0


@pytest.mark.anyio
async def test_business_object_is_a_failed_request_never_an_empty_page(wire):
    from openbb_finnhub.errors import FinnhubError

    wire.add("/api/v1/company-news", json_response({"error": "bad token"}))

    with pytest.raises(FinnhubError):
        await CompanyNewsFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_world_news_accepts_a_single_bound(wire):
    wire.add("/api/v1/news", json_response([ARTICLE]))

    only_start = await WorldNewsFetcher.fetch_data({"start_date": "2026-04-14"})
    only_end = await WorldNewsFetcher.fetch_data({"end_date": "2026-04-14"})

    assert [row.title for row in only_start.result] == ["Common headline"]
    assert [row.title for row in only_end.result] == ["Common headline"]


@pytest.mark.anyio
async def test_undecodable_payload_is_a_redacted_error(wire):
    import httpx
    from openbb_finnhub.errors import FinnhubError

    wire.add("/api/v1/news", httpx.Response(200, content=b"\xff\xfe\x00", headers={"Content-Type": "application/json"}))
    with pytest.raises(FinnhubError):
        await WorldNewsFetcher.fetch_data({})


@pytest.mark.anyio
async def test_all_bad_page_is_a_failed_request_never_an_empty_result(wire):
    from openbb_finnhub.errors import FinnhubError

    wire.add("/api/v1/company-news", json_response([7, {"headline": "unknown time"}]))

    with pytest.raises(FinnhubError, match="no usable article"):
        await CompanyNewsFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_429_fails_the_command_with_a_redacted_error(wire):
    from openbb_finnhub.errors import FinnhubHttpError

    wire.add("/api/v1/company-news", json_response({"error": "limit"}, status=429))

    with pytest.raises(FinnhubHttpError) as excinfo:
        await CompanyNewsFetcher.fetch_data({"symbol": "AAPL"})

    assert excinfo.value.status_code == 429 and excinfo.value.fatal
    assert "test-api-key" not in str(excinfo.value)


@pytest.mark.anyio
async def test_503_fails_the_command_without_the_fatal_flag(wire):
    from openbb_finnhub.errors import FinnhubHttpError

    wire.add("/api/v1/company-news", json_response("outage", status=503))

    with pytest.raises(FinnhubHttpError) as excinfo:
        await CompanyNewsFetcher.fetch_data({"symbol": "AAPL"})

    assert excinfo.value.status_code == 503 and excinfo.value.fatal is False


def test_company_feed_requires_a_symbol():
    with pytest.raises(ValidationError, match="Field required"):
        CompanyNewsFetcher.transform_query({})


def test_general_feed_rejects_a_symbol_without_echoing_it():
    password = "zk" + "q7m2df"  # assembled so no fixture substitution can weaken the assert
    token = "tok" + "-value"
    secret = f"https://dave:{password}@h.invalid/?token={token}"
    with pytest.raises(ValidationError) as excinfo:
        WorldNewsFetcher.transform_query({"symbol": secret})

    message = str(excinfo.value)
    assert "takes no symbol" in message
    for leaked in ("dave", password, "h.invalid", token):
        assert leaked not in message


def test_non_us_symbols_are_rejected_before_any_request():
    # HK: .HK on 1-6 digits, bare 5-digit codes, HK index aliases.
    hk = ("00700.HK", "700.HK", "5.HK", "000700.HK", "9988.HK", "00700", "HSI", "HSCEI", "HSTECH")
    # CN: SH/SS/XSHG/SZ/XSHE suffixes, bare 6 digits, and .BJ (北交所).
    cn = ("600519.SH", "600519.SS", "600519.XSHG", "000001.SZ", "600519", "000001", "830799.BJ")
    # Futures exchanges.
    futures = ("RB.SHFE", "GC.COMEX", "AU.SGE", "C-2605.DCE")
    for symbol in (*hk, *cn, *futures):
        with pytest.raises(ValidationError, match="supports US symbols only"):
            CompanyNewsFetcher.transform_query({"symbol": symbol})


def test_url_shaped_symbols_are_rejected():
    with pytest.raises(ValidationError, match="URL-shaped"):
        CompanyNewsFetcher.transform_query({"symbol": "https://bench:hunter2@h.invalid/?token=abc"})


def test_us_symbols_including_class_shares_are_accepted():
    for symbol in ("AAPL", "brk.b", "BRK-B", "RDS.A"):
        query = CompanyNewsFetcher.transform_query({"symbol": symbol})
        assert query.symbol == symbol.upper()


def test_non_string_symbols_are_rejected_before_any_request():
    """The CLI's literal_eval result and other non-strings fail at the parameter layer."""
    for rejected in (600519, 700, True, -1, None, ["AAPL"]):
        with pytest.raises(ValidationError):
            CompanyNewsFetcher.transform_query({"symbol": rejected})


def test_six_digit_code_with_unknown_suffix_passes_as_us():
    """``<6 digits>.<unknown suffix>`` reads as a US ticker per the old contract."""
    symbol = "607452" + "." + "ZZ" + "Z"
    query = CompanyNewsFetcher.transform_query({"symbol": symbol})
    assert query.symbol == symbol


def test_reversed_window_is_rejected_before_any_request():
    with pytest.raises(ValidationError, match="is after"):
        CompanyNewsFetcher.transform_query({"symbol": "AAPL", "start_date": "2026-04-15", "end_date": "2026-04-14"})


def test_limit_and_offset_are_bounded():
    """Out-of-range values raise the redacted parameter error before any request.

    The query fields keep the standard's optional ``| None`` shape (the CLI's
    merged field inherits the standard's ``None`` default), so ``strict=True``
    rejects booleans at validation and the bounds fire at the fetcher boundary.
    """
    import asyncio

    from openbb_finnhub import source as finnhub_source

    class _DisabledSource:
        enabled = False

    original = finnhub_source.get_source
    finnhub_source.get_source = lambda: _DisabledSource()
    try:
        # bool is an int subclass: strict validation rejects it at the query layer.
        with pytest.raises(ValidationError, match="Input should be a valid integer"):
            WorldNewsFetcher.transform_query({"limit": True})
        for params in ({"limit": 0}, {"offset": 501}):
            query = WorldNewsFetcher.transform_query(dict(params))
            with pytest.raises(Exception, match="must be an integer"):
                asyncio.run(WorldNewsFetcher.aextract_data(query, None))
    finally:
        finnhub_source.get_source = original


def test_redaction_covers_urls_in_the_middle_of_a_body():
    from openbb_finnhub.errors import redact_text

    text = (
        "first https://alice:pw-one@one.invalid/a?token=tok-one then "
        "HTTPS://bob:pw-two@two.invalid/b?q=private and https://three.invalid/c"
    )
    cleaned = redact_text(text)

    for secret in ("alice", "pw-one", "tok-one", "bob", "pw-two", "private"):
        assert secret not in cleaned
    assert "https://one.invalid/a" in cleaned
    assert "https://two.invalid/b" in cleaned
    assert "https://three.invalid/c" in cleaned


def test_redaction_covers_a_url_cut_short_by_the_snippet_limit():
    from openbb_finnhub.errors import redact_text

    cleaned = redact_text("x" * 41 + " https://carol:pw-cut@h.invalid/?q=private", limit=60)

    assert "carol" not in cleaned and "pw-cut" not in cleaned and "private" not in cleaned


def test_explicit_constructor_token_is_masked_in_messages():
    from openbb_finnhub.errors import redact_text
    from openbb_finnhub.source import FinnhubSource

    FinnhubSource(api_key="explicit-secret-token")

    assert "explicit-secret-token" not in redact_text("Denied credential explicit-secret-token")


def test_configured_values_are_validated_unstripped_and_never_echoed():
    """ctor and env entry points share the worker's predicates; values are used exactly as given."""
    from openbb_finnhub.source import FinnhubSource

    base_cases = [
        ("http://:@mock.invalid/api/v1", "is not a valid URL"),
        ("http://@mock.invalid/api/v1", "is not a valid URL"),
        ("http://mock.invalid/api/v1?", "is not a valid URL"),
        ("http://mock.invalid/api/v1#", "is not a valid URL"),
        ("http://mock.invalid:/api/v1", "is not a valid URL"),
        ("http://a..mock.invalid/api/v1", "is not a valid URL"),
        (" http://mock.invalid/api/v1", "is not a valid URL"),
        ("http://mock.invalid/api/v1\t", "is not a valid URL"),
        ("http://user:zkq7m2df@mock.invalid/api/v1", "is not a valid URL"),
        ("http://mock.invalid/api/v1?token=FAKE-SECRET", "query string or fragment"),
        ("ftp://mock.invalid/api/v1", "http(s) URL with a host"),
    ]
    invalid_text = "FINNHUB_API_BASE_URL is not a valid URL (expected http(s)://host[:port]/path)"
    for value, _expected in base_cases:
        source = FinnhubSource(api_key="key", base_url=value)
        # The worker's shared predicate answers one boolean; the message is one fixed sentence.
        assert source._config_error == invalid_text
        assert "mock.invalid" not in source._config_error
        assert "FAKE-SECRET" not in source._config_error
        assert "{{" not in source._config_error

    # A padded env value is not the configured URL: rejected like the ctor path.
    source = FinnhubSource(api_key="key", base_url="http://mock.invalid/api/v1\n")
    assert source._config_error is not None and "is not a valid URL" in source._config_error

    # A non-ASCII / control-character key names FINNHUB_API_KEY, never the value.
    for key in ("密钥\x7f", "ok\nkey", "  "):
        source = FinnhubSource(api_key=key)
        assert source._config_error is not None
        assert source._config_error.startswith("FINNHUB_API_KEY ")
        assert key not in source._config_error

    # Valid values pass and keep their exact path.
    good = FinnhubSource(api_key="key", base_url="http://mock.invalid/api/v1")
    assert good._config_error is None and good.base_url == "http://mock.invalid/api/v1"


@pytest.mark.anyio
async def test_invalid_base_url_fails_the_request_with_a_redacted_message():
    from openbb_finnhub.errors import FinnhubConfigError
    from openbb_finnhub.source import FinnhubSource

    source = FinnhubSource(api_key="key", base_url="http://mock.invalid:FAKE-SECRET/api/v1")

    with pytest.raises(FinnhubConfigError) as excinfo:
        await source.fetch_world_news()

    assert "FAKE-SECRET" not in str(excinfo.value)


@pytest.mark.anyio
async def test_protocol_error_message_and_chain_carry_no_secret():
    import httpx
    from openbb_finnhub.errors import FinnhubError
    from openbb_finnhub.source import FinnhubSource

    def explode(_request: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError("peer closed connection")

    source = FinnhubSource(api_key="explicit-secret-token", transport=httpx.MockTransport(explode))

    with pytest.raises(FinnhubError) as excinfo:
        await source.fetch_world_news()

    assert excinfo.value.__cause__ is None
    assert "explicit-secret-token" not in str(excinfo.value)
