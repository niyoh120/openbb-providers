"""Runtime credential resolution for ``openbb_optionsflow``.

Follows the OpenBB V5 credential precedence:
1. OpenBB ``credentials`` mapping (``user_settings.json`` -> process env ->
   ``~/.openbb_platform/.env``, under ``optionsflow_database_url``);
2. Process environment ``OPTIONSFLOW_DATABASE_URL``;
3. Compatibility fallback ``FA_DATABASE_URL`` when ``OPTIONSFLOW_DATABASE_URL``
   is unset (``None``). An explicitly set blank/whitespace primary value is
   preserved raw so validation fails explicitly rather than silently falling
   back to another database.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from .redact import (
    COMPAT_DATABASE_URL_ENV,
    DATABASE_URL_ENV,
    is_valid_database_url,
    normalize_database_url,
)

DATABASE_URL_CREDENTIAL = "optionsflow_database_url"

__all__ = [
    "COMPAT_DATABASE_URL_ENV",
    "DATABASE_URL_CREDENTIAL",
    "DATABASE_URL_ENV",
    "OptionsflowSettings",
    "is_valid_database_url",
    "normalize_database_url",
    "optionsflow_settings",
]


@dataclass(frozen=True)
class OptionsflowSettings:
    """Raw configured database URL read from OpenBB credentials or the environment."""

    database_url: str | None


def optionsflow_settings(credentials: Mapping[str, str] | None = None) -> OptionsflowSettings:
    """Resolve the raw database URL without stripping or normalizing it first."""
    if credentials and credentials.get(DATABASE_URL_CREDENTIAL) is not None:
        database_url: str | None = credentials[DATABASE_URL_CREDENTIAL]
    elif DATABASE_URL_ENV in os.environ:
        database_url = os.environ.get(DATABASE_URL_ENV)
    else:
        database_url = os.environ.get(COMPAT_DATABASE_URL_ENV)
    return OptionsflowSettings(database_url=database_url)
