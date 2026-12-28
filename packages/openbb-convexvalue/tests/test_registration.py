"""Registration and the POST routes (official CLI / server batch entry point).

The model-based route set is resolved from the installed entry points, so the
full route table is asserted by the end-to-end CLI check; here the invariants
that hold from the source tree are checked.
"""

from __future__ import annotations

import openbb_convexvalue
import pytest
from openbb_convexvalue.models.option_query import ConvexvalueOptionsQueryQueryParams
from openbb_convexvalue.models.option_screener import ConvexvalueOptionsScreenerQueryParams
from openbb_convexvalue.routes import query, router, screen
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams

from .conftest import json_response


def test_provider_registers_the_shared_and_cv_only_models():
    assert openbb_convexvalue.provider.name == "convexvalue"
    assert openbb_convexvalue.provider.credentials == ["convexvalue_api_key", "convexvalue_api_base_url"]
    fetcher_dict = openbb_convexvalue.provider.fetcher_dict
    keys = list(fetcher_dict)
    # Structure only: no full-set equality (the registry grows batch by batch).
    assert keys, "fetcher_dict must not be empty"
    assert all(isinstance(key, str) and key for key in keys), "every key must be a non-empty str"
    assert len(set(keys)) == len(keys), "no key may repeat"
    values = [fetcher_dict[key] for key in keys]
    assert all(isinstance(value, type) and issubclass(value, Fetcher) for value in values), (
        "every value must be a Fetcher subclass"
    )
    # Structural split, no enumerated key sets: every fetcher whose query
    # params subclass an official openbb_core.provider.standard_models.*
    # QueryParams is a shared-model key (never Convexvalue-prefixed); every
    # CV-only key carries the Convexvalue prefix and never subclasses the
    # official standard models.
    for key, fetcher in fetcher_dict.items():
        inherits_standard = any(
            cls.__module__.startswith("openbb_core.provider.standard_models.")
            for cls in fetcher.query_params_type.__mro__
        )
        assert issubclass(fetcher.query_params_type, QueryParams), "query_params_type must subclass QueryParams"
        assert issubclass(fetcher.data_type, Data), "data_type must subclass Data"
        assert key.startswith("Convexvalue") != inherits_standard
    # The Batch-1 consolidation retired these CV-only models for good.
    removed = {
        "ConvexvalueNewsPressReleases",
        "ConvexvalueNewsForex",
        "ConvexvalueNewsCrypto",
        "ConvexvalueNewsArticles",
        "ConvexvalueOwnershipHolders",
    }
    assert not removed & set(keys)


def test_route_shape():
    # Model-based routes register only once the entry points are installed, so
    # this asserts the invariant in both states: query and screen are POST
    # (their bodies carry SQL / structured filters past GET parameter
    # validation), reads are GET. The enumerated path set is deliberately not
    # asserted; the full route table is checked by the end-to-end CLI run.
    from openbb_core.app.route_iter import iter_api_routes

    routes = {route.path: route.methods for route in iter_api_routes(router.api_router)}
    assert routes["/options/query"] == {"POST"}
    assert routes["/options/screen"] == {"POST"}
    post_routes = {"/options/query", "/options/screen"}
    assert all(methods == {"GET"} for path, methods in routes.items() if path not in post_routes)


@pytest.mark.anyio
async def test_post_screen_route_accepts_the_structured_body(wire):
    wire.add(
        "/api/data/screen",
        json_response({"columns": ["ticker"], "rows": [["O:SPY260918C00600000"]], "row_count": 1}),
    )
    params = ConvexvalueOptionsScreenerQueryParams(
        underlying_symbol="SPY",
        extra_filters=[{"field": "open_interest", "op": "gte", "value": 4}],
        columns=["ticker"],
    )

    result = await screen(params)

    assert result.provider == "convexvalue"
    assert result.results[0].ticker == "O:SPY260918C00600000"
    assert result.extra["results_metadata"]["row_count"] == 1
    assert wire.requests[0]["body"]["filters"] == [
        {"field": "underlying_ticker", "op": "eq", "value": "SPY"},
        {"field": "open_interest", "op": "gte", "value": 4},
    ]


@pytest.mark.anyio
async def test_post_query_route_accepts_sql_with_commas_and_semicolon(wire):
    wire.add(
        "/api/data/query",
        json_response(
            {
                "rows": [{"underlying_ticker": "SPY", "total_oi": 1_230_000}],
                "row_count": 1,
                "truncated": False,
                "elapsed_ms": 12,
            }
        ),
    )
    sql = "SELECT underlying_ticker, SUM(open_interest) AS total_oi FROM options_snapshots GROUP BY 1;"

    result = await query(ConvexvalueOptionsQueryQueryParams(sql=sql, max_rows=5))

    assert result.provider == "convexvalue"
    # Dynamic columns survive: the row's raw SQL output columns are the record.
    assert result.results[0].underlying_ticker == "SPY"
    assert result.results[0].total_oi == 1_230_000
    assert result.extra["results_metadata"]["row_count"] == 1
    # The upstream body carries the SQL verbatim, commas and trailing semicolon included.
    assert wire.requests[0]["path"] == "/api/data/query"
    assert wire.requests[0]["body"] == {"sql": sql, "max_rows": 5}


def test_routes_carry_domain_qualified_operation_ids_without_duplicates():
    """Regression: OpenBB's fallback operation id keys on the defining module
    + function name only, ignoring include prefixes. Every registered route
    carries an explicit ``convexvalue_{domain}_{name}`` id matching its path,
    all ids are unique, and no ``convexvalue_routes_<name>`` fallback remains.
    The POST routes (query/screen) always register; model-based GET routes
    appear once the entry points are installed."""
    from openbb_core.app.route_iter import iter_api_routes

    routes = list(iter_api_routes(router.api_router))
    assert len(routes) >= 2

    operation_ids = set()
    for route in routes:
        operation_id = getattr(route, "original_route", route).operation_id
        assert operation_id == f"convexvalue{route.path.replace('/', '_')}", (route.path, operation_id)
        assert "routes" not in operation_id, operation_id
        assert operation_id not in operation_ids, f"duplicate operation_id {operation_id!r}"
        operation_ids.add(operation_id)
    assert {"convexvalue_options_query", "convexvalue_options_screen"} <= operation_ids


def test_full_openapi_schema_has_unique_operation_ids_and_no_duplicate_warnings():
    """End-to-end: app.openapi() emits zero "Duplicate Operation ID" warnings
    and every operationId across the whole schema is unique; the convexvalue
    exclusive ids appear in their expected form."""
    import warnings

    from openbb_core.api.rest_api import app

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        schema = app.openapi()

    duplicates = [str(x.message) for x in caught if "Duplicate Operation ID" in str(x.message)]
    assert not duplicates, duplicates

    operation_ids = [
        operation["operationId"]
        for path in schema["paths"].values()
        for operation in path.values()
        if isinstance(operation, dict) and "operationId" in operation
    ]
    assert len(operation_ids) == len(set(operation_ids)), "duplicate operationIds in schema"
    assert any(path.startswith("/api/v1/convexvalue/") for path in schema["paths"])
    assert "convexvalue_options_query" in operation_ids
    assert "convexvalue_options_screen" in operation_ids
