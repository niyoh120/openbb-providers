"""Redacted exception hierarchy for ``openbb_optionsflow``."""

from __future__ import annotations

from .redact import redact_text


class OptionsflowError(RuntimeError):
    """Base error for ``openbb_optionsflow``; every outward message is redacted."""

    def __init__(self, message: object) -> None:
        super().__init__(redact_text(message))


class OptionsflowConfigError(OptionsflowError):
    """Missing or unusable PostgreSQL DSN configuration (never echoes the DSN)."""


class OptionsflowUpstreamError(OptionsflowError):
    """PostgreSQL connection/query failure or malformed ``options_flow`` record."""
