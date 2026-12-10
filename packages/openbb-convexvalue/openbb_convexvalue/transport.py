"""ConvexValue transport: POST JSON, retry 5xx, stop on fatal statuses.

Every endpoint is ``POST`` with a Bearer token. Credentials follow the official
OpenBB V5 convention (``convexvalue_api_key`` / ``convexvalue_api_base_url`` via
``~/.openbb_platform/user_settings.json``, ``~/.openbb_platform/.env`` or
process env vars ``CONVEXVALUE_API_KEY`` / ``CONVEXVALUE_API_BASE_URL``). The
base URL defaults to ``https://tap.convexvalue.com/api/data``.

A 401/402/429 marks the running command's source stopped: the remaining pages
of a multi-request read are skipped (recorded as an uncovered scope by the
caller) instead of being asked again. Other 4xx raise at once; 5xx (CV/FMP
upstream intermittently answers 502 HTML pages) retry on a fixed backoff.
"""

from __future__ import annotations

import asyncio
import os
import weakref
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

import httpx

from .errors import (
    API_KEY_ENV,
    FATAL_STATUSES,
    ConvexValueConfigError,
    ConvexValueError,
    ConvexValueHttpError,
    ConvexValueStoppedError,
    is_valid_api_key,
    is_valid_base_url,
    register_secret,
)

DEFAULT_BASE_URL = "https://tap.convexvalue.com/api/data"
BASE_URL_ENV = "CONVEXVALUE_API_BASE_URL"
API_KEY_CREDENTIAL = "convexvalue_api_key"
BASE_URL_CREDENTIAL = "convexvalue_api_base_url"

_TIMEOUT = 30.0
#: 5xx retry backoff (two retries after the first attempt).
_RETRY_BACKOFF = (1.0, 3.0)


class _StoppedFlag:
    """Mutable stop flag shared by every task of one command."""

    __slots__ = ("stopped",)

    def __init__(self) -> None:
        self.stopped = False


_ACTIVE_STOP: ContextVar[_StoppedFlag | None] = ContextVar("openbb_convexvalue_stop", default=None)
_ACTIVE_CREDENTIALS: ContextVar[dict[str, str] | None] = ContextVar("openbb_convexvalue_credentials", default=None)


@contextmanager
def command_scope(credentials: dict[str, str] | None = None) -> Iterator[None]:
    """Install the stop flag and optional OpenBB credentials for one command invocation."""
    flag = _StoppedFlag()
    stop_token = _ACTIVE_STOP.set(flag)
    cred_token = _ACTIVE_CREDENTIALS.set(credentials)
    try:
        yield
    finally:
        _ACTIVE_CREDENTIALS.reset(cred_token)
        _ACTIVE_STOP.reset(stop_token)


def is_stopped() -> bool:
    """True when a fatal answer already stopped this command's source."""
    flag = _ACTIVE_STOP.get()
    return flag is not None and flag.stopped


def _stop_active() -> None:
    flag = _ACTIVE_STOP.get()
    if flag is not None:
        flag.stopped = True


def _validated_base_url(value: str | None) -> tuple[str, str | None]:
    """``(base_url, config_error)``: the raw configured value when it is usable.

    The environment value is kept **as configured** (no strip): ``None`` means
    the variable is unset, and any explicitly set value — even pure whitespace
    — must validate as a plain http(s) URL. The shared ``is_valid_base_url``
    performs the validation; the error is one fixed sentence naming the
    variable and never echoes the value.
    """
    if value is None:
        return DEFAULT_BASE_URL, None
    if not is_valid_base_url(value):
        return DEFAULT_BASE_URL, (
            f"{BASE_URL_ENV} is not a valid URL (expected an http(s) URL without userinfo, query or fragment)"
        )
    configured = value.rstrip("/")
    if not configured:
        return DEFAULT_BASE_URL, f"{BASE_URL_ENV} is not a valid URL"
    return configured, None


class ConvexValueTransport:
    """One configured client for the CV REST API."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # The raw environment value is validated as configured: unset means the
        # default, an explicitly set value (even whitespace) must parse.
        raw_key = os.environ.get(API_KEY_ENV) if api_key is None else api_key
        if raw_key is None:
            raise ConvexValueConfigError(f"ConvexValue API key is not set (export {API_KEY_ENV})")
        self.api_key = raw_key.strip()
        resolved = os.environ.get(BASE_URL_ENV) if base_url is None else base_url
        self.base_url, self._config_error = _validated_base_url(resolved)
        self._key_error = _key_error(raw_key)
        # Only tests inject a transport; production always dials the real API.
        self._transport = transport
        # Both the key and the configured URL are masked in every message.
        register_secret(self.api_key)
        register_secret(raw_key)
        register_secret(resolved)

    async def post(self, endpoint: str, body: dict[str, Any] | None = None) -> Any:
        """POST one endpoint and return the parsed JSON body."""
        if self._config_error:
            raise ConvexValueConfigError(self._config_error) from None
        if self._key_error:
            raise ConvexValueConfigError(self._key_error) from None
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        payload = body or {}
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "cv-preview-node/0.1",
        }
        last_error: Exception | None = None
        for attempt, delay in enumerate((0.0, *_RETRY_BACKOFF)):
            if delay:
                await asyncio.sleep(delay)
            if is_stopped():
                raise ConvexValueStoppedError(f"ConvexValue {endpoint}: source stopped, not dispatched")
            try:
                response = await self._send(url, headers, payload)
            except httpx.InvalidURL:
                raise ConvexValueConfigError(f"{BASE_URL_ENV} is not a usable URL") from None
            except httpx.RequestError as exc:
                last_error = ConvexValueError(f"ConvexValue {endpoint} request failed: {type(exc).__name__}")
                continue
            if response.status_code >= 500:
                last_error = ConvexValueHttpError(
                    f"ConvexValue {endpoint} returned HTTP {response.status_code}",
                    status_code=response.status_code,
                )
                continue
            if response.status_code in FATAL_STATUSES:
                # Every remaining request of this command is pointless: tell the
                # paging driver to stop asking (the fatal status stays visible).
                _stop_active()
                raise ConvexValueHttpError(
                    f"ConvexValue {endpoint} returned HTTP {response.status_code}: {response.text}",
                    status_code=response.status_code,
                )
            if response.status_code >= 400:
                raise ConvexValueHttpError(
                    f"ConvexValue {endpoint} returned HTTP {response.status_code}: {response.text}",
                    status_code=response.status_code,
                )
            try:
                return response.json()
            except ValueError:
                raise ConvexValueError(f"ConvexValue {endpoint} returned non-JSON response: {response.text}") from None
        raise last_error or ConvexValueError(f"ConvexValue {endpoint} failed after retries")

    async def _send(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> httpx.Response:
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as client:
            return await client.post(url, headers=headers, json=payload)


#: One transport per event loop: an AsyncClient's pool is bound to its loop, and
#: the entry disappears with the loop so a stale pool is never reused.
_TRANSPORT_BY_LOOP: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, ConvexValueTransport]" = (
    weakref.WeakKeyDictionary()
)


def _key_error(raw_key: str | None) -> str | None:
    """A fixed configuration error when the key cannot travel as a header.

    Validation is the shared ``errors.is_valid_api_key``; the message names the
    environment variable and never echoes the value.
    """
    if raw_key is None or not raw_key.strip():
        return None
    if not is_valid_api_key(raw_key.strip()):
        return f"{API_KEY_ENV} must be ASCII without whitespace or control characters"
    return None


def get_transport() -> ConvexValueTransport:
    """The transport configured from active OpenBB credentials or the environment."""
    creds = _ACTIVE_CREDENTIALS.get()
    if creds:
        return ConvexValueTransport(
            api_key=creds.get(API_KEY_CREDENTIAL),
            base_url=creds.get(BASE_URL_CREDENTIAL),
        )
    loop = asyncio.get_running_loop()
    transport = _TRANSPORT_BY_LOOP.get(loop)
    if transport is None:
        transport = ConvexValueTransport()
        _TRANSPORT_BY_LOOP[loop] = transport
    return transport


__all__ = [
    "ConvexValueTransport",
    "command_scope",
    "get_transport",
    "is_stopped",
]
