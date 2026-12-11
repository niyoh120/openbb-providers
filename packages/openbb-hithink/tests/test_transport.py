"""Transport, envelope parsing, error taxonomy, and retry tests for openbb_hithink."""

from __future__ import annotations

import httpx
import pytest
from openbb_hithink.errors import (
    HithinkAuthError,
    HithinkHttpError,
    HithinkParameterError,
    HithinkRateLimitError,
    HithinkUpstreamError,
)
from openbb_hithink.transport import HithinkClient


@pytest.mark.asyncio
async def test_client_sends_api_key_header_and_unwraps_envelope():
    seen: list[tuple[str, str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.headers.get("X-api-key", ""), request.url.path, dict(request.url.params)))
        return httpx.Response(
            200,
            json={
                "code": 0,
                "message": "success",
                "request_id": "req-1",
                "data": {"item": [{"thscode": "600519.SH"}]},
            },
        )

    client = HithinkClient(
        api_key="htk-test",
        base_url="http://hithink.test",
        transport=httpx.MockTransport(handler),
        retry_backoff=(0.0,),
    )
    res = await client.get(
        "/api/a-share/prices/snapshot", {"thscodes": "600519.SH", "exclude_st": False, "empty": None}
    )
    assert res.request_id == "req-1"
    assert res.data == {"item": [{"thscode": "600519.SH"}]}
    assert seen == [("htk-test", "/api/a-share/prices/snapshot", {"thscodes": "600519.SH", "exclude_st": "false"})]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body", "exc_cls"),
    [
        (429, {"message": "too fast"}, HithinkRateLimitError),
        (200, {"code": 4001, "message": "qps exceeded", "request_id": "r4001", "data": None}, HithinkRateLimitError),
        (401, {"message": "unauthorized"}, HithinkAuthError),
        (403, {"message": "forbidden"}, HithinkAuthError),
        (200, {"code": 2001, "message": "missing key", "request_id": "r2001", "data": None}, HithinkAuthError),
        (200, {"code": 2004, "message": "client only", "request_id": "r2004", "data": None}, HithinkAuthError),
        (200, {"code": 1002, "message": "bad format", "request_id": "r1002", "data": None}, HithinkParameterError),
        (200, {"code": 3001, "message": "unknown ticker", "request_id": "r3001", "data": None}, HithinkParameterError),
        (200, {"code": 3002, "message": "not ready", "request_id": "r3002", "data": None}, HithinkUpstreamError),
    ],
)
async def test_non_retryable_errors_stop_after_single_attempt(status, body, exc_cls):
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, json=body)

    client = HithinkClient(
        api_key="htk-test",
        base_url="http://hithink.test",
        transport=httpx.MockTransport(handler),
        retry_backoff=(0.0, 0.0),
    )
    with pytest.raises(exc_cls):
        await client.get("/api/a-share/prices/snapshot")
    assert calls == 1


@pytest.mark.asyncio
async def test_transient_5xx_and_biz_5002_retry_then_succeed():
    responses = [
        httpx.Response(503, text="upstream down"),
        httpx.Response(200, json={"code": 5002, "message": "timeout", "request_id": "r5002", "data": None}),
        httpx.Response(200, json={"code": 0, "message": "ok", "request_id": "r-ok", "data": {"item": []}}),
    ]
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        resp = responses[calls]
        calls += 1
        return resp

    client = HithinkClient(
        api_key="htk-test",
        base_url="http://hithink.test",
        transport=httpx.MockTransport(handler),
        retry_backoff=(0.0, 0.0),
    )
    result = await client.get("/api/a-share/prices/snapshot")
    assert calls == 3
    assert result.request_id == "r-ok"


@pytest.mark.asyncio
async def test_exhausted_5xx_and_malformed_envelopes_raise():
    def always_502(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway")

    client = HithinkClient(
        api_key="htk-test",
        base_url="http://hithink.test",
        transport=httpx.MockTransport(always_502),
        retry_backoff=(0.0,),
    )
    with pytest.raises(HithinkHttpError):
        await client.get("/api/a-share/prices/snapshot")

    def bad_json(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    client2 = HithinkClient(
        api_key="htk-test",
        base_url="http://hithink.test",
        transport=httpx.MockTransport(bad_json),
        retry_backoff=(0.0,),
    )
    with pytest.raises(HithinkUpstreamError):
        await client2.get("/api/a-share/prices/snapshot")

    def bool_code(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": True, "data": {}})

    client3 = HithinkClient(
        api_key="htk-test",
        base_url="http://hithink.test",
        transport=httpx.MockTransport(bool_code),
        retry_backoff=(0.0,),
    )
    with pytest.raises(HithinkUpstreamError):
        await client3.get("/api/a-share/prices/snapshot")
