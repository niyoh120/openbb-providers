"""Shared dynamic data row and reusable GET endpoint fetcher for openbb_hithink."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, ClassVar, Literal, TypeVar

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from pydantic import ConfigDict, Field

from ..errors import HithinkUpstreamError
from ..transport import EnvelopeResult, fetch_hithink

Q = TypeVar("Q", bound=QueryParams)
D = TypeVar("D", bound=Data)

ItemsMode = Literal["item", "items", "object", "auto"]

#: Top-level envelope metadata keys lifted into ``results_metadata`` alongside ``request_id``.
_META_KEYS = (
    "timestamp",
    "total",
    "pagination",
    "has_more",
    "offset",
    "next_ctime",
    "is_classify",
    "types",
    "market",
    "status",
    "trade_date",
    "date",
    "session",
    "interval",
    "adjust",
    "thscode",
    "ticker",
    "report",
    "date_list",
    "board_type",
    "count",
    "stock_count",
    "auction_phase",
    "data_status",
    "average_item",
    "total_stock_ratio_pct",
    "total_bond_ratio_pct",
    "total_fund_ratio_pct",
    "turnover_rate_pct",
    "stock_ratio_pct",
    "main_industry",
    "concentration_ratio",
)


class HithinkRecordData(Data):
    """Generic HiThink row preserving all upstream fields plus ``source="hithink"``."""

    model_config = ConfigDict(extra="allow")

    source: str = Field(default="hithink", description="Data source identifier.")


def extract_envelope_metadata(
    envelope: EnvelopeResult,
    *,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Collect ``request_id`` and scalar/pagination envelope fields into ``results_metadata``."""
    meta: dict[str, Any] = {}
    if envelope.request_id is not None:
        meta["request_id"] = envelope.request_id
    if isinstance(envelope.data, dict):
        for key in _META_KEYS:
            if key in envelope.data and envelope.data[key] is not None:
                meta[key] = envelope.data[key]
    if extra:
        meta.update(extra)
    return meta


def extract_records(
    envelope: EnvelopeResult,
    *,
    items_mode: ItemsMode = "auto",
    items_key: str | None = None,
    scalar_field: str | None = None,
    path: str = "",
) -> list[dict[str, Any]]:
    """Extract a list of row dicts from HiThink ``EnvelopeResult.data``."""
    data = envelope.data
    if data is None:
        return []
    if isinstance(data, list):
        return _coerce_rows(data, scalar_field=scalar_field, path=path)
    if not isinstance(data, dict):
        raise HithinkUpstreamError(f"HiThink returned unexpected data payload on {path}")

    if items_key is not None:
        raw_list = data.get(items_key)
        if raw_list is None:
            return []
        if not isinstance(raw_list, list):
            raise HithinkUpstreamError(f"HiThink returned non-list '{items_key}' field on {path}")
        return _coerce_rows(raw_list, scalar_field=scalar_field, path=path)

    if items_mode == "object":
        return [dict(data)]

    if items_mode in ("item", "items"):
        raw_list = data.get(items_mode)
        if raw_list is None:
            return []
        if not isinstance(raw_list, list):
            raise HithinkUpstreamError(f"HiThink returned non-list '{items_mode}' field on {path}")
        return _coerce_rows(raw_list, scalar_field=scalar_field, path=path)

    # auto mode: check canonical list keys first, else treat dict as single-object row.
    for key in ("item", "items"):
        if key in data:
            raw_list = data[key]
            if raw_list is None:
                return []
            if not isinstance(raw_list, list):
                raise HithinkUpstreamError(f"HiThink returned non-list '{key}' field on {path}")
            return _coerce_rows(raw_list, scalar_field=scalar_field, path=path)
    return [dict(data)]


def _coerce_rows(rows: list[Any], *, scalar_field: str | None = None, path: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            out.append(dict(row))
        elif scalar_field is not None and isinstance(row, (str, int, float)):
            out.append({scalar_field: row})
        else:
            raise HithinkUpstreamError(f"HiThink returned malformed non-object row on {path}")
    return out


class HithinkEndpointFetcher(Fetcher[Q, D]):
    """Reusable generic Fetcher for HiThink-exclusive ``GET /api/...`` endpoints.

    Subclass as ``class MyFetcher(HithinkEndpointFetcher[MyQuery, HithinkRecordData]):``
    so ``__orig_bases__[0].__args__`` resolves cleanly to ``(MyQuery, HithinkRecordData)``.
    """

    require_credentials = False
    endpoint_path: ClassVar[str] = ""
    items_mode: ClassVar[ItemsMode] = "auto"
    items_key: ClassVar[str | None] = None
    scalar_field: ClassVar[str | None] = None
    param_builder: ClassVar[Callable[[Any], dict[str, Any]] | None] = None

    @classmethod
    def _build_params(cls, query: Q) -> dict[str, Any]:
        if cls.param_builder is not None:
            return cls.param_builder(query)
        return {k: v for k, v in query.model_dump(exclude_none=True).items()}

    @classmethod
    async def aextract_data(
        cls,
        query: Q,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        return await fetch_hithink(cls.endpoint_path, cls._build_params(query), credentials=credentials)

    @classmethod
    def transform_data(
        cls,
        query: Q,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkRecordData]]:
        del query, kwargs
        rows = extract_records(
            data,
            items_mode=cls.items_mode,
            items_key=cls.items_key,
            scalar_field=cls.scalar_field,
            path=cls.endpoint_path,
        )
        records = [HithinkRecordData.model_validate({**row, "source": "hithink"}) for row in rows]
        meta = extract_envelope_metadata(data, extra={"returned": len(records)})
        return AnnotatedResult(result=records, metadata=meta)
