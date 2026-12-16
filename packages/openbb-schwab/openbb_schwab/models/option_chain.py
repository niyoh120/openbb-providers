"""Schwab option chains (the standard ``OptionsChains`` model).

The chain is the source's own contract set: ``dte`` and ``strike_count``
filters are mandatory (Schwab requires them, and the service 502s on
unfiltered chains). The flattened per-contract records are converted into the
official ``OptionsChainsData`` — one row per contract on the CLI/REST wire,
a pandas-ready columnar model in Python — by the shared
``options_chains_base`` mapping.

Schwab prints ``implied_volatility`` as a percent and ``change_percent`` as a
percent; both are normalized to the official decimal convention before the
mapping. The provider-only cells ride along as declared extension columns;
missing cells stay ``null``.
"""

from __future__ import annotations

from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from pydantic import Field, field_validator

from .. import source as schwab_source
from .options_chains_base import (
    OptionsChainsQueryParams,
    build_options_chains,
    make_options_chains_model,
)

SchwabOptionsChainsData = make_options_chains_model(
    "SchwabOptionsChainsData",
    extra_columns={
        "source": (str, "schwab"),
        "break_even_price": (float, None),
        "theoretical_price": (float, None),
        "open": (float, None),
        "high": (float, None),
        "low": (float, None),
        "close": (float, None),
        "exercise_style": (str, None),
        "last_trade_price": (float, None),
        "fetched_at": (Any, None),
    },
)


class SchwabOptionsChainsQueryParams(OptionsChainsQueryParams):
    """Chain query: one underlying plus the two filters Schwab requires."""

    dte: int = Field(default=45, ge=1, description="Days to expiration filter.")
    strike_count: int = Field(default=20, ge=1, description="Number of strikes around the money.")

    @field_validator("symbol", mode="before")
    @classmethod
    def normalize_symbol(cls, value: Any) -> Any:
        """Validate the shape first, then keep the string normalization.

        A non-string (a pure-digit CLI argument arrives as ``int`` via OpenBB
        CLI's ``ast.literal_eval``; ``bool`` is an ``int`` subclass) fails here
        with the quoting hint instead of the inherited standard validator's
        raw ``AttributeError``. Valid strings keep strip/uppercase and the
        blank-string rejection.
        """
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "symbol must be a string; in OpenBB CLI wrap pure digits as --symbol '\"123\"' or use --batch"
            )
        text = value.strip().upper()
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text


class SchwabOptionsChainsFetcher(Fetcher[SchwabOptionsChainsQueryParams, SchwabOptionsChainsData]):
    """Fetch one filtered chain from the local schwab-api service."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> SchwabOptionsChainsQueryParams:
        return SchwabOptionsChainsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: SchwabOptionsChainsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del kwargs
        source = schwab_source.get_source(credentials) if credentials else schwab_source.get_source()
        return await source.fetch_options_chain(query.symbol, dte=query.dte, strike_count=query.strike_count)

    @staticmethod
    def transform_data(
        query: SchwabOptionsChainsQueryParams,
        data: dict[str, Any],
        **kwargs: Any,
    ) -> AnnotatedResult[SchwabOptionsChainsData]:
        del query, kwargs
        rows = [_schwab_row_to_standard(row) for row in data.get("records", [])]
        result = build_options_chains(SchwabOptionsChainsData, rows)
        return AnnotatedResult(
            result=result,
            metadata={"returned": len(rows), "contract_count": data.get("contract_count", len(rows))},
        )


def _schwab_row_to_standard(row: dict[str, Any]) -> dict[str, Any]:
    """One flattened Schwab contract -> the official column vocabulary.

    Renames where Schwab's flat vocabulary differs from the official one
    (``symbol`` becomes ``underlying_symbol``); ``change_percent`` becomes a
    decimal; everything else passes through by name. ``None`` stays ``None``
    (missing data), a real ``0`` is data and is kept.
    """
    record = dict(row)
    record["underlying_symbol"] = record.pop("symbol", None)
    # Schwab prints change_percent as a percent; the official model measures
    # it normalized (x-frontend_multiply: 100). implied_volatility is already
    # a decimal here: the flattener translated Schwab's percent print (with
    # its <=0 sentinel -> None) before this step.
    if (change_percent := record.get("change_percent")) is not None:
        record["change_percent"] = change_percent / 100.0
    record.pop("dte", None)  # the map key already carries the DTE
    return record
