"""ProviderInterface-level invariants of the extended registration.

The official CLI merges every provider's extra fields into one parameter table
per standard model. These checks run the real registry (entry points) with this
package's provider and pin what the merge produces:

- ``akshare`` appears in the provider choices of the six new standard models;
- the merged extras carry this source's fields with this source's defaults
  (``akshare`` sorts first among provider names, so on a shared extra field its
  default wins — the ``GdpNominal`` ``country`` default is ``china``);
- a shared extra field keeps a working union type (``FuturesHistorical``
  ``interval``: ours ``Literal['1d']`` beside hithink/yfinance's literals).

No upstream request is made: building the interface only reads the models.
"""

from __future__ import annotations

import dataclasses

import openbb_akshare as akshare_module
import pytest
from openbb_core.app.provider_interface import ProviderInterface
from openbb_core.provider.registry import RegistryLoader
from openbb_core.provider.registry_map import RegistryMap


@pytest.fixture(scope="module")
def provider_interface() -> ProviderInterface:
    registry = RegistryLoader.from_extensions()
    # The editable-installed entry point already resolved to this worktree's
    # package; re-assign to pin the registry entry to the module under test.
    registry.providers["akshare"] = akshare_module.provider
    return ProviderInterface(registry_map=RegistryMap(registry=registry))


@pytest.mark.parametrize(
    "model",
    [
        "EquitySearch",
        "FuturesHistorical",
        "AvailableIndicators",
        "EconomicIndicators",
        "ConsumerPriceIndex",
        "GdpNominal",
    ],
)
def test_akshare_is_a_provider_choice(provider_interface: ProviderInterface, model: str):
    annotation = provider_interface.model_providers[model].__annotations__.get("provider")
    assert annotation is not None
    assert "akshare" in str(annotation)


def test_gdp_nominal_merged_country_default_is_china(provider_interface: ProviderInterface):
    """``akshare`` sorts first among provider names, so its ``china`` default
    wins the shared extra field; a bare ``economy.gdp.nominal --provider akshare``
    reaches this fetcher as China."""
    extras = dataclasses.fields(provider_interface.params["GdpNominal"]["extra"]())
    field = next(f for f in extras if f.name == "country")
    assert field.default.default == "china"
    assert "akshare" in (field.default.title or "")


def test_futures_historical_merged_interval_keeps_a_union(provider_interface: ProviderInterface):
    """The CLI ``interval`` extra unions every provider's literal; ``1d`` stays
    a valid choice and this source's default wins (``akshare`` processed first)."""
    extras = dataclasses.fields(provider_interface.params["FuturesHistorical"]["extra"]())
    field = next(f for f in extras if f.name == "interval")
    assert "1d" in str(field.type)
    assert field.default.default == "1d"


def test_available_indicators_query_has_no_extra_fields_of_ours(provider_interface: ProviderInterface):
    """The official available-indicators query (``AvailableIndicesQueryParams``)
    has no fields, and this source adds none: the static catalogue answers the
    bare command."""
    ours = provider_interface.params["AvailableIndicators"]["extra"]()
    fields = dataclasses.fields(ours)
    titles = [getattr(f.default, "title", "") or "" for f in fields]
    assert all("akshare" not in title for title in titles)
