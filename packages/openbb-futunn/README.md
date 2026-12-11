# openbb-futunn

Single-source OpenBB extension for **Futu (富途)**: keyword news search
for HK / CN symbols (`news.company`), the Chinese flash-news snapshot
(`news.world`), the earnings calendar (`equity.calendar.earnings`) and the
financial/economic calendar (`economy.calendar`). Package boundaries:

- one source per command: the shared commands answer with Futu data or fail
  with Futu's own (redacted) error;
- no cross-source completion, no automatic source switching;
- every row keeps `source="futunn"`; missing cells stay `null`; the endpoints
  are public web APIs, so the package holds no credential.

## Configuration

The endpoints are public web APIs: no key is required. Tests inject a
`httpx.MockTransport` (see `tests/conftest.py`); production always dials
`ai-news-search.futunn.com` / `news.futunn.com`.

## Install

```bash
uv pip install openbb-futunn-0.1.0-py3-none-any.whl
```

Dependencies: `openbb-core>=2.0.1,<3`, `pydantic>=2.12.3,<3` (imported directly), `httpx>=0.27`, `openbb-news>=2.0.0,<3`, `openbb-equity>=2.0.0,<3`
and `openbb-economy>=2.0.0,<3` (official V5 router packages: news, calendar
earnings and economic calendar). The wheel registers the
`openbb_provider_extension` entry point; after installation `openbb-build`
sees the provider and the shared commands. No source tree, `PYTHONPATH` or
`/tmp` is needed.

## Commands

```bash
# company: HK / CN keyword search (match=keyword)
openbb news.company --provider futunn --symbol 700.HK          # searches 00700
openbb news.company --provider futunn --symbol 00700.HK        # searches 00700
openbb news.company --provider futunn --symbol 000001.SZ --start_date 2026-04-14 --end_date 2026-04-14

# general: Chinese flash news snapshot (match=market_feed)
openbb news.world --provider futunn --limit 20
openbb news.world --provider futunn --start_date 2026-04-14 --end_date 2026-04-14

# earnings calendar by listing market (marketList 1/2/4 = US/HK/CN, verified live)
openbb equity.calendar.earnings --provider futunn --market hk --start_date 2026-06-10 --end_date 2026-06-10
openbb equity.calendar.earnings --provider futunn --market cn

# financial/economic calendar (economic data)
openbb economy.calendar --provider futunn --start_date 2026-06-18 --end_date 2026-06-18
openbb economy.calendar --provider futunn --country CN
```

Feed semantics (the feed is the command; the public entry takes no `--feed`):

- `news.company` requires `symbol` and its market must be HK or CN. HK aliases
  normalize to Futu's five-digit form (`700.HK`, `0700.HK` and `00700.HK` all
  search `00700`); A-share codes accept `SH`/`SS`/`XSHG`/`SZ`/`XSHE` suffixes
  (`000001.SZ` and the bare `000001` search `000001`). Anything else (US tickers,
  futures) is a parameter error before any request. Rows carry
  `match="keyword"`; `symbols` holds only tags the provider attached, never
  the echoed query code. Without dates the window defaults to the last 7 UTC
  days.
- `news.world` is the flash-list snapshot (one request, up to 200 rows). Without
  dates the snapshot is returned whole; explicit dates filter it on the UTC
  publication day. Rows carry `match="market_feed"`.
- Dates are UTC calendar days, closed on both ends; a reversed window is a
  parameter error before any request.
- `limit` defaults to 100 (cap 500), `offset` pages over the filtered
  snapshot. `has_more` is true only when the next page's offset is still
  requestable (offset + limit ≤ 500).

## Calendars

Both calendars read `news.futunn.com/api/financial-calendar/list` (the
endpoints are public; no credential):

- `equity.calendar.earnings` (`CalendarEarnings`): `market` selects the
  listing market — `us` / `hk` (default) / `cn`, mapped to the endpoint's
  `marketList` 1 / 2 / 4 (verified live). Rows are grouped by the provider's
  report date in the listing market's time zone (an HK 00:00 HKT release is
  the previous UTC evening); symbols keep their listing suffix and leading
  zeros (`00321.HK`, `603025.XSHG`, `000001.SZ` rows stay `000001.XSHE`-style
  per the upstream venue code). The endpoint publishes no EPS or revenue
  figures: those standard cells stay `null`, while `pub_type`, `change_ratio`
  and `change_price` ride as raw provider columns.
- `economy.calendar` (`EconomicCalendar`): economic data (`tabs=4`) grouped by
  the event's UTC day, the epoch `timestamp` decoded as UTC. `country` is an
  optional mapped region (US, CN, HK, TW, GB, DE, FR, JP, KR, CA, AU, SG, EU,
  NZ, IN, ES, CH, RU, IT — the ISO code maps to the endpoint's `nation`
  code, US→5, CN/HK/TW→1, ...); an explicit mapped country reads one exact
  chain. Omitted, the combined request is **checked against per-region
  chains** (the live endpoint answers the combined array with a subset of
  regions): every known nation code is read on its own and events the
  combined answer missed are added by identity. `importance` is Futu's star
  level (1–5); `consensus`/`previous`/`actual` keep the printed values
  (numbers stay numbers, text stays text).
- Windows wider than seven days are **silently truncated upstream** (a whole
  month answered one page while its weeks summed to 1,079 rows), so every
  calendar window is read in segments of at most seven days and each
  segment's `seqMark` cursor chain runs to its last page. A last page may
  carry next-day rows: they sit outside the segment window and are reported
  as excluded, never shown as the segment's events.
- The endpoint's `total` field disagrees with the rows it actually delivers
  (verified live), so paging trusts only `hasMore` + `seqMark`. Exact repeats
  collapse by event identity (id + whole content); a same-id revision (e.g.
  `actual` 0 → 1) is kept as its own row.
- The page can mix venues (an HK query answered SZ rows): a row's market and
  symbol suffix come from its own upstream `stockMarket`, and rows of another
  venue inside a segment are excluded — visibly, as a coverage gap.
- Dates are UTC calendar days, closed on both ends; the default window is the
  UTC today (the calendars are point-in-time reads); `limit` caps the sorted
  result (`CalendarEarnings` default 200 / cap 1000, `EconomicCalendar`
  default 500 / cap 2000); the endpoint offers no symbol filter, so none is
  invented.

## Result quality: valid, partial, malformed

- A page that mixes valid articles with malformed entries keeps the valid
  rows and reports the dropped count as a coverage gap:
  `coverage[0].status = "partial"` with a `gaps[0].scope = "malformed rows"`
  entry. Valid rows are never lost because of a bad neighbour. The same
  applies to the calendars: a failed page keeps the rows read before it and
  reports the gap (`scope` carries the segment dates and, for the economic
  calendar, the failing region chain's nation code); a chain that stalled
  (a repeated cursor) or answered an unusable `hasMore` is reported the same
  way instead of passing as complete.
- A non-empty page with **no** usable article (all entries malformed or
  undated) is a failed request, as is an unrecognised response object (an
  object with no known record container) and an HTTP-200 business error
  (`code != 0`) — none of them is reported as an empty success. For the
  calendars, a window that answered **nothing at all** (no page ever
  succeeded) fails the command; rows plus gaps are a `partial` success.
- Genuinely empty structures are valid zero results, per feed:
  - `company`: `data: null`, `data: []`, `list: []`, and a `code=0` answer with
    no record container at all;
  - `general`: an empty `news` list (`data.news: []`). `data: null` means the
    flash payload carries no news container, so it is a failed request, and so
    is `{}` or a message-only object (`{"message": ...}`) — those say nothing
    about where the records are.
- The business code must be the integer `0` (or absent): `code: false` is a
  reported business error, never a success.

## Errors and redaction

- Transport failures surface as `FutuError`/`FutuHttpError` with the error
  class name and status only; the original exception is **not chained** (its
  text can carry the request URL).
- Every message is redacted before truncation: URL userinfo and query strings
  are stripped anywhere in the text at any scheme case (multiple URLs,
  mid-body URLs and a snippet cut short included), and the 富途 business-code
  echo and the unexpected-keys list are redacted too. Both endpoints are
  public: the package reads no credential variable of its own or of a sibling
  package, so there is no key to mask (an explicitly registered secret —
  e.g. from a test harness — is still masked, and a bare `user:pass@host`
  blob is masked as well).
- Cross-field parameter errors (market-feed symbol rejection, non-HK/CN symbol,
  reversed window) are raised as redacted validation errors: OpenBB prints the
  `input` of a validation error, so the placeholder `***` replaces the raw
  value (an invalid URL passed as a symbol never appears in the message).

## Batch and type coercion (framework boundary)

`openbb --batch` accepts JSON params. OpenBB core validates the route
parameters before the provider runs
(`openbb_core.app.command_runner.ParametersBuilder.validate_kwargs`, using a
model generated from the dynamically built `ExtraParams` dataclass whose
fields carry the plain annotations), so `limit: true`, `limit: "2"`,
`offset: false` and `offset: 1.0` arrive at this package already coerced to
integers. That conversion is not reversible at the extension boundary; the
guaranteed contract after the framework is: `limit` an integer 1–500
(default 100), `offset` an integer 0–500 (default 0), and values outside
those ranges are rejected before any request. Normal CLI text parameters
(`--limit 2`, `--offset 0`) work unchanged. Direct Python calls
(`NewsFetcher.fetch_data`) keep the strict field validation and reject
booleans.