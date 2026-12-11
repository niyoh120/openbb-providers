"""Standalone OpenBB V5 extension: Tonghuashun / HiThink Financial Data API (openbb_hithink).

Registers the ``hithink`` provider across official OpenBB V5 shared routers
(``openbb-equity``, ``openbb-index``, ``openbb-etf``, ``openbb-derivatives``,
``openbb-news``) for 26 standard models, plus the ``hithink.*`` core-extension
namespace for HiThink-exclusive public REST endpoints.
"""

from __future__ import annotations

from openbb_core.provider.abstract.provider import Provider

from .config import (
    API_KEY_CREDENTIAL,
    API_KEY_ENV,
    BASE_URL_CREDENTIAL,
    BASE_URL_ENV,
    COMPAT_API_KEY_ENV,
    DEFAULT_BASE_URL,
    HithinkSettings,
    hithink_settings,
)
from .errors import (
    HithinkAuthError,
    HithinkConfigError,
    HithinkError,
    HithinkHttpError,
    HithinkParameterError,
    HithinkRateLimitError,
    HithinkUpstreamError,
)
from .models import ALL_FETCHERS, EXCLUSIVE_FETCHERS, SHARED_FETCHERS, HithinkRecordData
from .transport import EnvelopeResult, HithinkClient, command_scope, fetch_hithink

provider = Provider(
    name="hithink",
    description=(
        "Tonghuashun (HiThink) Financial Data REST API: A-share market/fundamentals/special data, "
        "indices, public funds/ETFs, domestic futures/options, HK IPOs, news/notices, and Parquet dumps."
    ),
    credentials=["api_key", "base_url"],
    fetcher_dict=ALL_FETCHERS,
)

__all__ = [
    "ALL_FETCHERS",
    "API_KEY_CREDENTIAL",
    "API_KEY_ENV",
    "BASE_URL_CREDENTIAL",
    "BASE_URL_ENV",
    "COMPAT_API_KEY_ENV",
    "DEFAULT_BASE_URL",
    "EXCLUSIVE_FETCHERS",
    "SHARED_FETCHERS",
    "EnvelopeResult",
    "HithinkAuthError",
    "HithinkClient",
    "HithinkConfigError",
    "HithinkError",
    "HithinkHttpError",
    "HithinkParameterError",
    "HithinkRateLimitError",
    "HithinkRecordData",
    "HithinkSettings",
    "HithinkUpstreamError",
    "command_scope",
    "fetch_hithink",
    "hithink_settings",
    "provider",
]
