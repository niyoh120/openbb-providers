"""Registration invariants that hold from the source tree.

The provider entry point is what ``openbb-build`` needs: ``--provider schwab``
selects this source through the registry, and the public commands
(``equity.price.quote``, ``equity.price.historical``, ``etf.historical``,
``index.price.historical``, ``derivatives.options.chains``) are carried by the
shared official OpenBB V5 core extension — this package mounts no namespace of
its own.
"""

from __future__ import annotations

import openbb_schwab as schwab_module
from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams
from openbb_core.provider.standard_models.etf_historical import EtfHistoricalData, EtfHistoricalQueryParams
from openbb_core.provider.standard_models.index_historical import IndexHistoricalData, IndexHistoricalQueryParams

SHARED_HISTORICAL_KEYS = {
    "EquityHistorical",
    "EtfHistorical",
    "IndexHistorical",
}


def test_provider_registers_the_shared_models():
    assert schwab_module.provider.name == "schwab"
    assert schwab_module.provider.credentials == ["schwab_api_base_url", "schwab_api_key"]
    fetcher_dict = schwab_module.provider.fetcher_dict
    # Structure only, no full-set equality: the registry grows batch by batch
    # and every value must carry the two types the shared command table needs.
    assert fetcher_dict, "fetcher_dict must not be empty"
    keys = list(fetcher_dict)
    assert all(isinstance(key, str) and key for key in keys), "every key must be a non-empty str"
    assert len(set(keys)) == len(keys), "no key may repeat"
    for key, fetcher in fetcher_dict.items():
        assert isinstance(fetcher, type) and issubclass(fetcher, Fetcher), f"{key} must be a Fetcher subclass"
        assert issubclass(fetcher.query_params_type, QueryParams), f"{key}.query_params_type must subclass QueryParams"
        assert issubclass(fetcher.data_type, Data), f"{key}.data_type must subclass Data"


def test_shared_historical_keys_mount_the_standard_subclasses():
    """etf.historical / index.price.historical ride the official standard models."""
    fetcher_dict = schwab_module.provider.fetcher_dict
    assert SHARED_HISTORICAL_KEYS <= set(fetcher_dict)
    assert fetcher_dict["EtfHistorical"].query_params_type is not None
    assert issubclass(fetcher_dict["EtfHistorical"].query_params_type, EtfHistoricalQueryParams)
    assert issubclass(fetcher_dict["EtfHistorical"].data_type, EtfHistoricalData)
    assert issubclass(fetcher_dict["IndexHistorical"].query_params_type, IndexHistoricalQueryParams)
    assert issubclass(fetcher_dict["IndexHistorical"].data_type, IndexHistoricalData)


def test_source_accepts_openbb_credentials_without_env(monkeypatch):
    from openbb_schwab import source as schwab_source

    monkeypatch.delenv("SCHWAB_API_BASE_URL", raising=False)
    monkeypatch.delenv("SCHWAB_API_KEY", raising=False)
    client = schwab_source.get_source({"schwab_api_base_url": "http://127.0.0.1:8010", "schwab_api_key": "cred-key"})
    assert client.enabled is True
    assert client.base_url == "http://127.0.0.1:8010"
    assert client.api_key == "cred-key"


def test_no_core_extension_namespace_is_mounted():
    """The shared command table carries the commands; no ``schwab`` namespace."""
    from importlib.metadata import entry_points

    core_eps = {ep.name for ep in entry_points(group="openbb_core_extension") if ep.value.startswith("openbb_schwab")}
    assert core_eps == set()


# ---- end-to-end through the built static app (obb.etf/index routes) ---------


def _schwab_app_transport(handler):
    """A MockTransport-backed source factory patched over ``openbb_schwab.source``."""
    import httpx
    from openbb_schwab import source as schwab_source

    recorder = []
    source = schwab_source.SchwabSource(
        base_url="http://schwab.test",
        transport=httpx.MockTransport(lambda request: (recorder.append(request), handler(request))[1]),
    )
    return schwab_source, source, recorder


def test_obb_etf_and_index_historical_routes_answer_with_schwab(monkeypatch):
    """After openbb-build, obb.etf.historical / obb.index.price.historical route to schwab."""
    import httpx
    from openbb import obb
    from openbb_core.provider.standard_models.etf_historical import EtfHistoricalData
    from openbb_core.provider.standard_models.index_historical import IndexHistoricalData

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/equity/price/historical":
            payload = {
                "candles": [
                    {"datetime": 1788874200000, "open": None, "high": None, "low": None, "close": None, "volume": None},
                    {"datetime": 1788960600000, "open": 0.0, "high": 0.0, "low": 0.0, "close": 0.0, "volume": 0},
                ]
            }
            return httpx.Response(200, json=payload)
        return httpx.Response(404, text="no fixture")

    schwab_source, source, recorder = _schwab_app_transport(handler)
    monkeypatch.setattr(schwab_source, "get_source", lambda credentials=None: source)

    etf = obb.etf.historical(symbol="spy", provider="schwab", start_date="2026-09-01", end_date="2026-09-09")
    index = obb.index.price.historical(
        symbol="^gspc", provider="schwab", start_date="2026-09-01", end_date="2026-09-09"
    )

    # One upstream request per command, with the mapped wire symbols.
    assert [r.url.params["symbol"] for r in recorder] == ["SPY", "$SPX"]
    # The results are instances of the official standard models.
    assert etf.results and all(isinstance(row, EtfHistoricalData) for row in etf.results)
    assert index.results and all(isinstance(row, IndexHistoricalData) for row in index.results)
    # None (missing) and 0.0 cells survive as data through the whole stack.
    assert etf.results[0].open is None and etf.results[0].volume is None
    assert etf.results[1].open == 0.0 and etf.results[1].volume == 0
    assert index.results[0].open is None
    # Rows keep the caller's requested spelling.
    assert etf.results[0].symbol == "SPY"
    assert index.results[0].symbol == "^GSPC"
    assert etf.extra["results_metadata"]["returned"] == 2
