"""Single-source unusual options flow provider backed by PostgreSQL ``options_flow``.

Registered through the ``openbb_provider_extension`` entry point
(``optionsflow``), serving the official OpenBB V5 shared route
``derivatives.options.unusual`` (standard model ``OptionsUnusual``).
"""

from __future__ import annotations

from openbb_core.provider.abstract.provider import Provider

from .config import (
    COMPAT_DATABASE_URL_ENV,
    DATABASE_URL_CREDENTIAL,
    DATABASE_URL_ENV,
    OptionsflowSettings,
    is_valid_database_url,
    normalize_database_url,
    optionsflow_settings,
)
from .errors import (
    OptionsflowConfigError,
    OptionsflowError,
    OptionsflowUpstreamError,
)
from .models import (
    OptionsflowUnusualData,
    OptionsflowUnusualFetcher,
    OptionsflowUnusualQueryParams,
)
from .source import (
    OptionsflowSource,
    UnusualFlowQuery,
    build_contract_symbol,
    build_unusual_sql,
    et_day_utc_bounds,
    get_source,
    infer_sentiment,
    market_today_et,
    normalize_flow_row,
)

provider = Provider(
    name="optionsflow",
    description="Single source: unusual options flow alerts backed by PostgreSQL options_flow storage.",
    credentials=["database_url"],
    fetcher_dict={
        "OptionsUnusual": OptionsflowUnusualFetcher,
    },
)

__all__ = [
    "COMPAT_DATABASE_URL_ENV",
    "DATABASE_URL_CREDENTIAL",
    "DATABASE_URL_ENV",
    "OptionsflowConfigError",
    "OptionsflowError",
    "OptionsflowSettings",
    "OptionsflowSource",
    "OptionsflowUnusualData",
    "OptionsflowUnusualFetcher",
    "OptionsflowUnusualQueryParams",
    "OptionsflowUpstreamError",
    "UnusualFlowQuery",
    "build_contract_symbol",
    "build_unusual_sql",
    "et_day_utc_bounds",
    "get_source",
    "infer_sentiment",
    "is_valid_database_url",
    "market_today_et",
    "normalize_database_url",
    "normalize_flow_row",
    "optionsflow_settings",
    "provider",
]
