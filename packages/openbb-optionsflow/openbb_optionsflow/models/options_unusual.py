"""Standard ``OptionsUnusual`` model and fetcher for ``openbb_optionsflow``."""

from __future__ import annotations

import math
import re
from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Any, Literal, Union

from openbb_core.provider.abstract.annotated_result import AnnotatedResult
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.standard_models.options_unusual import (
    OptionsUnusualData,
    OptionsUnusualQueryParams,
)
from openbb_core.provider.utils.descriptions import QUERY_DESCRIPTIONS
from pydantic import (
    Field,
    SerializerFunctionWrapHandler,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

from .. import source as optionsflow_source
from ..source import UnusualFlowQuery, market_today_et

_BOOL_SPELLINGS = frozenset({"true", "false"})
DEFAULT_LOOKBACK_DAYS = 7
#: Accepts positive minute-window granularities only (``5min``/``5Min``/``10Min``);
#: Hot Contract alerts are selected via ``alert_kind='hot'``, never via ``interval_type``.
_MINUTE_INTERVAL_PATTERN = re.compile(r"^[1-9]\d*min$")
ALERT_KIND_DESCRIPTION = (
    "Which Unusual Whales alert category to return: 'interval' (default; minute-window aggregation "
    "alerts such as '5Min') or 'hot' (Hot Contract alerts). Mutually exclusive by design - the same "
    "trade is usually posted as both, so there is no combined mode."
)


def _reject_non_string_symbol(value: Any) -> str:
    return (
        f"symbol must be a string, got {type(value).__name__}: {value!r}. "
        "On the CLI, quote pure digits like --symbol '\"<value>\"' (or pass it through --batch)"
    )


class OptionsflowUnusualQueryParams(OptionsUnusualQueryParams):
    """Unusual options flow query backed by PostgreSQL ``options_flow``."""

    start_date: date_type | None = Field(
        default=None,
        description=(
            QUERY_DESCRIPTIONS.get("start_date", "Start date of the data, in YYYY-MM-DD format.")
            + " Interpreted as an America/New_York trading date (defaults to 7 days before end_date)."
        ),
    )
    end_date: date_type | None = Field(
        default=None,
        description=(
            QUERY_DESCRIPTIONS.get("end_date", "End date of the data, in YYYY-MM-DD format.")
            + " Interpreted as an America/New_York trading date (defaults to America/New_York today)."
        ),
    )
    expiration: date_type | None = Field(
        default=None,
        description="Filter by exact option contract expiration date (YYYY-MM-DD).",
    )
    #: Plain ``str`` annotations on case-insensitive enum filters let OpenBB
    #: Core's ``filter_inputs`` pass mixed-case spellings (``'C'``/``'CALL'``,
    #: ``'bid'``/``'ASK'``, ``'Bullish'``) through to our validators instead of
    #: rejecting them before ``transform_query`` runs.
    option_type: str | None = Field(
        default=None,
        description="Option contract type: 'call' or 'put' (also accepts 'C' or 'P', case-insensitive).",
    )
    side: str | None = Field(
        default=None,
        description=(
            "Filter by where the trade prints relative to the spread: "
            "'Bid' (seller-aggressor) or 'Ask' (buyer-aggressor), case-insensitive."
        ),
    )
    sentiment: str | None = Field(
        default=None,
        description=(
            "Filter by inferred directional sentiment pushed down to SQL: "
            "'bullish' (Call@Ask or Put@Bid) or 'bearish' (Call@Bid or Put@Ask), case-insensitive."
        ),
    )
    min_premium: Union[float, bool, None] = Field(
        default=None,
        ge=0,
        description="Minimum total option premium in USD (>= 0).",
    )
    min_vol_oi: Union[float, bool, None] = Field(
        default=None,
        ge=0,
        description="Minimum volume-to-open-interest ratio (>= 0).",
    )
    dte_min: Union[int, bool, None] = Field(
        default=None,
        ge=0,
        description="Minimum days to expiration at trade time (>= 0).",
    )
    dte_max: Union[int, bool, None] = Field(
        default=None,
        ge=0,
        description="Maximum days to expiration at trade time (>= 0).",
    )
    max_multileg_percent: Union[float, bool, None] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Maximum multi-leg volume share as a decimal ratio in [0.0, 1.0] (e.g. 0.1 for <= 10%).",
    )
    interval_type: str | None = Field(
        default=None,
        description=(
            "Minute-window alert granularity to filter on, e.g. '5Min' (input accepts '5min'/'5Min', "
            "normalized to '<N>Min'; only positive minute windows are valid). Only allowed with the "
            "default alert_kind='interval'; use alert_kind='hot' for Hot Contract alerts."
        ),
    )
    alert_kind: str = Field(
        default="interval",
        description=ALERT_KIND_DESCRIPTION,
    )
    sort_by: Literal["timestamp", "premium", "vol_oi"] = Field(
        default="timestamp",
        description="Sort column: 'timestamp' (default), 'premium', or 'vol_oi'.",
    )
    sort_dir: Literal["desc", "asc"] = Field(
        default="desc",
        description="Sort direction: 'desc' (default) or 'asc'.",
    )
    limit: Union[int, bool] = Field(
        default=50,
        ge=1,
        le=1000,
        description=QUERY_DESCRIPTIONS.get("limit", "The number of data entries to return."),
    )

    @field_validator("symbol", mode="before", check_fields=False)
    @classmethod
    def to_upper(cls, value: Any) -> Any:
        """Strict string-only symbol normalization (replaces inherited ``v.upper()``)."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(_reject_non_string_symbol(value))
        text = value.strip().upper()
        if not text:
            raise ValueError("symbol must contain a ticker")
        return text

    @field_validator("start_date", "end_date", "expiration", mode="before", check_fields=False)
    @classmethod
    def _validate_iso_date(cls, value: Any, info: ValidationInfo) -> Any:
        field = info.field_name or "date"
        if value is None:
            return None
        if isinstance(value, datetime) or isinstance(value, bool):
            raise ValueError(f"{field} must be a YYYY-MM-DD date, got {type(value).__name__}: {value!r}")
        if isinstance(value, date_type):
            return value
        if isinstance(value, str):
            text = value.strip()
            if len(text) == 10 and text[4] == "-" and text[7] == "-":
                try:
                    return date_type.fromisoformat(text)
                except ValueError as exc:
                    raise ValueError(f"{field} is not a valid YYYY-MM-DD date: {value!r}") from exc
            raise ValueError(f"{field} must be in YYYY-MM-DD format, got {value!r}")
        raise ValueError(f"{field} must be a YYYY-MM-DD date string, got {type(value).__name__}: {value!r}")

    @field_validator("option_type", mode="before", check_fields=False)
    @classmethod
    def _validate_option_type(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(f"option_type must be a string ('call'/'put' or 'C'/'P'), got {type(value).__name__}")
        text = value.strip().lower()
        if text in ("call", "c"):
            return "call"
        if text in ("put", "p"):
            return "put"
        raise ValueError(f"option_type must be 'call' or 'put' (or 'C'/'P'), got {value!r}")

    @field_validator("side", mode="before", check_fields=False)
    @classmethod
    def _validate_side(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(f"side must be a string ('Bid' or 'Ask'), got {type(value).__name__}")
        text = value.strip().lower()
        if text == "bid":
            return "Bid"
        if text == "ask":
            return "Ask"
        raise ValueError(f"side must be 'Bid' or 'Ask' (case-insensitive), got {value!r}")

    @field_validator("sentiment", mode="before", check_fields=False)
    @classmethod
    def _validate_sentiment(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(f"sentiment must be a string ('bullish' or 'bearish'), got {type(value).__name__}")
        text = value.strip().lower()
        if text in ("bullish", "bearish"):
            return text
        raise ValueError(f"sentiment must be 'bullish' or 'bearish' (case-insensitive), got {value!r}")

    @field_validator("interval_type", mode="before", check_fields=False)
    @classmethod
    def _validate_interval_type(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                f"interval_type must be a minute-window string (e.g. '5Min' or '10Min'), "
                f"got {type(value).__name__}: {value!r}"
            )
        text = value.strip()
        if not text:
            raise ValueError("interval_type must be a non-empty string")
        normalized = text.lower()
        if normalized in ("hot", "all"):
            raise ValueError(
                f"interval_type does not accept {text!r}: Hot Contract alerts are selected with "
                "alert_kind='hot' (interval_type only filters minute-window granularities such as '5Min')"
            )
        if not _MINUTE_INTERVAL_PATTERN.match(normalized):
            raise ValueError(
                f"interval_type must be a positive minute-window granularity like '5Min' (got {value!r}); "
                "use alert_kind='hot' for Hot Contract alerts"
            )
        return f"{int(normalized.removesuffix('min'))}Min"

    @field_validator("alert_kind", mode="before", check_fields=False)
    @classmethod
    def _validate_alert_kind(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                f"alert_kind must be 'interval' or 'hot' (case-insensitive string), "
                f"got {type(value).__name__}: {value!r}"
            )
        text = value.strip().lower()
        if text == "all" or text not in ("interval", "hot"):
            raise ValueError(
                f"alert_kind must be 'interval' or 'hot' (case-insensitive), got {value!r}; "
                "there is no combined mode because the same trade is usually posted as both alert kinds"
            )
        return text

    @field_validator(
        "min_premium",
        "min_vol_oi",
        "dte_min",
        "dte_max",
        "max_multileg_percent",
        "limit",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def _reject_bool_and_nonfinite(cls, value: Any, info: ValidationInfo) -> Any:
        field = info.field_name or "value"
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError(f"{field} must be a number, not a bool")
        if isinstance(value, str) and value.strip().lower() in _BOOL_SPELLINGS:
            raise ValueError(f"{field} must be a number, not a bool: {value!r}")
        if field in ("min_premium", "min_vol_oi", "max_multileg_percent") and isinstance(value, (str, int, float)):
            try:
                num = float(value)
            except ValueError as exc:
                raise ValueError(f"{field} must be a finite number, got {value!r}") from exc
            if not math.isfinite(num):
                raise ValueError(f"{field} must be a finite number")
            if field == "max_multileg_percent" and (num < 0.0 or num > 1.0):
                raise ValueError("max_multileg_percent must be a decimal ratio between 0.0 and 1.0 (e.g. 0.1 for 10%)")
            return num
        return value

    @field_validator(
        "min_premium",
        "min_vol_oi",
        "dte_min",
        "dte_max",
        "max_multileg_percent",
        "limit",
        mode="after",
        check_fields=False,
    )
    @classmethod
    def _reject_bool_after(cls, value: Any, info: ValidationInfo) -> Any:
        if isinstance(value, bool):
            raise ValueError(f"{info.field_name} must be a number, not a bool")
        return value

    @model_validator(mode="after")
    def _populate_window_and_check_ranges(self) -> OptionsflowUnusualQueryParams:
        end = self.end_date if self.end_date is not None else market_today_et()
        start = self.start_date if self.start_date is not None else (end - timedelta(days=DEFAULT_LOOKBACK_DAYS))
        if start > end:
            raise ValueError("start_date cannot be after end_date.")
        self.start_date = start
        self.end_date = end

        if self.dte_min is not None and self.dte_max is not None and self.dte_min > self.dte_max:
            raise ValueError(f"dte_min {self.dte_min} is greater than dte_max {self.dte_max}")
        if self.alert_kind == "hot" and self.interval_type is not None:
            raise ValueError(
                "interval_type cannot be combined with alert_kind='hot'; "
                "use alert_kind='interval' to filter by minute-window granularity"
            )
        return self


class OptionsflowUnusualData(OptionsUnusualData):
    """One unusual options flow alert record from ``options_flow``."""

    trade_timestamp: datetime = Field(description="UTC timestamp of the options flow alert.")
    expiration: date_type = Field(description="Option contract expiration date (YYYY-MM-DD).")
    strike: float = Field(description="Option strike price.")
    option_type: Literal["call", "put"] = Field(description="Option contract type: 'call' or 'put'.")
    side: Literal["Bid", "Ask"] = Field(
        description=(
            "Where the trade prints relative to the spread: "
            "'Bid' = seller-aggressor side, 'Ask' = buyer-aggressor side."
        ),
    )
    sentiment: Literal["bullish", "bearish", "neutral"] = Field(
        description="Inferred directional sentiment (Call@Ask or Put@Bid = bullish; Call@Bid or Put@Ask = bearish).",
    )
    average_price: float = Field(description="Average fill price per share in USD.")
    total_value: float = Field(description="Total option premium value in USD.")
    dte: int = Field(description="Days to expiration at trade time.")
    interval_volume: int = Field(
        description=(
            "Volume behind the alert: the alert window volume for alert_kind='interval' rows "
            "(e.g. the 5-minute window volume for '5Min'), and the contract's cumulative daily "
            "overall volume for alert_kind='hot' (Hot Contract) rows."
        )
    )
    open_interest: int = Field(description="Open interest at trade time.")
    vol_oi: float = Field(description="Volume-to-open-interest ratio.")
    otm_percent: float = Field(description="Out-of-the-money distance as a decimal ratio (e.g. 0.10 = 10%).")
    bid_percent: int = Field(description="Share of flow executed on the bid side, as an integer percentage (0-100).")
    ask_percent: int = Field(description="Share of flow executed on the ask side, as an integer percentage (0-100).")
    multileg_percent: float = Field(description="Multi-leg volume share as a decimal ratio (e.g. 0.125 = 12.5%).")
    alert_kind: Literal["interval", "hot"] = Field(
        default="interval",
        description=(
            "Alert category: 'interval' for minute-window aggregation alerts (interval_type holds the "
            "window granularity, e.g. '5Min') or 'hot' for Hot Contract alerts (interval_type is absent)."
        ),
    )
    interval_type: str | None = Field(
        default=None,
        description=(
            "Alert aggregation window granularity (e.g. '5Min'); only present on alert_kind='interval' "
            "rows and omitted from serialized output otherwise."
        ),
    )
    source: str = Field(default="optionsflow", description="Data source identifier.")

    @model_validator(mode="after")
    def _enforce_alert_kind_consistency(self) -> OptionsflowUnusualData:
        """Keep alert_kind and interval_type consistent on every record."""
        if self.alert_kind == "hot":
            # A hot row must not carry the multiplexed DB column value.
            self.interval_type = None
        else:
            cleaned = (self.interval_type or "").strip()
            if not cleaned or cleaned.lower() == "hot":
                raise ValueError(
                    "alert_kind='interval' requires a non-empty minute-window interval_type (not 'Hot'), "
                    f"got {self.interval_type!r}"
                )
            self.interval_type = cleaned
        return self

    @model_serializer(mode="wrap")
    def _omit_interval_type_when_absent(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Drop interval_type from serialized output unless an interval row carries it.

        A plain ``interval_type: str | None = None`` field would otherwise serialize as
        ``"interval_type": null`` on hot rows (model_dump/model_dump_json/OBBject.to_df);
        popping it here keeps hot rows free of the key everywhere.
        """
        serialized = dict(handler(self))
        if self.alert_kind == "hot" or self.interval_type is None:
            serialized.pop("interval_type", None)
            serialized.pop("intervalType", None)  # camelCase extra key from Data's alias generator
        return serialized

    @field_validator("contract_symbol", mode="before", check_fields=False)
    @classmethod
    def normalize_contract_symbol(cls, value: str) -> str:
        """Ensure compact whitespace-free OCC contract symbol."""
        return str(value).replace(" ", "").upper()


class OptionsflowUnusualFetcher(Fetcher[OptionsflowUnusualQueryParams, list[OptionsflowUnusualData]]):
    """Fetcher for ``derivatives.options.unusual --provider optionsflow``."""

    require_credentials = False

    @staticmethod
    def transform_query(params: dict[str, Any]) -> OptionsflowUnusualQueryParams:
        return OptionsflowUnusualQueryParams(**params)

    @staticmethod
    async def aextract_data(
        query: OptionsflowUnusualQueryParams,
        credentials: dict[str, str] | None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        del kwargs
        assert query.start_date is not None and query.end_date is not None
        client = optionsflow_source.get_source(credentials)
        request = UnusualFlowQuery(
            start_date=query.start_date,
            end_date=query.end_date,
            symbol=query.symbol,
            option_type=query.option_type,  # type: ignore[arg-type]
            side=query.side,  # type: ignore[arg-type]
            sentiment=query.sentiment,  # type: ignore[arg-type]
            expiration=query.expiration,
            min_premium=float(query.min_premium) if query.min_premium is not None else None,
            min_vol_oi=float(query.min_vol_oi) if query.min_vol_oi is not None else None,
            dte_min=int(query.dte_min) if query.dte_min is not None else None,
            dte_max=int(query.dte_max) if query.dte_max is not None else None,
            max_multileg_percent=(
                float(query.max_multileg_percent) if query.max_multileg_percent is not None else None
            ),
            alert_kind=query.alert_kind,  # type: ignore[arg-type]
            interval_type=query.interval_type,
            sort_by=query.sort_by,
            sort_dir=query.sort_dir,
            limit=int(query.limit),
        )
        return await client.fetch_unusual(request)

    @staticmethod
    def transform_data(
        query: OptionsflowUnusualQueryParams,
        data: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AnnotatedResult[list[OptionsflowUnusualData]]:
        del kwargs
        assert query.start_date is not None and query.end_date is not None
        records = [OptionsflowUnusualData.model_validate(item) for item in data]
        metadata = {
            "returned": len(records),
            "limit": int(query.limit),
            "start_date": query.start_date.isoformat(),
            "end_date": query.end_date.isoformat(),
            "sort_by": query.sort_by,
            "sort_dir": query.sort_dir,
            "alert_kind": query.alert_kind,
        }
        if query.interval_type is not None:
            metadata["interval_type"] = query.interval_type
        return AnnotatedResult(result=records, metadata=metadata)
