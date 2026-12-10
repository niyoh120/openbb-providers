"""The standard ``OptionsChains`` command for ConvexValue (``options.chains``).

This fetcher serves the shared public command: the CV chain records,
converted into the official ``OptionsChainsData`` by the shared
``openbb_market_routers.options_chains`` mapping — one row per
contract on the CLI/REST wire, a pandas-ready columnar model in Python.

CV prints ``implied_volatility`` and ``day_change_percent`` as decimals (the
official example request filters ``implied_volatility`` with ``0.3``), so
they pass through untranslated. Provider-only cells (``break_even_price``,
``vwap``, ``fetched_at``, ``exercise_style``, ``prev_close``,
``underlying_change_to_break_even``) ride along as declared extension
columns; missing cells stay ``null``.
"""

from __future__ import annotations

from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_market_routers.options_chains import (
    OptionsChainsQueryParams,
    build_options_chains,
    make_options_chains_model,
)

from ..options import fetch_chains
from ..transport import command_scope
from .chain import flatten_chain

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


class OptionsChainsFetcher(Fetcher[OptionsChainsQueryParams, ConvexvalueOptionsChainsData]):
    """Fetch one CV chain and map it to the official OptionsChains model."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> OptionsChainsQueryParams:
        return OptionsChainsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: OptionsChainsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del kwargs
        with command_scope(credentials):
            raw = await fetch_chains(query.symbol)
        return {"records": flatten_chain(raw), "contract_count": raw.get("contract_count", 0)}

    @staticmethod
    def transform_data(
        query: OptionsChainsQueryParams,
        data: dict[str, Any],
        **kwargs: Any,
    ) -> AnnotatedResult[ConvexvalueOptionsChainsData]:
        del query, kwargs
        rows = data.get("records", [])
        result = build_options_chains(ConvexvalueOptionsChainsData, rows)
        return AnnotatedResult(
            result=result,
            metadata={"returned": len(rows), "contract_count": data.get("contract_count", 0)},
        )
