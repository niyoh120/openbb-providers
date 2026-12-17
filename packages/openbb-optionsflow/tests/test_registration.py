"""Registration invariants and end-to-end ``obb.derivatives.options.unusual`` routing tests."""

from __future__ import annotations

from datetime import date

import openbb_optionsflow as optionsflow_module
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from openbb_core.provider.standard_models.options_unusual import (
    OptionsUnusualData,
    OptionsUnusualQueryParams,
)


def test_provider_registers_options_unusual_standard_model() -> None:
    provider = optionsflow_module.provider
    assert provider.name == "optionsflow"
    assert provider.credentials == ["optionsflow_database_url"]
    fetcher_dict = provider.fetcher_dict
    assert set(fetcher_dict) == {"OptionsUnusual"}
    fetcher = fetcher_dict["OptionsUnusual"]
    assert isinstance(fetcher, type) and issubclass(fetcher, Fetcher)
    assert issubclass(fetcher.query_params_type, QueryParams)
    assert issubclass(fetcher.query_params_type, OptionsUnusualQueryParams)
    assert issubclass(fetcher.data_type, Data)
    assert issubclass(fetcher.data_type, OptionsUnusualData)


def test_no_core_extension_namespace_is_mounted() -> None:
    """``derivatives.options.unusual`` rides the official shared router; no custom namespace."""
    from importlib.metadata import entry_points

    core_eps = {
        ep.name for ep in entry_points(group="openbb_core_extension") if ep.value.startswith("openbb_optionsflow")
    }
    assert core_eps == set()


def test_source_accepts_openbb_credentials_and_env_fallback(monkeypatch) -> None:
    from openbb_optionsflow import source as optionsflow_source

    # 1. Explicit OpenBB credentials dict wins over the process environment
    monkeypatch.setenv("OPTIONSFLOW_DATABASE_URL", "postgres://u:p@env.db:5432/options")
    client = optionsflow_source.get_source(
        {"optionsflow_database_url": "postgresql+asyncpg://u:p@127.0.0.1:5432/finance"}
    )
    assert client.enabled is True
    assert client.dsn == "postgresql://u:p@127.0.0.1:5432/finance"

    # 2. OPTIONSFLOW_DATABASE_URL resolves when no credentials are passed
    client_env = optionsflow_source.get_source()
    assert client_env.enabled is True
    assert client_env.dsn == "postgres://u:p@env.db:5432/options"


def test_obb_derivatives_options_unusual_route_end_to_end(pg_wire) -> None:
    """After openbb-build, obb.derivatives.options.unusual routes to optionsflow."""
    from openbb import obb

    if not hasattr(obb.derivatives.options, "unusual"):
        # Static build has not been regenerated yet in this process; skip until openbb-build runs.
        import pytest

        pytest.skip("openbb-build has not registered derivatives.options.unusual yet")

    res = obb.derivatives.options.unusual(
        provider="optionsflow",
        symbol="tsla",
        option_type="C",
        sentiment="bullish",
        start_date="2026-04-20",
        end_date="2026-04-27",
    )
    assert res.provider == "optionsflow"
    assert len(res.results) == 1
    row = res.results[0]
    assert isinstance(row, OptionsUnusualData)
    assert row.underlying_symbol == "TSLA"
    assert row.contract_symbol == "TSLA260516C00300000"
    assert row.option_type == "call"
    assert row.side == "Ask"
    assert row.sentiment == "bullish"
    assert row.expiration == date(2026, 5, 16)
    assert row.total_value == 980000.0
    assert row.average_price == 12.34
    assert row.alert_kind == "interval"
    assert row.interval_type == "5Min"
    assert row.source == "optionsflow"
    assert res.extra["results_metadata"] == {
        "returned": 1,
        "limit": 50,
        "start_date": "2026-04-20",
        "end_date": "2026-04-27",
        "sort_by": "timestamp",
        "sort_dir": "desc",
        "alert_kind": "interval",
    }
    assert len(pg_wire.calls) == 1
    assert pg_wire.calls[0].closed is True
    assert "LOWER(interval_type) <> 'hot'" in pg_wire.calls[0].sql
    df = res.to_df()
    assert not df.empty
    assert "contract_symbol" in df.columns or df.index.name == "contract_symbol"


def test_obb_derivatives_options_unusual_rejects_bad_params_before_db(pg_wire) -> None:
    """OpenBB Core ExtraParams + QueryParams reject invalid types/ranges with 0 DB connections."""
    import pytest
    from openbb import obb
    from openbb_core.app.model.abstract.error import OpenBBError

    if not hasattr(obb.derivatives.options, "unusual"):
        pytest.skip("openbb-build has not registered derivatives.options.unusual yet")

    for bad_kwargs in (
        {"symbol": 600519},
        {"symbol": "   "},
        {"max_multileg_percent": 10},
        {"limit": True},
        {"option_type": "invalid"},
        {"side": "middle"},
        {"sentiment": "neutral"},
        {"dte_min": 40, "dte_max": 10},
        {"alert_kind": "all"},
        {"alert_kind": 5},
        {"interval_type": "Hot"},
        {"interval_type": "5m"},
        {"alert_kind": "hot", "interval_type": "5Min"},
    ):
        with pytest.raises(OpenBBError):
            obb.derivatives.options.unusual(provider="optionsflow", **bad_kwargs)
    assert pg_wire.connect_attempts == 0
