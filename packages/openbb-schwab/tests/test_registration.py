"""Registration invariants that hold from the source tree.

The provider entry point is what ``openbb-build`` needs: ``--provider schwab``
selects this source through the registry, and the public commands
(``equity.price.quote``, ``equity.price.historical``, ``derivatives.options.chains``) are carried by
the shared official OpenBB V5 core extension — this package mounts no
namespace of its own.
"""

from __future__ import annotations

import openbb_schwab as schwab_module


def test_provider_registers_the_standard_models():
    assert schwab_module.provider.name == "schwab"
    assert schwab_module.provider.credentials == ["schwab_api_base_url", "schwab_api_key"]
    assert set(schwab_module.provider.fetcher_dict) == {"EquityQuote", "EquityHistorical", "OptionsChains"}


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
