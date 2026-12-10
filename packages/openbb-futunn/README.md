# openbb-futunn

Single-source OpenBB extension for **Futu (富途) news**: keyword news search
for HK / CN symbols (`news.company`) and the Chinese flash-news snapshot
(`news.general`). Package boundaries:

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

Dependencies: `openbb-core>=2.0.1,<3`, `pydantic>=2.12.3,<3` (imported
directly), `httpx>=0.27`, `openbb-market-routers` (the shared command routes).
The wheel registers the `openbb_provider_extension` entry point; after
installation `openbb-build` sees the provider and the shared commands. No
source tree, `PYTHONPATH` or `/tmp` is needed.

## Command

```bash
# company: HK / CN keyword search (match=keyword)
openbb news.company --provider futunn --symbol 700.HK          # searches 00700
openbb news.company --provider futunn --symbol 00700.HK        # searches 00700
openbb news.company --provider futunn --symbol 000001.SZ --start_date 2026-04-14 --end_date 2026-04-14

# general: Chinese flash news snapshot (match=market_feed)
openbb news.general --provider futunn --limit 20
openbb news.general --provider futunn --start_date 2026-04-14 --end_date 2026-04-14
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
- `news.general` is the flash-list snapshot (one request, up to 200 rows). Without
  dates the snapshot is returned whole; explicit dates filter it on the UTC
  publication day. Rows carry `match="market_feed"`.
- Dates are UTC calendar days, closed on both ends; a reversed window is a
  parameter error before any request.
- `limit` defaults to 100 (cap 500), `offset` pages over the filtered
  snapshot. `has_more` is true only when the next page's offset is still
  requestable (offset + limit ≤ 500).

## Result quality: valid, partial, malformed

- A page that mixes valid articles with malformed entries keeps the valid
  rows and reports the dropped count as a coverage gap:
  `coverage[0].status = "partial"` with a `gaps[0].scope = "malformed rows"`
  entry. Valid rows are never lost because of a bad neighbour.
- A non-empty page with **no** usable article (all entries malformed or
  undated) is a failed request, as is an unrecognised response object (an
  object with no known record container) and an HTTP-200 business error
  (`code != 0`) — none of them is reported as an empty success.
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