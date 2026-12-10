"""Shared fixtures: a mocked ConvexValue upstream recording every POST."""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx
import pytest
from openbb_convexvalue import transport as cv_transport


class Wire:
    """A MockTransport that records requests and answers from a route table."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.routes: dict[str, Callable[[httpx.Request], httpx.Response] | httpx.Response] = {}

    def add(self, path: str, response: httpx.Response | Callable[[httpx.Request], httpx.Response]) -> None:
        self.routes[path] = response if callable(response) else lambda _request: response

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.requests.append({"path": request.url.path, "body": body})
        handler = self.routes.get(request.url.path)
        if handler is None:
            return httpx.Response(404, text=f"no fixture for {request.url.path}")
        return handler(request)


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    """Patch the package transport with a MockTransport-backed instance."""
    recorder = Wire()
    patched = cv_transport.ConvexValueTransport(
        api_key="test-api-key",
        base_url="http://cv.test/api/data",
        transport=httpx.MockTransport(recorder.handler),
    )
    monkeypatch.setattr(cv_transport, "get_transport", lambda: patched)
    return recorder


def json_response(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(payload), headers={"Content-Type": "application/json"})
