"""Async HTTP transport for HiThink Financial Data REST API (https://fuyao.aicubes.cn)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import httpx

from .config import (
    API_KEY_ENV,
    BASE_URL_ENV,
    DEFAULT_BASE_URL,
    hithink_settings,
    is_valid_api_key,
    is_valid_base_url,
)
from .errors import (
    AUTH_BIZ_CODES,
    FATAL_HTTP_STATUSES,
    PARAM_BIZ_CODES,
    RATE_LIMIT_BIZ_CODE,
    RETRYABLE_BIZ_CODES,
    HithinkAuthError,
    HithinkConfigError,
    HithinkError,
    HithinkHttpError,
    HithinkParameterError,
    HithinkRateLimitError,
    HithinkUpstreamError,
)
from .redact import register_secret

_TIMEOUT = 30.0
#: Fixed retry backoff for transient HTTP 5xx and business 5001/5002/5003 errors
#: (including free-tier transient 5003 "User quota temporarily unavailable").
_RETRY_BACKOFF = (1.0, 3.0, 8.0)


@dataclass(frozen=True)
class EnvelopeResult:
    """Decoded HiThink ``ApiResponse`` payload (``code == 0``)."""

    data: Any
    request_id: str | None


_ACTIVE_CREDENTIALS: ContextVar[Mapping[str, str] | None] = ContextVar("openbb_hithink_credentials", default=None)
_ACTIVE_TRANSPORT: ContextVar[httpx.AsyncBaseTransport | None] = ContextVar("openbb_hithink_transport", default=None)


@contextmanager
def command_scope(
    credentials: Mapping[str, str] | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Iterator[None]:
    """Bind OpenBB credentials and optional mock HTTP transport for one command invocation."""
    cred_token = _ACTIVE_CREDENTIALS.set(credentials)
    tx_token = _ACTIVE_TRANSPORT.set(transport)
    try:
        yield
    finally:
        _ACTIVE_TRANSPORT.reset(tx_token)
        _ACTIVE_CREDENTIALS.reset(cred_token)


def _resolve_config(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    credentials: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """Resolve and strictly validate ``(base_url, api_key)`` without leaking secrets."""
    active = _ACTIVE_CREDENTIALS.get()
    merged: dict[str, str] = {}
    if active:
        merged.update({k: v for k, v in active.items() if v is not None})
    if credentials:
        merged.update({k: v for k, v in credentials.items() if v is not None})
    settings = hithink_settings(merged or None)
    raw_key = settings.api_key if api_key is None else api_key
    raw_url = settings.base_url if base_url is None else base_url

    if raw_url is None:
        resolved_url = DEFAULT_BASE_URL
    else:
        if not is_valid_base_url(raw_url):
            raise HithinkConfigError(
                f"{BASE_URL_ENV} is not a valid URL (expected an http(s) URL without userinfo, query or fragment)"
            )
        resolved_url = raw_url.rstrip("/")
        if not resolved_url:
            raise HithinkConfigError(f"{BASE_URL_ENV} is not a valid URL")

    if raw_key is None:
        raise HithinkConfigError(
            f"{API_KEY_ENV} is not configured (set {API_KEY_ENV} / HITHINK_FINANCE_API_KEY "
            "or user_settings.json credentials.hithink_api_key)"
        )
    if not is_valid_api_key(raw_key):
        raise HithinkConfigError(f"{API_KEY_ENV} is empty or contains invalid characters")

    register_secret(raw_key)
    register_secret(resolved_url)
    return resolved_url, raw_key


class HithinkClient:
    """Configured async GET client for the HiThink Financial Data REST API."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        credentials: Mapping[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_backoff: tuple[float, ...] = _RETRY_BACKOFF,
    ) -> None:
        self.base_url, self._api_key = _resolve_config(
            api_key=api_key,
            base_url=base_url,
            credentials=credentials,
        )
        self._transport = transport if transport is not None else _ACTIVE_TRANSPORT.get()
        self._retry_backoff = retry_backoff

    async def get(self, path: str, params: Mapping[str, Any] | None = None) -> EnvelopeResult:
        """Issue one GET request, validate the ``ApiResponse`` envelope, and return data."""
        clean_params = {k: _stringify_param(v) for k, v in (params or {}).items() if v is not None}
        url = f"{self.base_url}{path if path.startswith('/') else '/' + path}"
        headers = {
            "X-api-key": self._api_key,
            "Accept": "application/json",
        }
        attempts = len(self._retry_backoff) + 1
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport) as client:
            for attempt in range(attempts):
                try:
                    response = await client.get(url, params=clean_params, headers=headers)
                except httpx.HTTPError as exc:
                    if attempt < len(self._retry_backoff):
                        await asyncio.sleep(self._retry_backoff[attempt])
                        continue
                    raise HithinkHttpError(f"HiThink transport error ({type(exc).__name__}) on {path}") from None

                status = response.status_code
                if status in FATAL_HTTP_STATUSES:
                    if status == 429:
                        raise HithinkRateLimitError(f"HiThink rate limit exceeded (HTTP 429) on {path}") from None
                    raise HithinkAuthError(
                        f"HiThink authentication/permission failed (HTTP {status}) on {path}"
                    ) from None

                if status >= 500:
                    if attempt < len(self._retry_backoff):
                        await asyncio.sleep(self._retry_backoff[attempt])
                        continue
                    raise HithinkHttpError(
                        f"HiThink upstream HTTP {status} on {path}",
                        status_code=status,
                    ) from None

                if status != 200:
                    raise HithinkHttpError(
                        f"HiThink unexpected HTTP {status} on {path}: {response.text[:200]}",
                        status_code=status,
                    ) from None

                try:
                    payload = response.json()
                except ValueError:
                    raise HithinkUpstreamError(f"HiThink returned non-JSON body on {path}") from None

                result = _parse_envelope(payload, path=path)
                if isinstance(result, _RetrySignal):
                    if attempt < len(self._retry_backoff):
                        await asyncio.sleep(self._retry_backoff[attempt])
                        continue
                    raise result.error from None
                return result

        raise HithinkError(f"HiThink request failed after retries on {path}")


class _RetrySignal:
    __slots__ = ("error",)

    def __init__(self, error: HithinkError) -> None:
        self.error = error


def _parse_envelope(payload: Any, *, path: str) -> EnvelopeResult | _RetrySignal:
    if not isinstance(payload, dict) or "code" not in payload:
        raise HithinkUpstreamError(f"HiThink returned unexpected response envelope on {path}")
    code = payload.get("code")
    if not isinstance(code, int) or isinstance(code, bool):
        raise HithinkUpstreamError(f"HiThink returned non-integer business code on {path}")
    request_id_raw = payload.get("request_id")
    request_id = str(request_id_raw) if request_id_raw is not None else None
    message = str(payload.get("message") or "").strip()

    if code == 0:
        return EnvelopeResult(data=payload.get("data"), request_id=request_id)

    suffix = f" [code={code}" + (f", request_id={request_id}]" if request_id else "]")
    detail = f": {message}" if message else ""

    if code == RATE_LIMIT_BIZ_CODE:
        raise HithinkRateLimitError(f"HiThink rate limit exceeded on {path}{suffix}{detail}")
    if code in AUTH_BIZ_CODES:
        if code == 2004:
            raise HithinkAuthError(
                f"HiThink API key is not authorized for {path} (capability not granted){suffix}{detail}"
            )
        raise HithinkAuthError(f"HiThink authentication failed on {path}{suffix}{detail}")
    if code in PARAM_BIZ_CODES:
        raise HithinkParameterError(f"HiThink rejected parameters on {path}{suffix}{detail}")
    if code in RETRYABLE_BIZ_CODES:
        return _RetrySignal(
            HithinkUpstreamError(
                f"HiThink upstream error on {path}{suffix}{detail}",
                code=code,
                request_id=request_id,
            )
        )
    raise HithinkUpstreamError(
        f"HiThink business error on {path}{suffix}{detail}",
        code=code,
        request_id=request_id,
    )


def _stringify_param(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


async def fetch_hithink(
    path: str,
    params: Mapping[str, Any] | None = None,
    *,
    credentials: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> EnvelopeResult:
    """Convenience helper: build a client from active/passed credentials and GET *path*."""
    client = HithinkClient(credentials=credentials, transport=transport)
    return await client.get(path, params=params)
