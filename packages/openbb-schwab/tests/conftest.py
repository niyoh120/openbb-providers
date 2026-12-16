"""Shared fixtures: a mocked schwab-api upstream that records every request."""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx
import pytest
from openbb_schwab import source as schwab_source


class Wire:
    """A MockTransport that records requests and answers from a route table."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.routes: dict[str, Callable[[httpx.Request], httpx.Response]] = {}

    def add(self, path: str, response: httpx.Response | Callable[[httpx.Request], httpx.Response]) -> None:
        self.routes[path] = response if callable(response) else lambda _request: response

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append({"path": request.url.path, "params": dict(request.url.params)})
        handler = self.routes.get(request.url.path)
        if handler is None:
            return httpx.Response(404, text=f"no fixture for {request.url.path}")
        return handler(request)


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    """Patch the package's source factory with a MockTransport-backed source."""
    recorder = Wire()
    patched = schwab_source.SchwabSource(base_url="http://schwab.test", transport=httpx.MockTransport(recorder.handler))
    monkeypatch.setattr(schwab_source, "get_source", lambda credentials=None: patched)
    monkeypatch.delenv("SCHWAB_API_KEY", raising=False)
    return recorder


def json_response(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(payload), headers={"Content-Type": "application/json"})


#: (requested alias, Schwab wire symbol) for every live-verified US index.
#: Shared by the quote, price-history and option-chain suites: the wire form
#: is the ``$``-prefixed spelling, the returned rows keep the caller's alias.
INDEX_ALIAS_CASES = [
    ("SPX", "$SPX"),
    ("^GSPC", "$SPX"),
    ("^SPX", "$SPX"),
    ("NDX", "$NDX"),
    ("^NDX", "$NDX"),
    ("DJI", "$DJI"),
    ("^DJI", "$DJI"),
    ("COMPX", "$COMPX"),
    ("IXIC", "$COMPX"),
    ("^IXIC", "$COMPX"),
    ("RUT", "$RUT"),
    ("^RUT", "$RUT"),
    ("VIX", "$VIX"),
    ("^VIX", "$VIX"),
]
