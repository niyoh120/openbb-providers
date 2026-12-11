"""Shared OpenBB-standard option-chains mapping (official ``OptionsChainsData``).

Maintained by the Schwab/ConvexValue worker for both option sources. It
carries the per-contract rows -> official ``OptionsChainsData`` translation;
business fetching and credentials stay in each provider package. A provider
builds a subclass of the official model with :func:`make_options_chains_model`
(its own identity under the shared ``OptionsChains`` model key) and converts
its flattened records with :func:`build_options_chains`.

Two official-model hazards this module owns (openbb-core 2.0.1):

- the standard ``_date_validate`` field validator indexes ``expiration[0]`` —
  an empty chain would raise a bare ``IndexError``. The subclass keeps an
  empty chain a success: an all-empty column map validates to the all-default
  (empty) instance, which never reaches the index-0 validators;
- the standard serializer zips the column lists with plain ``zip(...)`` —
  columns of unequal length would be silently truncated. The subclass rejects
  unequal columns at validation time and serializes with the alignment
  guaranteed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from openbb_core.provider.standard_models.options_chains import (
    OptionsChainsData as StandardOptionsChainsData,
)
from openbb_core.provider.standard_models.options_chains import (
    OptionsChainsQueryParams as _StandardOptionsChainsQueryParams,
)
from pydantic import Field, model_serializer, model_validator

__all__ = [
    "OptionsChainsQueryParams",
    "StandardOptionsChainsData",
    "build_options_chains",
    "make_options_chains_model",
]


class OptionsChainsQueryParams(_StandardOptionsChainsQueryParams):
    """The standard options-chains query (symbol only)."""


def make_options_chains_model(
    name: str,
    extra_columns: dict[str, tuple[type | None, Any]] | None = None,
) -> type[StandardOptionsChainsData]:
    """Build one provider-specific subclass of the official ``OptionsChainsData``.

    ``extra_columns`` declares the provider-only columns (``source``,
    ``break_even_price``, ``vwap``, ``fetched_at``, ...) as real fields —
    declared fields survive the official serialization path, dynamically
    attached (``extra="allow"``) values would not.

    Instances serialize as the official wire contract: one record per
    contract (one row per contract on the CLI/REST output), built from the
    column lists by explicit index pairing instead of a truncating ``zip``.
    """

    def _normalize_column_map(cls: type, values: Any) -> Any:  # noqa: N805 (bound by model_validator)
        """Equal-length check + the empty-chain passthrough.

        Runs before the standard field validators, so the index-0
        ``expiration`` validator of the official model never sees an empty
        list (it would raise a bare ``IndexError``).
        """
        if not isinstance(values, dict):
            return values
        columns = {key: value for key, value in values.items() if isinstance(value, (list, tuple)) and value}
        if columns:
            lengths = {len(column) for column in columns.values()}
            if len(lengths) > 1:
                detail = ", ".join(f"{key}={len(value)}" for key, value in columns.items())
                raise ValueError(f"option chain columns are of unequal lengths ({detail})")
        elif values:
            # Only empty lists arrived (the all-default shape of a builder
            # empty chain): strip them so the standard's index-0 validators
            # (expiration[0]) never see an empty list — required-field checks
            # pass on the remaining keys below.
            return {key: value for key, value in values.items() if isinstance(value, (list, tuple)) and value}
        return values

    def _assert_aligned(self) -> StandardOptionsChainsData:
        """Every populated column carries exactly one cell per contract.

        Empty lists are the official default for columns the provider did not
        populate (they serialize to no cells), so they stay out of the check.
        """
        lengths = {
            field: len(value)
            for field in type(self).model_fields
            if isinstance((value := getattr(self, field)), list) and value
        }
        if len(set(lengths.values())) > 1:
            raise ValueError(f"option chain columns are of unequal lengths: {lengths}")
        return self

    def _serialize_rows(self: StandardOptionsChainsData) -> list[dict[str, Any]]:
        """One record per contract; an empty chain serializes as ``[]``.

        Same convention as the official serializer (datetime columns stringed,
        a column absent from the instance omits the cell from every row),
        with the pairing done by contract index.
        """
        data: dict[str, list[Any]] = {}
        for field in type(self).model_fields:
            value = getattr(self, field)
            if isinstance(value, list) and value:
                data[field] = [str(cell) if isinstance(cell, datetime) else cell for cell in value]
        return [dict(zip(data.keys(), cells, strict=True)) for cells in zip(*data.values())]

    namespace: dict[str, Any] = {
        "__doc__": StandardOptionsChainsData.__doc__,
        "__module__": __name__,
        "_normalize_columns": model_validator(mode="before")(classmethod(_normalize_column_map)),
        "_assert_aligned": model_validator(mode="after")(_assert_aligned),
        "_serialize_rows": model_serializer(_serialize_rows),
    }
    for column, (annotation, default) in (extra_columns or {}).items():
        namespace.setdefault("__annotations__", {})[column] = list[annotation | None]
        namespace[column] = Field(default=default, description=None)

    return type(name, (StandardOptionsChainsData,), namespace)


def build_options_chains(
    model: type[StandardOptionsChainsData],
    rows: list[dict[str, Any]],
) -> StandardOptionsChainsData:
    """One official model instance from per-contract records.

    Each record is one contract; every key becomes a column with exactly one
    cell per contract (a record missing a key keeps ``None`` there — columns
    never shorten). ``implied_volatility`` and ``change_percent`` arrive as
    decimals: the official unit convention; providers translate their
    upstream percent prints before calling this builder.

    An empty record list is the empty chain (a success): the caller receives
    an all-default instance whose serialization is ``[]``.
    """
    if not rows:
        # The all-default instance: required columns are empty lists, so field
        # validation (the standard's expiration[0] indexing) would fail —
        # build the defaults explicitly (every list column empty) and skip
        # validation while keeping serialization identical (an empty chain
        # serializes as []).
        list_fields = {
            field: []
            for field, info in model.model_fields.items()
            if info.annotation is not None and getattr(info.annotation, "__origin__", None) is list
        }
        return model.model_construct(**list_fields)

    contract_count = len(rows)
    columns: dict[str, list[Any]] = {}
    for index, row in enumerate(rows):
        for key, value in row.items():
            columns.setdefault(key, [None] * contract_count)[index] = value
    return model.model_validate(columns)
