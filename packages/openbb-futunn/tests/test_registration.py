"""Registration invariants that hold from the source tree.

The provider entry point is what ``openbb-build`` needs: ``--provider futunn``
selects this source through the registry, and the public commands
(``news.company``, ``news.world``, ``equity.calendar.earnings``,
``economy.calendar``) are carried by the shared official OpenBB V5 core
extension — this package mounts no namespace of its own. The invariants here
pin the coordination contract: lowercase source identity, the shared
standard-model keys, and the official-model subclass relationships.
"""

from __future__ import annotations

import openbb_futunn as futunn_module
import pytest
from openbb_core.provider.standard_models.calendar_earnings import (
    CalendarEarningsData,
    CalendarEarningsQueryParams,
)
from openbb_core.provider.standard_models.company_news import CompanyNewsData, CompanyNewsQueryParams
from openbb_core.provider.standard_models.economic_calendar import (
    EconomicCalendarData,
    EconomicCalendarQueryParams,
)
from openbb_core.provider.standard_models.world_news import WorldNewsData, WorldNewsQueryParams
from openbb_futunn.models import (
    CompanyNewsFetcher,
    CompanyNewsItem,
    FutunnCalendarEarningsFetcher,
    FutunnEconomicCalendarFetcher,
    WorldNewsFetcher,
    WorldNewsItem,
)
from openbb_futunn.models import CompanyNewsQueryParams as PackageCompanyQuery
from openbb_futunn.models import (
    FutunnCalendarEarningsQueryParams as PackageEarningsQuery,
)
from openbb_futunn.models import (
    FutunnEconomicCalendarQueryParams as PackageEconomicQuery,
)
from openbb_futunn.models import WorldNewsQueryParams as PackageWorldQuery


def test_provider_registers_the_standard_models_under_a_lowercase_name():
    assert futunn_module.provider.name == "futunn"
    assert set(futunn_module.provider.fetcher_dict) == {
        "CompanyNews",
        "WorldNews",
        "CalendarEarnings",
        "EconomicCalendar",
    }
    assert futunn_module.provider.fetcher_dict["CompanyNews"] is CompanyNewsFetcher
    assert futunn_module.provider.fetcher_dict["WorldNews"] is WorldNewsFetcher
    assert futunn_module.provider.fetcher_dict["CalendarEarnings"] is FutunnCalendarEarningsFetcher
    assert futunn_module.provider.fetcher_dict["EconomicCalendar"] is FutunnEconomicCalendarFetcher


def test_no_core_extension_namespace_is_mounted():
    """The shared command table carries the commands; no ``futunn`` namespace."""
    from importlib.metadata import entry_points

    core_eps = {ep.name for ep in entry_points(group="openbb_core_extension") if ep.value.startswith("openbb_futunn")}
    assert core_eps == set()


def test_query_and_row_models_extend_the_official_standard_models():
    assert issubclass(PackageCompanyQuery, CompanyNewsQueryParams)
    assert issubclass(PackageWorldQuery, WorldNewsQueryParams)
    assert issubclass(CompanyNewsItem, CompanyNewsData)
    assert issubclass(WorldNewsItem, WorldNewsData)
    assert issubclass(PackageEarningsQuery, CalendarEarningsQueryParams)
    assert issubclass(PackageEconomicQuery, EconomicCalendarQueryParams)


def test_calendar_row_models_extend_the_official_standard_models():
    from openbb_futunn.models import FutunnCalendarEarningsData, FutunnEconomicCalendarData

    assert issubclass(FutunnCalendarEarningsData, CalendarEarningsData)
    assert issubclass(FutunnEconomicCalendarData, EconomicCalendarData)


def test_fetchers_carry_their_model_types():
    assert CompanyNewsFetcher.query_params_type is PackageCompanyQuery
    assert WorldNewsFetcher.query_params_type is PackageWorldQuery
    assert FutunnCalendarEarningsFetcher.query_params_type is PackageEarningsQuery
    assert FutunnEconomicCalendarFetcher.query_params_type is PackageEconomicQuery


def test_source_is_always_enabled():
    from openbb_futunn import source as futu_source

    assert futu_source.get_source().enabled is True


def test_non_string_symbol_is_rejected_before_any_request():
    """The CLI's literal_eval result (int) and other non-strings fail at the
    parameter layer; the standard's upper-casing validator would crash on an
    int with a bare AttributeError."""
    for rejected in (600519, True, ["700.HK"]):
        with pytest.raises(Exception):
            PackageCompanyQuery(symbol=rejected)
