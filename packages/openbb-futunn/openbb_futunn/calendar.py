"""Futu (富途) financial-calendar normalization: earnings and economic events.

Both calendars share the ``news.futunn.com/api/financial-calendar/list``
endpoint (verified 2026-11-27 / 2026-06 against the live API):

- ``tabs=1`` — earnings by listing market (``marketList``: 1 = US, 2 = HK,
  4 = CN A-shares). Grouped by the **report date in the listing market's time
  zone** (an HK 00:00 HKT release is the previous UTC evening), 20 rows per
  page, ``seqMark`` cursor.
- ``tabs=4`` — economic data. The event instant is the epoch ``timestamp``
  (grouped by its UTC day). ``nation[]`` and ``star[]`` are **repeated array
  keys**; omitting them selects every region / every importance, but the live
  endpoint has been seen to answer the combined array with a subset of
  regions, so the regionless query reads one chain per nation code and merges.

A window longer than seven days is silently truncated upstream (a whole month
answered one page while its weeks summed to 1,079 rows), so every calendar
window is read in segments of at most :data:`MAX_CALENDAR_SEGMENT_DAYS` days.
Rows without a usable identity instant are dropped and reported (a coverage
gap), never stamped with a fabricated time.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any

from .source import CALENDAR_GROUP_DATE_KEY

UTC = timezone.utc

#: ``tabs`` of the financial-calendar endpoint.
TABS_EARNINGS = "1"
TABS_ECONOMIC = "4"
#: ``marketList`` of the earnings calendar by listing market (verified live on
#: 2026-06-10: 1 answers US rows, 2 HK rows, 4 CN rows; a scalar ``marketList``
#: is a repeated array key upstream but the single value form is accepted).
EARNINGS_MARKET_LIST: dict[str, str] = {"us": "1", "hk": "2", "cn": "4"}
#: ``nation`` codes of the economic calendar (verified per code against the
#: live endpoint on 2026-11-27 for 2026-11-20..27): 0 = other (EU, New Zealand,
#: India, Spain, Switzerland, Russia, Italy...), 1 = China incl. HK/TW,
#: 2 = Germany, 3 = UK, 4 = France, 5 = US, 6 = Canada, 7 = Japan,
#: 8 = Singapore, 9 = Australia, 10 = (no data seen), 11 = South Korea.
NATION_BY_REGION: dict[str, str] = {
    "US": "5",
    "CN": "1",
    "HK": "1",
    "TW": "1",
    "GB": "3",
    "DE": "2",
    "FR": "4",
    "JP": "7",
    "KR": "11",
    "CA": "6",
    "AU": "9",
    "SG": "8",
    # nation=0 is the "other" group: the live endpoint answered it with EU, New
    # Zealand, India, Spain, Switzerland, Russia and Italy for 2026-11-20..27,
    # so every one of those needs its own mapping — an unmapped country would
    # fall back to the combined answer, which is exactly the request that
    # omits it.
    "EU": "0",
    "NZ": "0",
    "IN": "0",
    "ES": "0",
    "CH": "0",
    "RU": "0",
    "IT": "0",
}
#: Futu ``stockMarket`` -> the market label a row really belongs to (the page
#: can mix venues, so the row's own listing decides, never the request's).
MARKET_BY_LISTING: dict[str, str] = {"US": "us", "HK": "hk", "SH": "cn", "SZ": "cn"}
#: Library suffix of each mainland venue (the upstream names the exchange, so
#: no code-prefix guess: two listings can share one code).
CN_SUFFIX_BY_LISTING: dict[str, str] = {"SH": "XSHG", "SZ": "XSHE"}
#: Every region code the endpoint exposes; the union covers "all regions".
ALL_NATION_CODES: tuple[str, ...] = tuple(str(code) for code in range(12))
#: Importance stars 1..5 (a scalar ``star=0`` returns nothing, so the array is
#: explicit).
ALL_STAR_LEVELS: tuple[str, ...] = ("1", "2", "3", "4", "5")

#: Futu prints Traditional Chinese region names under ``clientLang=1``.
FUTU_REGION_LABELS: dict[str, str] = {
    "美國": "US",
    "美国": "US",
    "中國": "CN",
    "中国": "CN",
    "中國香港": "HK",
    "中国香港": "HK",
    "香港": "HK",
    "中國臺灣": "TW",
    "中国台湾": "TW",
    "臺灣": "TW",
    "台湾": "TW",
    "英國": "GB",
    "英国": "GB",
    "德國": "DE",
    "德国": "DE",
    "法國": "FR",
    "法国": "FR",
    "日本": "JP",
    "南韓": "KR",
    "韩国": "KR",
    "韓國": "KR",  # live label under clientLang=1 for nation=11
    "加拿大": "CA",
    "澳大利亞": "AU",
    "澳大利亚": "AU",
    "澳洲": "AU",
    "紐西蘭": "NZ",
    "新西兰": "NZ",
    "新西蘭": "NZ",  # live label under clientLang=1 for nation=0
    "印度": "IN",
    "印尼": "ID",
    "新加坡": "SG",
    "歐盟": "EU",
    "欧盟": "EU",
    "EU": "EU",
    "西班牙": "ES",
    "瑞士": "CH",
    "俄羅斯": "RU",
    "俄罗斯": "RU",
    "意大利": "IT",
    "義大利": "IT",
}

_CONTAINERS = (dict, list, tuple, set)


def futu_date(day: date) -> str:
    """The endpoint's date print: slash-separated calendar day (``2026/11/20``)."""
    return day.strftime("%Y/%m/%d")


def economic_calendar_params(
    start: date,
    end: date,
    *,
    nation_codes: tuple[str, ...] | list[str] | None = None,
) -> list[tuple[str, str]]:
    """Query of one economic-calendar page (``tabs=4``).

    Repeated array keys ``nation[]`` / ``star[]``; both window ends are always
    sent. ``nation_codes`` (explicit codes) wins over the mapped codes of
    :data:`ALL_NATION_CODES`; ``None`` means every code.
    """
    params: list[tuple[str, str]] = [
        ("tabs", TABS_ECONOMIC),
        ("startTime", futu_date(start)),
        ("endTime", futu_date(end)),
        ("clientLang", "1"),
        ("timeZone", "UTC"),
    ]
    codes: tuple[str, ...] | list[str] = nation_codes if nation_codes is not None else ALL_NATION_CODES
    for code in codes:
        params.append(("nation[]", code))
    for star in ALL_STAR_LEVELS:
        params.append(("star[]", star))
    return params


def earnings_calendar_params(start: date, end: date, *, market: str) -> list[tuple[str, str]]:
    """Query of one earnings-calendar page (``tabs=1``) for a listing market.

    ``rangeType=1`` asks the report-date window; ``nation`` / ``star`` /
    ``ipoMarketList`` stay empty (every importance, no IPO rows).
    """
    market_list = EARNINGS_MARKET_LIST.get(market)
    if market_list is None:
        raise ValueError(f"futunn earnings calendar supports markets {sorted(EARNINGS_MARKET_LIST)}, got {market!r}")
    return [
        ("tabs", TABS_EARNINGS),
        ("startTime", futu_date(start)),
        ("endTime", futu_date(end)),
        ("rangeType", "1"),
        ("nation", ""),
        ("star", ""),
        ("clientLang", "1"),
        ("marketList", market_list),
        ("ipoMarketList", ""),
        ("timeZone", "UTC"),
    ]


def event_identity(item: dict[str, Any]) -> str:
    """Identity of one upstream calendar item: its event id **and** its whole content.

    Pages can repeat an event exactly (drop the copy) or repeat its id with a
    revised value (``actual`` 0 -> 1: keep both so a revision survives the
    de-duplication instead of losing it to the first value).
    """
    payload = json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)
    return f"{_event_id(item)}#{payload}"


def _event_id(item: dict[str, Any]) -> str:
    """Stable identity of a calendar item (``articleId`` / ``stockId``+timestamp / content hash).

    ``itemData`` may be ``null`` for a broken entry: the identity then falls
    back to the wrapper, and normalization drops the item later — the chain
    itself never breaks on it.
    """
    wrapper = item if isinstance(item, dict) else {}
    data = wrapper.get("itemData")
    if not isinstance(data, dict):
        data = wrapper
    for key in ("articleId", "stockId", "newsUniqueId"):
        if data.get(key):
            return str(data[key])
    identity = (data.get("stockMarket"), data.get("stockCode"), data.get("timestamp"), data.get("title"))
    if any(part for part in identity):
        return "|".join(str(part) for part in identity)
    return "|".join(str(wrapper.get(key)) for key in sorted(wrapper))


def futu_region_code(label: Any) -> str | None:
    """ISO code for Futu's region label (Traditional Chinese under ``clientLang=1``, English otherwise)."""
    text = str(label or "").strip()
    if not text:
        return None
    if text in FUTU_REGION_LABELS:
        return FUTU_REGION_LABELS[text]
    # English prints pass through when they are already two-letter codes.
    upper = text.upper()
    return upper if len(upper) == 2 and upper.isalpha() else None


def normalize_economic(item: dict[str, Any]) -> dict[str, Any]:
    """Raw calendar item -> economic-calendar row (``None`` values stay absent upstream).

    ``star=0`` / ``consensus=0`` are real data and survive; missing and empty
    string are both "no value". A row without any usable instant is ``None``:
    the caller drops it and reports the loss (an undated event would sort
    first and could spend the caller's ``limit`` on nothing).
    """
    data = item.get("itemData", item)
    # The event instant is the epoch ``timestamp`` (grouped by Futu under its
    # UTC day); the group key is a calendar label and would lose the time of day.
    moment = _parse_calendar_datetime(data.get("timestamp") or data.get("time"))
    if moment is None:
        return None  # type: ignore[return-value]
    star = _optional_value(data.get("star"), data.get("importance"))
    region = futu_region_code(_text_value(data.get("country"), data.get("region")))
    return {
        "date": moment,
        "country": region,
        "category": _text_value(data.get("itemName")),
        "event": _text_value(data.get("title"), data.get("event"), data.get("name")),
        "importance": str(star) if star is not None else None,
        "currency": _text_value(data.get("currency")),
        "unit": _text_value(data.get("unit")),
        "consensus": _optional_value(data.get("consensus"), data.get("forecast")),
        "previous": _optional_value(data.get("previous")),
        "revised": None,
        "actual": _optional_value(data.get("actual")),
        "source": "futunn",
        "event_id": _event_id(item),
    }


def normalize_earnings(item: dict[str, Any], *, market: str) -> dict[str, Any]:
    """Raw calendar item -> earnings-calendar row.

    The report date is the provider's group date (the listing market's day),
    never the UTC instant of the ``timestamp`` field. The row's market comes
    from its own upstream listing: the page can mix venues, so a code never
    carries the wrong suffix/market — the caller filters on it.
    """
    data = item.get("itemData", item)
    group_date = item.get(CALENDAR_GROUP_DATE_KEY)
    report_date = _parse_calendar_date(group_date or data.get("date") or data.get("timestamp"))
    if report_date is None:
        return None  # type: ignore[return-value]
    code = _text_value(data.get("stockCode")) or ""
    listing = (_text_value(data.get("stockMarket")) or "").upper() or None
    listing_market = MARKET_BY_LISTING.get(listing or "")
    return {
        "report_date": report_date,
        "symbol": _listing_symbol(code, listing) or code,
        "name": _text_value(data.get("stockName")),
        "market": listing_market or market,
        "listing_market": listing,
        "pub_type": _optional_value(data.get("pubType")),
        "change_ratio": _optional_value(data.get("changeRatio")),
        "change_price": _optional_value(data.get("changePrice")),
        "eps_actual": None,  # the endpoint publishes no EPS figures
        "eps_estimated": None,
        "revenue_actual": None,
        "revenue_estimated": None,
        "eps_consensus": None,
        "eps_previous": None,
        "source": "futunn",
        "event_id": _event_id(item),
    }


def _listing_symbol(code: str, listing: str | None) -> str | None:
    """Library symbol with the listing suffix and leading zeros kept (``00700.HK``, ``607452.XSHG``).

    The suffix comes from the upstream ``stockMarket`` (``SH`` -> ``.XSHG``,
    ``SZ`` -> ``.XSHE``): inferring it from the code prefix would collapse two
    different listings of one code.
    """
    if not code:
        return None
    if listing == "HK":
        return f"{code}.HK"
    if listing == "US":
        return code
    suffix = CN_SUFFIX_BY_LISTING.get(listing or "")
    if suffix:
        return f"{code}.{suffix}"
    return code


def _optional_value(*values: Any) -> Any:
    """First meaningful scalar value (``None``, exact ``""`` and non-scalars skipped), else ``None``.

    Missing and empty-string are both expressions of "no value" for optional
    calendar response fields, while falsy non-empty values such as ``star=0``
    / ``consensus=0`` are real data and must survive. An object or array in a
    cell is malformed: treating it as missing keeps one broken cell from
    failing the whole result model (optional fields are null).
    """
    for value in values:
        if value is None or isinstance(value, _CONTAINERS):
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _text_value(*values: Any) -> str | None:
    """First meaningful scalar as text (``None`` when every candidate is missing)."""
    value = _optional_value(*values)
    return None if value is None else str(value).strip() or None


def _parse_calendar_datetime(value: Any) -> datetime | None:
    """Event instant: epoch seconds decoded as UTC (Futu groups by the UTC day).

    An instant outside the representable range takes the no-instant path now
    instead of overflowing later and taking the page's other events with it.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time(), tzinfo=UTC)
    text = str(value)
    if not text.strip():
        return None
    try:
        if text.strip().isdigit():
            timestamp = int(text.strip())
            if timestamp > 10_000_000_000:
                timestamp //= 1000
            return datetime.fromtimestamp(timestamp, tz=UTC)
        parsed = datetime.fromisoformat(text.replace("/", "-").replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    # A naive calendar label means UTC here (Futu groups by the UTC day).
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _parse_calendar_date(value: Any) -> date | None:
    """Report date as Futu groups it (``YYYY/MM/DD``), independent of the epoch instant."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)
    if text.strip().isdigit():
        moment = _parse_calendar_datetime(text)
        return moment.date() if moment else None
    try:
        return datetime.fromisoformat(text.replace("/", "-").replace("Z", "+00:00")).date()
    except (ValueError, OverflowError, OSError):
        return None
