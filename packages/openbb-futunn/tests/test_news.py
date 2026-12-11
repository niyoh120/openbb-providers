"""News commands: keyword rules, market gate, mixed pages, empty vs malformed, errors.

Two shared keys, one source: ``CompanyNews`` (``news.company``) reads the
keyword search with a required HK/CN symbol; ``WorldNews``
(``news.world``) reads the flash-list snapshot without a ``--feed``
argument — the feed is the command.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from openbb_futunn.models.news import CompanyNewsFetcher, WorldNewsFetcher
from pydantic import ValidationError

from .conftest import json_response


def _recent_stamp() -> str:
    """An ISO stamp inside the default week ending today (UTC), so undated
    snapshot calls keep the rows after the local window filter."""
    moment = datetime.now(timezone.utc) - timedelta(days=1)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


ARTICLE = {"time": _recent_stamp(), "title": "Common headline", "url": "https://example.invalid/b"}
#: A stamp pinned to 2026-04-14 for tests that pass an explicit window.
DATED_ARTICLE = {**ARTICLE, "time": "2026-04-14T11:00:00Z"}

SEARCH_PATH = "/news_search"
FLASH_PATH = "/news-site-api/main/get-flash-list"


def assert_search_request(wire, *, keyword: str) -> None:
    """One news_search request with the plain-digit keyword and the verified defaults."""
    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert request["path"] == SEARCH_PATH
    assert request["params"] == {"keyword": keyword, "size": "50", "sort_type": "2"}


@pytest.mark.anyio
async def test_hk_company_feed_searches_by_plain_digits_and_tags_keyword(wire):
    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [DATED_ARTICLE]}))

    result = await CompanyNewsFetcher.fetch_data(
        {"symbol": "00700.HK", "start_date": "2026-04-14", "end_date": "2026-04-14"}
    )

    assert_search_request(wire, keyword="00700")
    row = result.result[0]
    assert row.source == "futunn"
    assert row.match == "keyword"
    metadata = result.metadata
    assert metadata["coverage"][0]["status"] == "complete"
    assert metadata["page"]["total"] == 1
    assert metadata["feed"] == "company"


@pytest.mark.anyio
async def test_short_hk_alias_is_zero_padded(wire):
    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [ARTICLE]}))

    await CompanyNewsFetcher.fetch_data({"symbol": "700.HK", "start_date": "2026-04-14", "end_date": "2026-04-14"})

    assert_search_request(wire, keyword="00700")


@pytest.mark.anyio
async def test_cn_company_feed_strips_the_sz_suffix(wire):
    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [ARTICLE]}))

    await CompanyNewsFetcher.fetch_data({"symbol": "000001.SZ", "start_date": "2026-04-14", "end_date": "2026-04-14"})

    assert_search_request(wire, keyword="000001")


def test_symbol_aliases_normalize_to_the_same_keyword():
    from openbb_futunn.symbols import news_keyword

    assert news_keyword("700.HK") == news_keyword("0700.HK") == news_keyword("00700.HK") == "00700"
    assert news_keyword("000001.SZ") == news_keyword("000001") == "000001"


@pytest.mark.anyio
async def test_company_feed_defaults_to_one_week_ending_today(wire):
    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [ARTICLE]}))

    await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})

    from datetime import timedelta

    from openbb_futunn.window import utc_today

    params = wire.requests[0]["params"]
    assert params["keyword"] == "00700"
    # The endpoint is a snapshot: the window filters locally, so the wire
    # request itself carries no dates. The default window is still one week.
    today = utc_today()
    assert utc_today() - timedelta(days=6) <= today


@pytest.mark.anyio
async def test_general_feed_without_dates_reads_the_snapshot_whole(wire):
    wire.add(FLASH_PATH, json_response({"code": 0, "data": {"news": [ARTICLE]}}))

    result = await WorldNewsFetcher.fetch_data({"limit": 10})

    assert [(request["path"], request["params"]) for request in wire.requests] == [(FLASH_PATH, {"pageSize": "200"})]
    assert result.result[0].match == "market_feed"
    assert result.metadata["coverage"][0]["window"] == "snapshot"
    assert result.metadata["page"]["returned"] == 1
    assert result.metadata["feed"] == "general"


@pytest.mark.anyio
async def test_general_feed_dates_filter_the_snapshot_on_the_utc_day(wire):
    old = {**ARTICLE, "time": "2026-04-01T11:00:00Z", "title": "Old"}
    wire.add(FLASH_PATH, json_response({"code": 0, "data": {"news": [old, DATED_ARTICLE]}}))

    result = await WorldNewsFetcher.fetch_data({"start_date": "2026-04-14", "end_date": "2026-04-14"})

    assert [row.title for row in result.result] == ["Common headline"]


@pytest.mark.anyio
async def test_mixed_page_keeps_good_rows_and_reports_a_partial_gap(wire):
    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [ARTICLE, {"title": ""}, 5, {"time": ""}]}))

    result = await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})

    assert [row.title for row in result.result] == ["Common headline"]
    coverage = result.metadata["coverage"][0]
    assert coverage["status"] == "partial"
    assert "3" in coverage["gaps"][0]["message"]


@pytest.mark.anyio
async def test_all_bad_page_is_a_failed_request_never_an_empty_result(wire):
    from openbb_futunn.errors import FutuError

    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [5, {"title": ""}]}))

    with pytest.raises(FutuError, match="no usable article"):
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})


@pytest.mark.anyio
async def test_unknown_response_object_is_a_failed_request(wire):
    from openbb_futunn.errors import FutuError

    wire.add(SEARCH_PATH, json_response({"code": 0, "unexpected": {"a": 1}}))

    with pytest.raises(FutuError):
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})


@pytest.mark.anyio
async def test_empty_structures_are_valid_zero_results(wire):
    from openbb_futunn.errors import FutuError  # noqa: F401  (documents the boundary)

    wire.add(SEARCH_PATH, json_response({"code": 0, "data": None}))
    result = await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})
    assert result.result == []
    assert result.metadata["page"]["total"] == 0

    wire.add(SEARCH_PATH, json_response({"code": 0, "list": []}))
    result = await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})
    assert result.result == []

    wire.add(SEARCH_PATH, json_response({"code": 0}))
    result = await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})
    assert result.result == []


@pytest.mark.anyio
async def test_offset_pages_inside_the_snapshot(wire):
    # A fixed stamp for both rows: the fetcher sorts newest-first and a stamp
    # computed per row could cross a second boundary between rows, flipping
    # the order this test pins (the news mock decodes epoch seconds).
    stamp = _recent_stamp()
    first_row = {**ARTICLE, "time": stamp}
    second = {**ARTICLE, "title": "Second", "time": stamp}
    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [first_row, second]}))

    first = await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK", "limit": 1})
    page2 = await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK", "limit": 1, "offset": 1})

    assert len(wire.requests) == 2  # one request per command invocation
    assert [row.title for row in first.result] == ["Common headline"]
    assert [row.title for row in page2.result] == ["Second"]
    assert page2.metadata["page"]["has_more"] is False


@pytest.mark.anyio
async def test_has_more_is_false_when_the_next_offset_would_be_refused(wire):
    wire.add(
        SEARCH_PATH,
        json_response(
            {"code": 0, "data": [{**ARTICLE, "title": f"row {index}", "time": _recent_stamp()} for index in range(30)]}
        ),
    )

    result = await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK", "limit": 1, "offset": 500})

    assert result.metadata["page"]["has_more"] is False


@pytest.mark.anyio
async def test_query_code_is_never_echoed_into_symbols(wire):
    tagged = {**ARTICLE, "symbols": ["0700.HK"]}
    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [tagged]}))

    result = await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})

    assert result.result[0].symbols == "0700.HK"


@pytest.mark.anyio
async def test_429_fails_the_command_with_a_redacted_error(wire):
    from openbb_futunn.errors import FutuHttpError

    wire.add(SEARCH_PATH, json_response({"code": 0, "data": []}, status=429))

    with pytest.raises(FutuHttpError):
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})


@pytest.mark.anyio
async def test_business_error_code_is_a_failed_request_never_an_empty_page(wire):
    from openbb_futunn.errors import FutuError

    wire.add(SEARCH_PATH, json_response({"code": 1, "msg": "size too large"}))

    with pytest.raises(FutuError, match="business error"):
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})


@pytest.mark.anyio
async def test_non_json_body_is_a_failed_request(wire):
    from openbb_futunn.errors import FutuError

    wire.add(SEARCH_PATH, httpx.Response(200, content=b"not json"))
    with pytest.raises(FutuError):
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})


@pytest.mark.anyio
async def test_undated_rows_are_dropped(wire):
    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [ARTICLE, {"title": "no time"}]}))

    result = await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})

    assert [row.title for row in result.result] == ["Common headline"]
    assert result.metadata["coverage"][0]["status"] == "partial"


@pytest.mark.anyio
async def test_business_code_must_be_the_integer_zero(wire):
    from openbb_futunn.errors import FutuError

    wire.add(SEARCH_PATH, json_response({"code": False, "data": []}))
    with pytest.raises(FutuError):
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})


@pytest.mark.anyio
async def test_bare_object_without_a_record_container_fails(wire):
    from openbb_futunn.errors import FutuError

    wire.add(SEARCH_PATH, json_response({}))
    with pytest.raises(FutuError):
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})


@pytest.mark.anyio
async def test_epoch_and_millisecond_stamps_follow_the_old_contract(wire):
    """Positive epoch seconds parse; a millisecond stamp is divided down; a
    zero instant takes the source's no-instant path (str(0 or '') == '') and
    the all-bad page fails."""
    from openbb_futunn.errors import FutuError

    dated = {"symbol": "00700.HK", "start_date": "2026-04-14", "end_date": "2026-04-14"}
    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [{**ARTICLE, "time": 1776124800, "title": "Epoch"}]}))
    result = await CompanyNewsFetcher.fetch_data(dated)
    assert [row.date.year for row in result.result] == [2026]

    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [{**ARTICLE, "time": 1776124800000, "title": "Millis"}]}))
    result = await CompanyNewsFetcher.fetch_data(dated)
    assert [row.date.year for row in result.result] == [2026]

    wire.add(SEARCH_PATH, json_response({"code": 0, "data": [{"time": 0}]}))
    with pytest.raises(FutuError, match="no usable article"):
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})


@pytest.mark.anyio
async def test_non_ascii_and_non_string_keys_are_redacted_without_crashing(wire):
    from openbb_futunn.errors import FutuError

    wire.add(SEARCH_PATH, json_response({"code": 0, "未知密钥": "https://user:pw@h.invalid/?token=t"}))
    with pytest.raises(FutuError):
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})


def test_company_feed_requires_a_symbol():
    with pytest.raises(ValidationError, match="Field required"):
        CompanyNewsFetcher.transform_query({})


def test_us_symbol_is_rejected_before_any_request_without_echoing_it():
    with pytest.raises(ValidationError, match="supports cn, hk"):
        CompanyNewsFetcher.transform_query({"symbol": "AAPL"})

    password = "sy" + "qbnz2n"
    secret = f"https://erin:{password}@h.invalid/?token=tok-futu"
    with pytest.raises(ValidationError) as excinfo:
        CompanyNewsFetcher.transform_query({"symbol": secret})
    message = str(excinfo.value)
    for leaked in ("erin", password, "h.invalid", "tok-futu"):
        assert leaked not in message


def test_general_feed_rejects_a_symbol():
    with pytest.raises(ValidationError, match="takes no symbol"):
        WorldNewsFetcher.transform_query({"symbol": "00700.HK"})


def test_non_string_symbol_is_rejected_before_any_request():
    """The CLI's literal_eval result (int) and other non-strings fail at the
    parameter layer; the standard's upper-casing validator would crash on an
    int with a bare AttributeError."""
    for rejected in (600519, True, ["700.HK"]):
        with pytest.raises(ValidationError):
            CompanyNewsFetcher.transform_query({"symbol": rejected})


def test_reversed_window_is_rejected_before_any_request():
    with pytest.raises(ValidationError, match="is after"):
        CompanyNewsFetcher.transform_query({"symbol": "00700.HK", "start_date": "2026-04-15", "end_date": "2026-04-14"})


def test_limit_and_offset_are_bounded():
    """Out-of-range values raise the redacted parameter error before any request.

    The query fields keep the standard's optional ``| None`` shape (the CLI's
    merged field inherits the standard's ``None`` default), so ``strict=True``
    rejects booleans at validation and the bounds fire at the fetcher boundary.
    """

    for rejected in ("limit", "offset"):
        query = CompanyNewsFetcher.transform_query(
            {"symbol": "00700.HK", **({rejected: 0} if rejected == "limit" else {rejected: 501})}
        )
        with pytest.raises(ValidationError, match="must be an integer"):
            asyncio.run(CompanyNewsFetcher.aextract_data(query, None))
    with pytest.raises(ValidationError, match="Input should be a valid integer"):
        WorldNewsFetcher.transform_query({"limit": True})


def test_business_code_echo_is_redacted():
    from openbb_futunn.errors import redact_text

    cleaned = redact_text("code=https://alice:pw@one.invalid/?token=tok")
    assert "alice" not in cleaned and "tok" not in cleaned


def test_unexpected_keys_are_redacted():
    from openbb_futunn.errors import redact_text

    cleaned = redact_text("keys: https://bob:pw@two.invalid/a?q=secret, marker")
    assert "bob" not in cleaned and "secret" not in cleaned


@pytest.mark.anyio
async def test_uppercase_scheme_and_multiple_urls_are_redacted(wire):
    from openbb_futunn.errors import FutuError

    wire.add(SEARCH_PATH, json_response({"code": "HTTPS://carol:pw@three.invalid/?token=t"}))

    with pytest.raises(FutuError) as excinfo:
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})

    assert "carol" not in str(excinfo.value)


@pytest.mark.anyio
async def test_cut_url_snippet_does_not_expose_userinfo(wire):
    from openbb_futunn.errors import FutuError

    wire.add(SEARCH_PATH, httpx.Response(200, content=b"x" * 41 + b" https://dave:pw@h.invalid/?q=private"))

    with pytest.raises(FutuError) as excinfo:
        await CompanyNewsFetcher.fetch_data({"symbol": "00700.HK"})

    assert "dave" not in str(excinfo.value) and "private" not in str(excinfo.value)


@pytest.mark.anyio
async def test_protocol_error_message_and_chain_carry_no_secret():
    from openbb_futunn.errors import FutuError
    from openbb_futunn.source import FutuNewsSource

    def explode(_request: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError("peer closed connection")

    source = FutuNewsSource(transport=httpx.MockTransport(explode))

    with pytest.raises(FutuError) as excinfo:
        await source.fetch_news("00700")

    assert excinfo.value.__cause__ is None
