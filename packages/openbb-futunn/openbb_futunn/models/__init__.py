"""Fetchers of the single-source Futu package (shared CompanyNews/WorldNews/CalendarEarnings/EconomicCalendar keys)."""

from .calendar_earnings import (
    FutunnCalendarEarningsData,
    FutunnCalendarEarningsFetcher,
    FutunnCalendarEarningsQueryParams,
)
from .economic_calendar import (
    FutunnEconomicCalendarData,
    FutunnEconomicCalendarFetcher,
    FutunnEconomicCalendarQueryParams,
)
from .news import (
    CompanyNewsFetcher,
    CompanyNewsItem,
    CompanyNewsQueryParams,
    ExtractedRows,
    WorldNewsFetcher,
    WorldNewsItem,
    WorldNewsQueryParams,
)

__all__ = [
    "CompanyNewsFetcher",
    "CompanyNewsItem",
    "CompanyNewsQueryParams",
    "ExtractedRows",
    "FutunnCalendarEarningsData",
    "FutunnCalendarEarningsFetcher",
    "FutunnCalendarEarningsQueryParams",
    "FutunnEconomicCalendarData",
    "FutunnEconomicCalendarFetcher",
    "FutunnEconomicCalendarQueryParams",
    "WorldNewsFetcher",
    "WorldNewsItem",
    "WorldNewsQueryParams",
]
