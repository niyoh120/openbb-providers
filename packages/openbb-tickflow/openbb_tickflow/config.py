"""Runtime settings for the openbb_tickflow package.

Credentials follow the official OpenBB V5 order: values passed through
``user_settings.json`` / ``~/.openbb_platform/.env`` / process environment
arrive via the fetcher's ``credentials`` dict (``tickflow_api_key``,
``tickflow_base_url``), with ``os.environ`` as fallback for direct callers.

The raw values are kept exactly as configured: absent, explicitly empty and
present-but-invalid are distinct states, and the shared predicates
(:func:`is_valid_base_url`, :func:`is_valid_api_key`) judge the raw text
*without* stripping it first.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from .redact import API_KEY_ENV, is_valid_api_key, is_valid_base_url

#: The endpoint variable owned by this package.
BASE_URL_ENV = "TICKFLOW_BASE_URL"
#: OpenBB ``Provider(credentials=...)`` keys (``<provider>_<credential>``).
API_KEY_CREDENTIAL = "tickflow_api_key"
BASE_URL_CREDENTIAL = "tickflow_base_url"

__all__ = [
    "API_KEY_CREDENTIAL",
    "API_KEY_ENV",
    "BASE_URL_CREDENTIAL",
    "BASE_URL_ENV",
    "TickflowSettings",
    "is_valid_api_key",
    "is_valid_base_url",
    "tickflow_settings",
]


@dataclass(frozen=True)
class TickflowSettings:
    """Raw configured values, as read from OpenBB credentials or the environment."""

    base_url: str | None
    api_key: str | None


def tickflow_settings(credentials: Mapping[str, str] | None = None) -> TickflowSettings:
    """Read the endpoint and key without normalizing them first.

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
    return TickflowSettings(base_url=base_url, api_key=api_key)
