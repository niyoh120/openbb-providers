"""Official OpenBB V5 ``openbb-etf`` standard-model fetchers backed by HiThink Fund REST API."""

from __future__ import annotations

from typing import Any, Literal

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.etf_historical import (
    EtfHistoricalData as StandardEtfHistoricalData,
)
from openbb_core.provider.standard_models.etf_historical import (
    EtfHistoricalQueryParams as StandardEtfHistoricalQueryParams,
)
from openbb_core.provider.standard_models.etf_holdings import (
    EtfHoldingsData as StandardEtfHoldingsData,
)
from openbb_core.provider.standard_models.etf_holdings import (
    EtfHoldingsQueryParams as StandardEtfHoldingsQueryParams,
)
from openbb_core.provider.standard_models.etf_info import (
    EtfInfoData as StandardEtfInfoData,
)
from openbb_core.provider.standard_models.etf_info import (
    EtfInfoQueryParams as StandardEtfInfoQueryParams,
)
from openbb_core.provider.standard_models.etf_search import (
    EtfSearchData as StandardEtfSearchData,
)
from openbb_core.provider.standard_models.etf_search import (
    EtfSearchQueryParams as StandardEtfSearchQueryParams,
)
from openbb_core.provider.standard_models.etf_sectors import (
    EtfSectorsData as StandardEtfSectorsData,
)
from openbb_core.provider.standard_models.etf_sectors import (
    EtfSectorsQueryParams as StandardEtfSectorsQueryParams,
)
from pydantic import Field, field_validator

from ..errors import HithinkParameterError
from ..symbols import (
    ms_to_shanghai_date,
    normalize_thscode,
    optional_float,
    optional_int,
    require_string_query,
    resolve_ms_window,
)
from ..transport import EnvelopeResult, fetch_hithink
from .base import extract_envelope_metadata, extract_records

DEFAULT_FUND_ASSET_TYPES = "fund-etf,fund-lof,fund-otc,fund-reits"


# --------------------------------------------------------------------------- #
# 17. etf.search -> GET /api/meta/tickers/search
# --------------------------------------------------------------------------- #


class HithinkEtfSearchQueryParams(StandardEtfSearchQueryParams):
    """Search ETF / LOF / OTC mutual fund / REITs tickers on HiThink."""

    __json_schema_extra__ = {"asset_type": {"multiple_items_allowed": True}}

    asset_type: str | None = Field(
        default=DEFAULT_FUND_ASSET_TYPES,
        description="Comma-separated fund asset_type values (default: fund-etf,fund-lof,fund-otc,fund-reits).",
    )
    limit: int | None = Field(default=20, ge=1, le=200, description="Maximum search results.")

    @field_validator("query", mode="before")
    @classmethod
    def _query_string(cls, value: Any) -> Any:
        """Reject non-string queries with the CLI pure-digit quoting hint."""
        return require_string_query(value, field_name="query")


class HithinkEtfSearchData(StandardEtfSearchData):
    """Fund / ETF search result."""


class HithinkEtfSearchFetcher(Fetcher[HithinkEtfSearchQueryParams, HithinkEtfSearchData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEtfSearchQueryParams:
        return HithinkEtfSearchQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkEtfSearchQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        q = (query.query or "").strip()
        if not q:
            raise HithinkParameterError("query must not be empty for etf.search")
        return await fetch_hithink(
            "/api/meta/tickers/search",
            {"q": q, "asset_type": query.asset_type, "limit": query.limit},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkEtfSearchQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkEtfSearchData]]:
        del query, kwargs
        rows = extract_records(data, items_mode="item", path="/api/meta/tickers/search")
        records = [
            HithinkEtfSearchData.model_validate(
                {
                    **row,
                    "symbol": str(row.get("thscode")),
                    "name": row.get("name"),
                    "source": "hithink",
                }
            )
            for row in rows
            if row.get("thscode")
        ]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 18. etf.info -> GET /api/fund/profile/detail
# --------------------------------------------------------------------------- #


class HithinkEtfInfoQueryParams(StandardEtfInfoQueryParams):
    """Fund / ETF profile detail."""

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="symbol")


class HithinkEtfInfoData(StandardEtfInfoData):
    """Fund / ETF profile detail row."""


class HithinkEtfInfoFetcher(Fetcher[HithinkEtfInfoQueryParams, HithinkEtfInfoData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEtfInfoQueryParams:
        return HithinkEtfInfoQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkEtfInfoQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        return await fetch_hithink(
            "/api/fund/profile/detail",
            {"thscode": query.symbol},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkEtfInfoQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkEtfInfoData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/fund/profile/detail")
        records: list[HithinkEtfInfoData] = []
        for row in rows:
            estab = ms_to_shanghai_date(row.get("estab_date"))
            records.append(
                HithinkEtfInfoData.model_validate(
                    {
                        **row,
                        "symbol": str(row.get("thscode") or query.symbol),
                        "name": str(row.get("fund_name") or row.get("thscode") or query.symbol),
                        "issuer": row.get("mgmt_name"),
                        "inception_date": estab.isoformat() if estab is not None else None,
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 19. etf.historical -> GET /api/fund/market/historical
# --------------------------------------------------------------------------- #


class HithinkEtfHistoricalQueryParams(StandardEtfHistoricalQueryParams):
    """Exchange-traded fund (ETF/LOF) forward-adjusted daily K-line bars."""

    interval: Literal["1d"] = Field(default="1d", description="Daily bars only ('1d').")

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="symbol")


class HithinkEtfHistoricalData(StandardEtfHistoricalData):
    """ETF / LOF daily OHLCV bar (nullable OHLC/volume)."""

    open: float | None = Field(default=None, description="Opening price.")
    high: float | None = Field(default=None, description="High price.")
    low: float | None = Field(default=None, description="Low price.")
    close: float | None = Field(default=None, description="Closing price.")
    volume: int | float | None = Field(default=None, description="Trading volume.")


class HithinkEtfHistoricalFetcher(Fetcher[HithinkEtfHistoricalQueryParams, HithinkEtfHistoricalData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEtfHistoricalQueryParams:
        return HithinkEtfHistoricalQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkEtfHistoricalQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        start_ms, end_ms = resolve_ms_window(query.start_date, query.end_date, default_days=365, max_years=5)
        return await fetch_hithink(
            "/api/fund/market/historical",
            {
                "thscode": query.symbol,
                "interval": query.interval,
                "start": start_ms,
                "end": end_ms,
            },
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkEtfHistoricalQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkEtfHistoricalData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/fund/market/historical")
        records: list[HithinkEtfHistoricalData] = []
        for row in rows:
            bar_date = ms_to_shanghai_date(row.get("date_ms"))
            if bar_date is None:
                continue
            records.append(
                HithinkEtfHistoricalData.model_validate(
                    {
                        "date": bar_date,
                        "open": optional_float(row.get("open_price")),
                        "high": optional_float(row.get("high_price")),
                        "low": optional_float(row.get("low_price")),
                        "close": optional_float(row.get("close_price")),
                        "volume": optional_int(row.get("volume")),
                        "amount": optional_float(row.get("turnover")),
                        "symbol": query.symbol,
                        "source": "hithink",
                    }
                )
            )
        records.sort(key=lambda item: item.date)
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 20. etf.holdings -> GET /api/fund/portfolio/holdings
# --------------------------------------------------------------------------- #


class HithinkEtfHoldingsQueryParams(StandardEtfHoldingsQueryParams):
    """Fund / ETF top disclosed holdings."""

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="symbol")


class HithinkEtfHoldingsData(StandardEtfHoldingsData):
    """Fund / ETF disclosed holding row."""


class HithinkEtfHoldingsFetcher(Fetcher[HithinkEtfHoldingsQueryParams, HithinkEtfHoldingsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEtfHoldingsQueryParams:
        return HithinkEtfHoldingsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkEtfHoldingsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        return await fetch_hithink(
            "/api/fund/portfolio/holdings",
            {"thscode": query.symbol},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkEtfHoldingsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkEtfHoldingsData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/fund/portfolio/holdings")
        records = [
            HithinkEtfHoldingsData.model_validate(
                {
                    **row,
                    "symbol": row.get("thscode") or row.get("ticker"),
                    "name": row.get("stock_name"),
                    "weight": optional_float(row.get("hold_ratio")),
                    "market_value": optional_float(row.get("position_capital")),
                    "shares_number": optional_float(row.get("position_count")),
                    "fund_symbol": query.symbol,
                    "source": "hithink",
                }
            )
            for row in rows
        ]
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"fund_symbol": query.symbol, "returned": len(records)}),
        )


# --------------------------------------------------------------------------- #
# 21. etf.sectors -> GET /api/fund/portfolio/industry-allocation
# --------------------------------------------------------------------------- #


class HithinkEtfSectorsQueryParams(StandardEtfSectorsQueryParams):
    """Fund / ETF Shenwan industry allocation."""

    @field_validator("symbol", mode="before")
    @classmethod
    def to_upper(cls, value: Any) -> str:
        return normalize_thscode(value, field_name="symbol")


class HithinkEtfSectorsData(StandardEtfSectorsData):
    """Fund / ETF industry allocation row."""


class HithinkEtfSectorsFetcher(Fetcher[HithinkEtfSectorsQueryParams, HithinkEtfSectorsData]):
    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> HithinkEtfSectorsQueryParams:
        return HithinkEtfSectorsQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: HithinkEtfSectorsQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> EnvelopeResult:
        del kwargs
        return await fetch_hithink(
            "/api/fund/portfolio/industry-allocation",
            {"thscode": query.symbol},
            credentials=credentials,
        )

    @staticmethod
    def transform_data(
        query: HithinkEtfSectorsQueryParams,
        data: EnvelopeResult,
        **kwargs: Any,
    ) -> AnnotatedResult[list[HithinkEtfSectorsData]]:
        del kwargs
        rows = extract_records(data, items_mode="item", path="/api/fund/portfolio/industry-allocation")
        records: list[HithinkEtfSectorsData] = []
        for row in rows:
            sector = row.get("industry_name")
            weight = optional_float(row.get("ratio_pct"))
            if not sector or weight is None:
                continue
            records.append(
                HithinkEtfSectorsData.model_validate(
                    {
                        **row,
                        "symbol": query.symbol,
                        "sector": str(sector),
                        "weight": weight,
                        "source": "hithink",
                    }
                )
            )
        return AnnotatedResult(
            result=records,
            metadata=extract_envelope_metadata(data, extra={"returned": len(records)}),
        )
