"""The standard ``OptionsChains`` command for ConvexValue (``derivatives.options.chains``).

This fetcher serves the shared public command: the CV chain records,
converted into the official ``OptionsChainsData`` by the shared
``options_chains_base`` mapping — one row per
contract on the CLI/REST wire, a pandas-ready columnar model in Python.

CV prints ``implied_volatility`` and ``day_change_percent`` as decimals (the
official example request filters ``implied_volatility`` with ``0.3``), so
they pass through untranslated. Provider-only cells (``break_even_price``,
``vwap``, ``fetched_at``, ``exercise_style``, ``prev_close``,
``underlying_change_to_break_even``) ride along as declared extension
columns; missing cells stay ``null``.

The upstream ``POST /api/data/chains`` accepts only ``symbol`` and ``params``
— there is no server-side filter — so the optional slicing filters
(``expiration``, ``dte_min``/``dte_max``, ``option_type``,
``strike_min``/``strike_max``, ``strike_count``) are applied client-side
between the flattening and the model build (see ``chain_filters``). They
validate before any upstream request; ``metadata`` reports the sliced
``returned`` count next to the raw upstream ``contract_count``.
"""

from __future__ import annotations

import math
from datetime import date as date_type
from typing import Any, Union

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from pydantic import Field, field_validator, model_validator

from ..options import fetch_chains
from ..transport import command_scope
from .chain import flatten_chain
from .chain_filters import slice_chain_rows
from .options_chains_base import (
    OptionsChainsQueryParams,
    build_options_chains,
    make_options_chains_model,
)
from .strict_text import strict_upper_symbol_validator

#: Boolean spellings Pydantic's lax int/float parses into True/False: none of
#: them is a number the slicing filters accept.
_BOOL_SPELLINGS = frozenset({"true", "false"})

ConvexvalueOptionsChainsData = make_options_chains_model(
    "ConvexvalueOptionsChainsData",
    extra_columns={
        "source": (str, "convexvalue"),
        "break_even_price": (float, None),
        "vwap": (float, None),
        "prev_close": (float, None),
        "exercise_style": (str, None),
        "last_trade_price": (float, None),
        "fetched_at": (Any, None),
        "underlying_change_to_break_even": (float, None),
    },
)


class ConvexvalueOptionsChainsQueryParams(OptionsChainsQueryParams):
    """The standard options-chains query plus the client-side slicing filters.

    CV's upstream accepts only ``symbol``: every filter here is applied to the
    flattened rows locally, after the one upstream request. All filters unset
    answers the whole chain (the previous behavior, unchanged).
    """

    to_upper = strict_upper_symbol_validator()

    __json_schema_extra__ = {"expiration": {"multiple_items_allowed": True}}

    #: The numeric filters carry a trailing ``bool`` union member: the Core
    #: ``ExtraParams`` dataclass validates every CLI/SDK value *before*
    #: ``transform_query`` runs, and its lax ``int``/``float`` members would
    #: coerce ``True``/``False`` to ``1``/``0`` (which pass the ``ge`` bounds
    #: and fire an upstream request). ``int``/``float`` lead the union so the
    #: REST query-string forms ``dte_min=0``/``strike_min=1`` resolve to
    #: numbers (``bool`` first would lax-parse the strings ``"0"``/``"1"``
    #: into booleans and 422 the request); the exact ``bool`` member still
    #: keeps a ``True``/``False`` (and the string ``'true'``/``'false'``)
    #: intact for the fetcher's validators to reject with 0 upstream requests.
    expiration: str | None = Field(
        default=None,
        description="Comma-separated expiration dates (YYYY-MM-DD) to keep, e.g. '2026-09-18,2026-12-18'. "
        "Every expiration is returned when unset.",
    )
    dte_min: Union[int, bool, None] = Field(
        default=None, ge=0, description="Keep contracts with at least this many days to expiration."
    )
    dte_max: Union[int, bool, None] = Field(
        default=None, ge=0, description="Keep contracts with at most this many days to expiration."
    )
    #: A plain ``str`` annotation, not ``Literal['call', 'put']``: Core auto-
    #: derives strict ``choices`` from a ``Literal`` and rejects ``'CALL'``/
    #: ``'Put'`` (and strips nothing) in ``filter_inputs`` before this
    #: validator's case-insensitive normalization could run.
    option_type: str | None = Field(
        default=None, description="'call' or 'put' (case-insensitive). Both sides are returned when unset."
    )
    strike_min: Union[float, bool, None] = Field(
        default=None, ge=0, description="Keep contracts with a strike at or above this price."
    )
    strike_max: Union[float, bool, None] = Field(
        default=None, ge=0, description="Keep contracts with a strike at or below this price."
    )
    #: Shared with schwab's same-name ``strike_count`` (CV sorts first in the
    #: Core merge): the ``bool`` member keeps a ``True``/``False`` from being
    #: lax-coerced to ``1``/``0`` while the leading ``int`` member keeps this
    #: package's and schwab's integer contract (and the REST string forms
    #: ``strike_count=0``/``=1``) identical to before.
    strike_count: Union[int, bool, None] = Field(
        default=None,
        ge=1,
        description="Per expiration, keep this many unique strikes closest to the money "
        "(the chain's underlying price, else the midpoint of the remaining strikes). "
        "Applied after the other filters.",
    )

    @field_validator("expiration", mode="before", check_fields=False)
    @classmethod
    def _validate_expiration(cls, value: Any) -> Any:
        """Strict ``str``-only strict ``YYYY-MM-DD`` ISO calendar dates: a
        bool/int (the CLI's ``ast.literal_eval`` types bare tokens), a blank
        string, an empty comma item or any non-calendar / non ``YYYY-MM-DD``
        spelling (``20260918`` and ``2026-W37-5`` parse on Python 3.11+, so
        the exact shape is checked too) is a parameter error before any
        upstream request."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                "expiration must be a YYYY-MM-DD string (or comma-separated dates), "
                f"got {type(value).__name__}: {value!r}"
            )
        items = [item.strip() for item in value.split(",")]
        if not items or any(not item for item in items):
            raise ValueError("expiration list contains a blank item")
        for item in items:
            if len(item) != 10 or item[4] != "-" or item[7] != "-":
                raise ValueError(f"expiration is not a YYYY-MM-DD date: {item!r}")
            try:
                date_type.fromisoformat(item)
            except ValueError as exc:
                raise ValueError(f"expiration is not a valid YYYY-MM-DD date: {item!r}") from exc
        return value

    @field_validator("dte_min", "dte_max", mode="before", check_fields=False)
    @classmethod
    def _validate_dte(cls, value: Any, info: Any) -> Any:
        """A ``bool`` is not a DTE (Pydantic would read ``True`` as ``1``)."""
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError(f"{info.field_name} must be an integer, not a bool")
        return value

    @field_validator("option_type", mode="before", check_fields=False)
    @classmethod
    def _validate_option_type(cls, value: Any) -> Any:
        """Case-insensitive ``'call'``/``'put'`` spelling: ``'CALL'`` and
        ``' Put '`` normalize (the plain ``str`` annotation lets them through
        Core's choice gate), a non-string is a parameter error and any other
        string is a parameter error — all before any upstream request."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(f"option_type must be a 'call' or 'put' string, got {type(value).__name__}: {value!r}")
        text = value.strip().lower()
        if text not in ("call", "put"):
            raise ValueError(f"option_type must be 'call' or 'put', got {value!r}")
        return text or None

    @field_validator("strike_min", "strike_max", mode="before", check_fields=False)
    @classmethod
    def _validate_strike(cls, value: Any, info: Any) -> Any:
        """A bool is not a strike; NaN/Inf would poison every comparison."""
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError(f"{info.field_name} must be a number, not a bool")
        if isinstance(value, (str, int, float)):
            try:
                number = float(value)
            except ValueError as exc:
                raise ValueError(f"{info.field_name} must be a number, got {value!r}") from exc
            if not math.isfinite(number):
                raise ValueError(f"{info.field_name} must be a finite number")
            return number
        raise ValueError(f"{info.field_name} must be a number, got {type(value).__name__}")

    @field_validator("strike_count", mode="before", check_fields=False)
    @classmethod
    def _validate_strike_count(cls, value: Any) -> Any:
        """A ``bool`` is not a count (Pydantic would read ``True`` as ``1``)."""
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("strike_count must be an integer, not a bool")
        return value

    @field_validator(
        "dte_min", "dte_max", "strike_min", "strike_max", "strike_count", mode="before", check_fields=False
    )
    @classmethod
    def _reject_bool_text(cls, value: Any, info: Any) -> Any:
        """Bool spellings are not numbers at ANY layer: a real ``bool``, the
        CLI/REST strings ``'true'``/``'True'``/``'FALSE'`` (Pydantic's lax int
        parses those into ``True``/``False``) and a ``bool`` arriving from
        Core are all parameter errors before any upstream request."""
        if isinstance(value, str) and value.strip().lower() in _BOOL_SPELLINGS:
            raise ValueError(f"{info.field_name} must be a number, not a bool: {value!r}")
        return value

    @field_validator("dte_min", "dte_max", "strike_min", "strike_max", "strike_count", mode="after", check_fields=False)
    @classmethod
    def _reject_bool_after_coercion(cls, value: Any, info: Any) -> Any:
        """The after-check: a value that reached the field as a real ``bool``
        (Core's ``bool`` union member, or Pydantic's lax int reading ``True``)
        is a parameter error — the numeric filters take numbers only."""
        if isinstance(value, bool):
            raise ValueError(f"{info.field_name} must be a number, not a bool")
        return value

    @model_validator(mode="after")
    def _validate_ranges(self) -> ConvexvalueOptionsChainsQueryParams:
        if self.dte_min is not None and self.dte_max is not None and self.dte_min > self.dte_max:
            raise ValueError(f"dte_min {self.dte_min} is greater than dte_max {self.dte_max}")
        if self.strike_min is not None and self.strike_max is not None and self.strike_min > self.strike_max:
            raise ValueError(f"strike_min {self.strike_min} is greater than strike_max {self.strike_max}")
        return self


class OptionsChainsFetcher(Fetcher[ConvexvalueOptionsChainsQueryParams, ConvexvalueOptionsChainsData]):
    """Fetch one CV chain, slice it locally and map it to the official model."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueOptionsChainsQueryParams:
        return ConvexvalueOptionsChainsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueOptionsChainsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del kwargs
        with command_scope(credentials):
            raw = await fetch_chains(query.symbol)
        return {"records": flatten_chain(raw), "contract_count": raw.get("contract_count", 0)}

    @staticmethod
    def transform_data(
        query: ConvexvalueOptionsChainsQueryParams,
        data: dict[str, Any],
        **kwargs: Any,
    ) -> AnnotatedResult[ConvexvalueOptionsChainsData]:
        del kwargs
        rows = data.get("records", [])
        contract_count = data.get("contract_count", 0)
        filtered = slice_chain_rows(
            rows,
            expiration=query.expiration,
            dte_min=query.dte_min,
            dte_max=query.dte_max,
            option_type=query.option_type,
            strike_min=query.strike_min,
            strike_max=query.strike_max,
            strike_count=query.strike_count,
        )
        result = build_options_chains(ConvexvalueOptionsChainsData, filtered)
        return AnnotatedResult(
            result=result,
            metadata={"returned": len(filtered), "contract_count": contract_count},
        )
