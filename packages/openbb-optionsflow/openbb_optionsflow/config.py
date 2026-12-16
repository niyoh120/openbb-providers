"""Runtime credential resolution for ``openbb_optionsflow``.

Follows the OpenBB V5 credential precedence:
1. OpenBB ``credentials`` mapping (``user_settings.json`` -> process env ->
   ``~/.openbb_platform/.env``, under ``optionsflow_database_url``);
2. Process environment ``OPTIONSFLOW_DATABASE_URL``.
The raw value is kept exactly as configured: absent, explicitly empty and
present-but-invalid are distinct states, so validation fails explicitly
rather than silently falling back to another database.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from .redact import (
    DATABASE_URL_ENV,
    is_valid_database_url,
    normalize_database_url,
)

DATABASE_URL_CREDENTIAL = "optionsflow_database_url"

__all__ = [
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
    database_url: str | None = (
        credentials[DATABASE_URL_CREDENTIAL]
        if credentials and credentials.get(DATABASE_URL_CREDENTIAL) is not None
        else os.environ.get(DATABASE_URL_ENV)
    )
    return OptionsflowSettings(database_url=database_url)
