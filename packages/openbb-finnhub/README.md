# openbb-finnhub

Single-source OpenBB extension for **Finnhub news**: one US symbol's tagged
company articles (`news.company`) and the general headline snapshot
(``news.general``). Package boundaries:

- one source per command: the shared commands answer with Finnhub data or
  fail with Finnhub's own (redacted) error;
- no cross-source completion, no automatic source switching;
- every row keeps `source="finnhub"`; missing cells stay `null`; an empty
  answer is a success with zero rows.

## Configuration

| variable | meaning |
| --- | --- |
| `FINNHUB_API_KEY` | Finnhub API token (required; unset skips the source) |
| `FINNHUB_API_BASE_URL` | optional base URL override (default `https://finnhub.io/api/v1`) |

The token travels as the **`X-Finnhub-Token` request header**. Finnhub
documents both that header and the legacy `?token=` query form; the header
keeps the secret out of request URLs, proxies and library request logs (an
httpx INFO request line no longer contains the token). A base URL override
must be a plain `http(s)://host[:port]/path` value: userinfo, query strings
and fragments are rejected as a redacted configuration error.

## Install

```bash
uv pip install openbb-finnhub-0.1.0-py3-none-any.whl
```

Dependencies: `openbb-core>=2.0.1,<3`, `pydantic>=2.12.3,<3` (imported
directly), `httpx>=0.27`, `openbb-market-routers` (the shared command routes).
The wheel registers the `openbb_provider_extension` entry point; after
installation `openbb-build` sees the provider and the shared commands. No
source tree, `PYTHONPATH` or `/tmp` is needed.

## Command

```bash
export FINNHUB_API_KEY=...

# company: articles Finnhub tagged with the security (match=symbol)
openbb news.company --provider finnhub --symbol AAPL
openbb news.company --provider finnhub --symbol AAPL --start_date 2026-04-14 --end_date 2026-04-14

# general: the latest ~100 headlines (a snapshot; match=market_feed)
openbb news.general --provider finnhub --limit 20
openbb news.general --provider finnhub --start_date 2026-04-14 --end_date 2026-04-14
```

Feed semantics (the feed is the command; the public entry takes no `--feed`):

- `news.company` requires a **US** ticker (`AAPL`, class shares such as `BRK.B` /
  `BRK-B`). Everything outside US coverage is rejected before any request, so
  no upstream call is spent: HK codes (`.HK` on 1-6 digits, bare 5-digit codes,
  `HSI`/`HSCEI`/`HSTECH`), mainland A-shares (`600519.SH`, bare 6-digit codes,
  Beijing's `.BJ`), futures exchange suffixes (`RB.SHFE`, `GC.COMEX`,
  `AU.SGE`) and URL-shaped values. Without dates the window defaults to the
  last 7 UTC days.
- Rows are filtered on the **closed UTC-day window** afterwards (the endpoint
  can answer rows just outside the requested range), and a row whose instant
  is missing or unrepresentable (e.g. an offset print beyond year 9999) is
  dropped instead of failing its page.
- `news.general` is a current snapshot (~100 rows, one request). Without dates the
  snapshot is returned whole; explicit dates filter it on the UTC publication
  day. Rows carry `match="market_feed"`.
- Dates are UTC calendar days, closed on both ends; a reversed window is a
  parameter error before any request. `limit` defaults to 100 (cap 500),
  `offset` pages through; `page.total` is exact (single request source) and
  `has_more` is true only when the next page's offset is still requestable
  (offset + limit ≤ 500) — e.g. `offset=500, limit=1` on 502 rows reports
  `has_more=false`.
- Upstream failures fail the command (single source, no fallback). The answer
  is empty (zero rows) for a genuinely empty JSON array; a **non-empty** page
  that yields no usable article at all is an all-malformed answer and fails,
  so a broken page is never reported as a legitimate zero result.

## Errors and redaction

- Transport failures surface as `FinnhubError`/`FinnhubHttpError` with the
  error class name and status only; the original exception is **not
  chained** (its text can carry the request URL), so a printed traceback holds
  no secret.
- Every message is redacted before truncation: URL userinfo and query strings
  are stripped anywhere in the text at any scheme case (multiple URLs,
  mid-body URLs and a snippet cut short included), the configured token and
  base URL are masked, and non-JSON bodies are included only as a redacted
  snippet.
- A malformed base URL is a redacted configuration error naming
  `FINNHUB_API_BASE_URL` and never repeating its value. The malformed value is
  rejected when httpx refuses to build the request (`httpx.InvalidURL`, or a
  `UnicodeError` from an IDNA host / non-ASCII port): userinfo, query and
  fragment never reach the wire, and no configured value is ever echoed.
- Cross-field parameter errors (market-feed symbol rejection, HK/CN rejection,
  reversed window) are raised as redacted validation errors: OpenBB prints the
  `input` of a validation error, so the placeholder `***` replaces the raw
  value (an invalid URL passed as a symbol never appears in the message).

## Batch and type coercion (framework boundary)

`openbb --batch` accepts JSON params. The shared command's query fields keep
the official standard models' optional shape (`limit`/`offset` `int | None` —
the CLI's merged field inherits the standard's `None` default), so this
package applies the paging bounds itself: `limit` an integer 1–500
(default 100), `offset` an integer 0–500 (default 0), and values outside
those ranges — or booleans, which strict validation rejects — fail as a
redacted parameter error before any request. Normal CLI text parameters
(`--limit 2`, `--offset 0`) work unchanged. Direct Python calls
(`CompanyNewsFetcher.fetch_data` / `WorldNewsFetcher.fetch_data`) enforce the
same contract.