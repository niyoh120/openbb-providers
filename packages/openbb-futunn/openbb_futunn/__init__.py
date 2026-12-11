"""Single-source Futu provider: HK/CN keyword news, Chinese flash news, earnings and economic calendars.

The provider is registered through the ``openbb_provider_extension`` entry
point as the lowercase ``futunn`` source. Its fetchers register under the
shared official standard-model keys ``CompanyNews`` / ``WorldNews`` /
``CalendarEarnings`` / ``EconomicCalendar``, so the public ``news.company`` /
``news.world`` / ``equity.calendar.earnings`` / ``economy.calendar`` commands
(routes in the official OpenBB V5 router packages) answer with
``--provider futunn``; the feed is the command itself. Every answer carries
Futu data or Futu's own (redacted) error: nothing here routes to another
source. The endpoints are public web APIs: the package holds no credential.
"""

from openbb_core.provider.abstract.provider import Provider

from .models import (
    CompanyNewsFetcher,
    FutunnCalendarEarningsFetcher,
    FutunnEconomicCalendarFetcher,
    WorldNewsFetcher,
)

provider = Provider(
    name="futunn",
    description=(
        "Single source: Futu (富途) keyword news for HK/CN symbols, the Chinese flash-news "
        "snapshot, and the Futu earnings / economic calendars."
    ),
    fetcher_dict={
        # Shared standard-model keys: news.company / news.world /
        # equity.calendar.earnings / economy.calendar with --provider futunn.
        "CompanyNews": CompanyNewsFetcher,
        "WorldNews": WorldNewsFetcher,
        "CalendarEarnings": FutunnCalendarEarningsFetcher,
        "EconomicCalendar": FutunnEconomicCalendarFetcher,
    },
)
