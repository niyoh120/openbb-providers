"""Read-only SQL against the CV ``options_snapshots`` DuckDB table.

CV's ``/query`` enforces ``only SELECT and WITH queries are allowed``
server-side (DDL/DML/DESCRIBE answer HTTP 400), so the SQL is passed straight
through without a local allowlist. Each result row becomes one record whose
columns are the SQL output (dynamic schema); server counts and truncation
flags ride in metadata. Empty strings are meaningful values here (an
expression can produce them on purpose) and are preserved.
"""

from __future__ import annotations

from typing import Any

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import Field

from ..errors import ConvexValueError
from ..options import fetch_query
from ..transport import command_scope


class ConvexvalueOptionsQueryQueryParams(QueryParams):
    """Read-only SQL query against ``options_snapshots``."""

    sql: str = Field(
        description="Read-only SELECT or WITH query against options_snapshots. DDL/DML are rejected server-side."
    )
    max_rows: int = Field(default=5000, ge=1, le=50000, description="Result row cap (server-side).")


class ConvexvalueOptionsQueryData(Data):
    """One row of a query result; columns are dynamic (depend on the SQL)."""

    model_config = {"extra": "allow"}


class ConvexvalueOptionsQueryFetcher(Fetcher[ConvexvalueOptionsQueryQueryParams, list[ConvexvalueOptionsQueryData]]):
    """Fetch one SQL result set from CV."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> ConvexvalueOptionsQueryQueryParams:
        return ConvexvalueOptionsQueryQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: ConvexvalueOptionsQueryQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del kwargs
        with command_scope(credentials):
            return await fetch_query(query.sql, max_rows=query.max_rows)

    @staticmethod
    def transform_data(
        query: ConvexvalueOptionsQueryQueryParams,
        data: dict[str, Any],
        **kwargs: Any,
    ) -> AnnotatedResult[list[ConvexvalueOptionsQueryData]]:
        del query, kwargs
        if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
            raise ConvexValueError("ConvexValue query returned unexpected response shape")
        rows: list[Any] = data["rows"]
        # Every row must be an object: anything else is a malformed response,
        # never a silently dropped row (the reported count must match the rows).
        bad = [row for row in rows if not isinstance(row, dict)]
        if bad:
            raise ConvexValueError(f"ConvexValue query returned {len(bad)} malformed row(s)")
        records = [ConvexvalueOptionsQueryData.model_validate(row) for row in rows]
        metadata = {
            "returned": len(records),
            "row_count": int(data.get("row_count", len(rows))),
            "truncated": bool(data.get("truncated", False)),
            "elapsed_ms": data.get("elapsed_ms"),
        }
        return AnnotatedResult(result=records, metadata=metadata)
