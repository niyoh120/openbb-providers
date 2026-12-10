"""Shared fixtures: a mocked Finnhub upstream that records every request."""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx
import pytest
from openbb_finnhub import source as finnhub_source


class Wire:
    """A MockTransport that records requests and answers from a route table."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.routes: dict[str, Callable[[httpx.Request], httpx.Response] | httpx.Response] = {}

    def add(self, path: str, response: Callable[[httpx.Request], httpx.Response] | httpx.Response) -> None:
        self.routes[path] = response if callable(response) else lambda _request: response

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(
            {
                "path": request.url.path,
                "params": dict(request.url.params.items()),
                "headers": dict(request.headers),
            }
        )
        handler = self.routes.get(request.url.path)
        if handler is None:
            return httpx.Response(404, text=f"no fixture for {request.url.path}")
        return handler(request)


def make_source(wire: Wire, *, api_key: str = "test-api-key", base_url: str = "http://finnhub.test/api/v1"):
    return finnhub_source.FinnhubSource(api_key=api_key, base_url=base_url, transport=httpx.MockTransport(wire.handler))


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    """Patch the package's source factory with a MockTransport-backed source."""
    recorder = Wire()
    patched = make_source(recorder)
    monkeypatch.setattr(finnhub_source, "get_source", lambda credentials=None: patched)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    return recorder


def json_response(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(payload), headers={"Content-Type": "application/json"})
