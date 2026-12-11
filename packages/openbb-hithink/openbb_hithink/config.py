"""Runtime settings for the openbb_hithink package.

Credentials follow the official OpenBB V5 order: values passed through
``user_settings.json`` / ``~/.openbb_platform/.env`` / process environment
arrive via the fetcher's ``credentials`` dict (``hithink_api_key``,
``hithink_base_url``), with ``os.environ`` as fallback for direct callers.

When ``hithink_api_key`` and ``HITHINK_API_KEY`` are both unset (``None``),
this package also accepts the official HiThink environment variable
``HITHINK_FINANCE_API_KEY``. An explicitly set empty/whitespace primary value
is preserved raw so validation fails explicitly rather than silently falling
back.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from .redact import API_KEY_ENV, COMPAT_API_KEY_ENV, is_valid_api_key, is_valid_base_url

DEFAULT_BASE_URL = "https://fuyao.aicubes.cn"
BASE_URL_ENV = "HITHINK_BASE_URL"
API_KEY_CREDENTIAL = "hithink_api_key"
BASE_URL_CREDENTIAL = "hithink_base_url"

__all__ = [
    "API_KEY_CREDENTIAL",
    "API_KEY_ENV",
    "BASE_URL_CREDENTIAL",
    "BASE_URL_ENV",
    "COMPAT_API_KEY_ENV",
    "DEFAULT_BASE_URL",
    "HithinkSettings",
    "hithink_settings",
    "is_valid_api_key",
    "is_valid_base_url",
]


@dataclass(frozen=True)
class HithinkSettings:
    """Raw configured values, as read from OpenBB credentials or the environment."""

    base_url: str | None
    api_key: str | None


def hithink_settings(credentials: Mapping[str, str] | None = None) -> HithinkSettings:
    """Read the endpoint and API key without normalizing them first."""
    base_url = (
        credentials[BASE_URL_CREDENTIAL]
        if credentials and credentials.get(BASE_URL_CREDENTIAL) is not None
        else os.environ.get(BASE_URL_ENV)
    )
    if credentials and credentials.get(API_KEY_CREDENTIAL) is not None:
        api_key: str | None = credentials[API_KEY_CREDENTIAL]
    elif API_KEY_ENV in os.environ:
        api_key = os.environ.get(API_KEY_ENV)
    else:
        api_key = os.environ.get(COMPAT_API_KEY_ENV)
    return HithinkSettings(base_url=base_url, api_key=api_key)
