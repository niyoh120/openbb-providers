"""Test harness for the openbb_tdx package: sandbox guard + simulated tdx-api upstream.

``install_guard`` redirects ``~`` into the package ``user/`` profile and arms an
audit hook that blocks ``.env`` opens, writes outside the package tree and all
non-local sockets. ``install_fixture`` wires the tdx-api host onto a
``httpx.MockTransport``. Only this package's own upstream is simulated: the
package boundary is part of what the suite checks.
"""

from __future__ import annotations

import os
import pathlib
import sys
from pathlib import Path

import httpx

_DAY = "2026-02-10"

_PKG_DIR = Path(__file__).resolve().parent.parent.parent
_PROFILE_DIR = _PKG_DIR / "user"


def install_guard() -> None:
    """Redirect ``~`` into the package profile, then arm the sandbox audit hook."""
    profile = str(_PROFILE_DIR)
    original_expanduser = os.path.expanduser

    def expanduser(path):
        if isinstance(path, str) and (path == "~" or path.startswith("~/")):
            return profile + path[1:]
        return original_expanduser(path)

    os.path.expanduser = expanduser
    root = str(_PROFILE_DIR.parent.parent)

    def audit(event, args):
        if event == "open" and isinstance(args[0], (str, bytes)):
            path = pathlib.Path(os.fsdecode(args[0])).absolute()
            if path.name == ".env" and not path.is_relative_to(root):
                raise PermissionError("tests block real dotenv files")
            if ".openbb_platform" in path.parts and not path.is_relative_to(root):
                raise PermissionError("tests block real user settings")
            flags = args[2]
            if (
                flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
                and not path.is_relative_to(root)
                and str(path) != "/dev/null"
            ):
                raise PermissionError(f"tests write outside sandbox: {path}")
        if event in {"socket.getaddrinfo", "socket.connect"}:
            addr = args[0] if event == "socket.getaddrinfo" else args[1]
            if isinstance(addr, tuple):
                addr = addr[0]
            if addr not in (None, "::1", "localhost", "127.0.0.1"):
                raise PermissionError(f"tests forbid outbound connection: {addr}")

    sys.addaudithook(audit)


def install_fixture() -> None:
    """Wire the tdx-api host onto a recording MockTransport (synthetic data only)."""
    from . import wire_log

    wire_log.reset()
    os.environ.setdefault("TDX_API_BASE_URL", "https://tdx.fixture.invalid")

    def record(provider, path, symbol):
        wire_log.append([provider, path, symbol])

    def respond(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host != "tdx.fixture.invalid":
            raise RuntimeError(f"unscripted fixture host {host}")
        return _respond_tdx(request, record)

    real_init = httpx.AsyncClient.__init__

    def mock_client(self, *args, **kwargs):
        if kwargs.get("transport") is None:
            kwargs["transport"] = httpx.MockTransport(respond)
        real_init(self, *args, **kwargs)

    httpx.AsyncClient.__init__ = mock_client


def _respond_tdx(request: httpx.Request, record) -> httpx.Response:
    path = request.url.path
    qs = request.url.params
    symbol = qs.get("code") or qs.get("codes")
    record("tdx", path, symbol)
    if symbol == "FAIL":
        return httpx.Response(429, text="fixture limit")
    if path.endswith("/quotes"):
        return httpx.Response(200, json={"data": [{"market": qs["market"], "code": symbol, "price": 12.0}], "meta": {}})
    if path.endswith("/klines"):
        open_price = None if symbol == "NULLOPEN" else 10.0
        return httpx.Response(
            200,
            json={
                "data": [
                    {"datetime": _DAY, "open": open_price, "high": 13.0, "low": 9.0, "close": 12.0, "volume": 112}
                ],
                "meta": {"complete": True, "count": 1, "limit": 100, "start": None, "end": None, "truncated": None},
            },
        )
    raise RuntimeError(f"unscripted tdx path {path}")
