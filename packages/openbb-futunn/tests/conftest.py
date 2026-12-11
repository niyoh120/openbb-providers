"""Shared fixtures: a mocked Futu upstream that records every request."""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx
import pytest
from openbb_futunn import source as futu_source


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
                "url": str(request.url),
                "path": request.url.path,
                "params": dict(request.url.params),
                # Repeated array keys (``nation[]``, ``star[]``, ``seqMark``) survive only here.
                "multi_params": list(request.url.params.multi_items()),
            }
        )
        handler = self.routes.get(request.url.path)
        if handler is None:
            return httpx.Response(404, text=f"no fixture for {request.url.path}")
        return handler(request)


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    """Patch the package's source factory with a MockTransport-backed source."""
    recorder = Wire()
    patched = futu_source.FutuNewsSource(transport=httpx.MockTransport(recorder.handler))
    monkeypatch.setattr(futu_source, "get_source", lambda: patched)
    return recorder


def json_response(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(payload), headers={"Content-Type": "application/json"})
