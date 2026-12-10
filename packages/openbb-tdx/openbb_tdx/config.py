"""Runtime settings for the openbb_tdx package.

Credentials follow the official OpenBB V5 order: values passed through
``user_settings.json`` / ``~/.openbb_platform/.env`` / process environment
arrive via the fetcher's ``credentials`` dict (``tdx_api_base_url``,
``tdx_api_key``), with ``os.environ`` as fallback for direct callers.

The raw values are kept exactly as configured: a value that is absent, one
that is explicitly empty and one that is present-but-invalid are three
different states, and the shared predicates (:func:`is_valid_base_url`,
:func:`is_valid_api_key`) judge the raw text *without* stripping it first.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from .redact import API_KEY_ENV, is_valid_api_key, is_valid_base_url

#: The endpoint variable owned by this package.
BASE_URL_ENV = "TDX_API_BASE_URL"
#: OpenBB ``Provider(credentials=...)`` keys (``<provider>_<credential>``).
BASE_URL_CREDENTIAL = "tdx_api_base_url"
API_KEY_CREDENTIAL = "tdx_api_key"

__all__ = [
    "API_KEY_CREDENTIAL",
    "API_KEY_ENV",
    "BASE_URL_CREDENTIAL",
    "BASE_URL_ENV",
    "TdxSettings",
    "is_valid_api_key",
    "is_valid_base_url",
    "tdx_settings",
]


@dataclass(frozen=True)
class TdxSettings:
    """Raw configured values plus their validity, as read from OpenBB credentials or the environment."""

    base_url: str | None
    api_key: str | None

    @property
    def base_url_configured(self) -> bool:
        return self.base_url is not None


def tdx_settings(credentials: Mapping[str, str] | None = None) -> TdxSettings:
    """Read the tdx-api endpoint and key without normalizing them first.

    OpenBB's ``credentials`` dict (populated from ``user_settings.json``,
    ``~/.openbb_platform/.env`` and process env vars) wins when present; any
    key omitted from ``credentials`` falls back to ``os.environ``.
    """
    base_url = (
        credentials[BASE_URL_CREDENTIAL]
        if credentials and credentials.get(BASE_URL_CREDENTIAL) is not None
        else os.environ.get(BASE_URL_ENV)
    )
    api_key = (
        credentials[API_KEY_CREDENTIAL]
        if credentials and credentials.get(API_KEY_CREDENTIAL) is not None
        else os.environ.get(API_KEY_ENV)
    )
    return TdxSettings(base_url=base_url, api_key=api_key)
