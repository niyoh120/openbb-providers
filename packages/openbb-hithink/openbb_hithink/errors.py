"""Exceptions for the openbb_hithink package."""

from __future__ import annotations

from openbb_core.app.model.abstract.error import OpenBBError

from .redact import redact_text

#: HTTP status codes that fail immediately without retrying.
FATAL_HTTP_STATUSES = frozenset({401, 402, 403, 429})

#: HiThink business error codes that indicate auth/permission failure.
AUTH_BIZ_CODES = frozenset({2001, 2002, 2003, 2004})

#: HiThink business error codes that indicate client/parameter/symbol failure.
PARAM_BIZ_CODES = frozenset({1001, 1002, 1003, 1004, 3001, 3004})

#: HiThink business error codes that indicate transient upstream failures.
RETRYABLE_BIZ_CODES = frozenset({5001, 5002, 5003})

#: HiThink business error code for rate limiting.
RATE_LIMIT_BIZ_CODE = 4001


class HithinkError(OpenBBError):
    """Base error for HiThink provider failures (always carries redacted text)."""

    def __init__(self, message: str) -> None:
        super().__init__(redact_text(message))


class HithinkConfigError(HithinkError):
    """Missing or malformed HITHINK_API_KEY / HITHINK_BASE_URL configuration."""


class HithinkParameterError(HithinkError):
    """Invalid caller parameter or unsupported symbol / window."""


class HithinkAuthError(HithinkError):
    """Authentication or capability permission rejected by upstream."""


class HithinkRateLimitError(HithinkError):
    """Rate limit reached (HTTP 429 or business code 4001)."""


class HithinkHttpError(HithinkError):
    """HTTP transport or non-200 status failure."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.status_code = status_code
        super().__init__(message)


class HithinkUpstreamError(HithinkError):
    """Non-zero business code or malformed envelope returned by HiThink."""

    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        request_id: str | None = None,
    ) -> None:
        self.code = code
        self.request_id = request_id
        super().__init__(message)


def parameter_error(message: str) -> HithinkParameterError:
    """Construct a redacted parameter error."""
    return HithinkParameterError(message)
