# openbb-convexvalue

Single-source OpenBB extension for **ConvexValue** options data and **FMP
fundamentals, estimates, valuation, company reference, news and equity/ETF/index
prices through the ConvexValue proxy**. Package boundaries:

- one source per command: `--provider convexvalue` answers with CV data or
  fails with CV's own (redacted) error;
- no cross-source completion, no automatic source switching; the only prices
  in this package are the FMP chart endpoints, served through the official
  shared `EquityHistorical` / `EtfHistorical` / `IndexHistorical` models;
- row-level `source` follows the command shape: the fixed-schema commands
  (`derivatives.options.chains`, `convexvalue.options.historical/open_close`, `news.*`,
  `equity.price.historical`, `etf.historical`, `index.price.historical`)
  stamp every row with `source="convexvalue"`; the dynamic-column commands
  (`convexvalue.options.screen`, `convexvalue.options.query`) keep the
  server's raw columns as returned and are identified by the top-level
  `provider="convexvalue"`;
- missing cells stay `null`; an empty chain/screen/query/history is a success with
  zero rows.

Provider id: `convexvalue` (`--provider convexvalue`). Import name:
`openbb_convexvalue`.

## Configuration

Credentials follow the official OpenBB V5 mechanism (`~/.openbb_platform/user_settings.json`
under `"credentials"`, `~/.openbb_platform/.env`, or process environment variables):

| variable (`user_settings.json` key) | meaning |
| --- | --- |
| `CONVEXVALUE_API_KEY` (`convexvalue_api_key`) | ConvexValue API key (required for every command) |
| `CONVEXVALUE_API_BASE_URL` (`convexvalue_api_base_url`) | optional base URL override (default `https://tap.convexvalue.com/api/data`) |

A 401/402/429 stops the running command's source: the news command fails with
the fatal status instead of paging on. Error messages strip URL queries, mask
`CONVEXVALUE_API_KEY` and truncate upstream bodies.

## Install

```bash
uv pip install openbb-convexvalue-0.1.0-py3-none-any.whl
```

Dependencies: `openbb-core>=2.0.1,<3`, `openbb-derivatives>=2.0.0,<3`,
`openbb-economy>=2.0.0,<3`, `openbb-equity>=2.0.0,<3`, `openbb-etf>=2.0.0,<3`,
`openbb-fixedincome>=2.0.0,<3`, `openbb-index>=2.0.0,<3`,
`openbb-news>=2.0.0,<3` (official V5 routers), `httpx>=0.27`. The wheel registers the
`openbb_provider_extension` (`convexvalue`) and `openbb_core_extension`
(`openbb_convexvalue.routes`) entry points; after installation `openbb-build`
sees the provider, the shared command table and the CV-only namespaces. No
source tree, `PYTHONPATH` or `/tmp` is needed.

## Commands

Public commands (shared standard models; `--provider convexvalue` selects
this source):

```bash
export CONVEXVALUE_API_KEY=...

# option chain — the official OptionsChainsData model: one row per contract
# on the CLI/REST wire, a pandas-ready columnar object in Python;
# the optional filters slice the chain client-side (metadata keeps the raw count)
openbb derivatives.options.chains --provider convexvalue --symbol SPY
openbb derivatives.options.chains --provider convexvalue --symbol SPY \
  --expiration "2026-09-18,2026-12-18" --option_type put
openbb derivatives.options.chains --provider convexvalue --symbol SPY \
  --dte_min 7 --dte_max 45 --strike_min 550 --strike_max 650 --strike_count 10

# US equity / ETF / index prices (FMP chart endpoints through the CV proxy;
# daily bars default to the split-adjusted 'full' shape, indices answer ^GSPC etc.)
openbb equity.price.historical --provider convexvalue --symbol AAPL --interval 1d
openbb equity.price.historical --provider convexvalue --symbol AAPL --interval 5m \
  --start_date 2026-04-01 --end_date 2026-04-14
openbb etf.historical --provider convexvalue --symbol SPY
openbb index.price.historical --provider convexvalue --symbol ^GSPC

# company news (stock feed; press_release=true reads press-releases; omitting symbol reads latest)
openbb news.company --provider convexvalue --symbol AAPL --start_date 2026-04-14 --end_date 2026-04-14
openbb news.company --provider convexvalue --symbol AAPL --press_release true

# world news (topic selects general/fmp_articles/press_releases/stocks/forex/crypto;
# optional --symbol narrows forex/crypto/stocks/press_releases to the dated endpoint)
openbb news.world --provider convexvalue --limit 20
openbb news.world --provider convexvalue --topic forex --symbol EURUSD --page 1 --limit 100
openbb news.world --provider convexvalue --topic crypto --limit 20
openbb news.world --provider convexvalue --topic fmp_articles

# US equity fundamentals, estimates & company reference (FMP through CV proxy)
openbb equity.fundamental.income --provider convexvalue --symbol AAPL --period annual --limit 5
openbb equity.fundamental.balance --provider convexvalue --symbol AAPL --period ttm
openbb equity.fundamental.cash --provider convexvalue --symbol AAPL --period quarter --limit 4
openbb equity.fundamental.income_growth --provider convexvalue --symbol AAPL --limit 5
openbb equity.fundamental.balance_growth --provider convexvalue --symbol AAPL --limit 5
openbb equity.fundamental.cash_growth --provider convexvalue --symbol AAPL --limit 5
openbb equity.fundamental.ratios --provider convexvalue --symbol AAPL --period ttm
openbb equity.fundamental.metrics --provider convexvalue --symbol AAPL --period ttm
openbb equity.fundamental.reported_financials --provider convexvalue --symbol AAPL --statement_type income
openbb equity.fundamental.revenue_per_geography --provider convexvalue --symbol AAPL
openbb equity.fundamental.revenue_per_segment --provider convexvalue --symbol AAPL
openbb equity.fundamental.historical_eps --provider convexvalue --symbol AAPL --limit 8
openbb equity.fundamental.transcript --provider convexvalue --symbol AAPL --year 2025 --quarter 4
openbb equity.estimates.historical --provider convexvalue --symbol AAPL --period annual --limit 5
openbb equity.estimates.forward_eps --provider convexvalue --symbol AAPL
openbb equity.estimates.forward_ebitda --provider convexvalue --symbol AAPL
openbb equity.estimates.forward_sales --provider convexvalue --symbol AAPL
openbb equity.profile --provider convexvalue --symbol AAPL
openbb equity.compare.peers --provider convexvalue --symbol AAPL
openbb equity.fundamental.management --provider convexvalue --symbol AAPL
openbb equity.fundamental.management_compensation --provider convexvalue --symbol AAPL
openbb equity.fundamental.employee_count --provider convexvalue --symbol AAPL
openbb equity.historical_market_cap --provider convexvalue --symbol AAPL
openbb equity.ownership.share_statistics --provider convexvalue --symbol AAPL

# ownership, insider/government trades, SEC filings, calendars, macro, ETF, index & screener
openbb equity.ownership.major_holders --provider convexvalue --symbol AAPL
openbb equity.ownership.institutional --provider convexvalue --symbol AAPL
openbb equity.ownership.form_13f --provider convexvalue --symbol 0001067983
openbb equity.ownership.insider_trading --provider convexvalue --symbol AAPL --limit 20
openbb equity.ownership.insider_trading --provider convexvalue --symbol AAPL --statistics true
openbb equity.ownership.government_trades --provider convexvalue --symbol NVDA
openbb equity.fundamental.filings --provider convexvalue --symbol AAPL --form_type 10-K
openbb equity.fundamental.filings --provider convexvalue --cik 0000320193
openbb equity.discovery.filings --provider convexvalue --limit 20
openbb equity.calendar.earnings --provider convexvalue --start_date 2026-04-20 --end_date 2026-04-27
openbb economy.calendar --provider convexvalue --start_date 2026-04-20 --end_date 2026-04-27
openbb economy.risk_premium --provider convexvalue
openbb economy.indicators --provider convexvalue --symbol GDP
openbb fixedincome.government.treasury_rates --provider convexvalue
openbb fixedincome.government.yield_curve --provider convexvalue
openbb etf.info --provider convexvalue --symbol SPY
openbb etf.holdings --provider convexvalue --symbol SPY --limit 20
openbb etf.sectors --provider convexvalue --symbol SPY
openbb etf.countries --provider convexvalue --symbol SPY
openbb etf.equity_exposure --provider convexvalue --symbol AAPL
openbb etf.nport_disclosure --provider convexvalue --symbol SPY
openbb etf.search --provider convexvalue --query S&P
openbb index.constituents --provider convexvalue --symbol sp500
openbb index.constituents --provider convexvalue --symbol sp500 --historical true
openbb index.available --provider convexvalue
openbb index.snapshots --provider convexvalue --symbol ^GSPC,^NDX
openbb index.search --provider convexvalue --query NASDAQ
openbb equity.search --provider convexvalue --query Apple
openbb equity.search --provider convexvalue --mode directory --query AAPL --limit 10
openbb equity.screener --provider convexvalue --mktcap_min 100000000000 --sector Technology --limit 20
```

CV-only commands (`convexvalue.options.*`, `convexvalue.equity.lookup`,
`convexvalue.ownership.*`, `convexvalue.market.*`,
`convexvalue.fundamental.{dcf,custom_dcf,owner_earnings,enterprise_values,financial_scores}`
— only endpoints with no official OpenBB V5 shared route;
the feed is the command, never a `--feed` flag):

```bash
# contract history (both dates are required). The symbol is an OCC option
# contract ticker: a bare (SPY260918C00600000) or space-padded
# ("SPY   260918C00600000") code is auto-normalized to the O:-prefixed wire
# form (the gateway 502s without the prefix), a bare underlying (SPY) or a
# non-string is a parameter error before any request; an expired or 0-trade
# window answers the Massive 0-bar shape (resultsCount: 0, no results key)
# as a valid empty result (results=[], metadata returned=0)
openbb convexvalue.options.historical --symbol O:SPY260918C00600000 --start_date 2026-06-15 --end_date 2026-07-02

# single-day OHLCV (date, or start_date/end_date; always a YYYY-MM-DD wire day;
# the same OCC contract-ticker normalization and bare-underlying rejection apply)
openbb convexvalue.options.open_close --symbol O:SPY260918C00600000 --date 2026-09-02

# read-only SQL over options_snapshots — a POST route (dynamic columns;
# row_count/truncated in metadata; no --provider needed; SQL with commas
# and semicolons passes through verbatim — GET parameter validation would
# reject them)
openbb convexvalue.options.query --sql "SELECT underlying_ticker, SUM(open_interest) AS total_oi FROM options_snapshots GROUP BY 1 ORDER BY total_oi DESC LIMIT 5"

# server-side screen (POST: structured columns/filters)
openbb convexvalue.options.screen --underlying_symbol SPY --min_open_interest 1000 \
  --extra_filters '[{"field": "delta", "op": "gte", "value": 0.3}]'

# exact identifier lookup (exactly one of --cik / --cusip / --isin / --symbol)
openbb convexvalue.equity.lookup --cik 0000320193
openbb convexvalue.equity.lookup --isin US0378331005

# latest cross-market 13F ownership filings stream
openbb convexvalue.ownership.filings --limit 20

# deep ownership: beneficial ownership, 13F analytics & fund disclosures
openbb convexvalue.ownership.beneficial_ownership --symbol AAPL --limit 20
openbb convexvalue.ownership.holder_performance --cik 0001067983 --limit 10
openbb convexvalue.ownership.holder_industry_breakdown --cik 0001067983 --year 2025 --quarter 4
openbb convexvalue.ownership.industry_summary --year 2025 --quarter 4 --limit 20
openbb convexvalue.ownership.fund_holders --symbol VFIAX --limit 20
openbb convexvalue.ownership.fund_holders_search --name "Vanguard 500"

# global exchange market hours & holiday calendars
openbb convexvalue.market.hours --exchange NASDAQ
openbb convexvalue.market.hours
openbb convexvalue.market.holidays --exchange NASDAQ --start_date 2026-01-01 --end_date 2026-12-31 --limit 20

# FMP valuation & financial scores (no --provider needed)
openbb convexvalue.fundamental.dcf --symbol AAPL
openbb convexvalue.fundamental.dcf --symbol AAPL --levered true
openbb convexvalue.fundamental.custom_dcf --symbol AAPL --revenue_growth_pct 8.5 --ebitda_pct 32 --limit 5
openbb convexvalue.fundamental.owner_earnings --symbol AAPL --limit 5
openbb convexvalue.fundamental.enterprise_values --symbol AAPL --period quarter --limit 8
openbb convexvalue.fundamental.financial_scores --symbol AAPL
```

`equity.ownership.major_holders --provider convexvalue --symbol AAPL` answers the per-holder
analytics for one 13F period; `convexvalue.ownership.filings` lists the
latest 13F-HR filings market-wide. The deep-ownership commands read the
remaining FMP ownership/discovery endpoints:

- `convexvalue.ownership.beneficial_ownership --symbol AAPL` — Section 13G/13D
  acquisition-of-beneficial-ownership filings of one issuer: the reporting
  person's stake, voting/dispositive powers and `percent_of_class`
  (normalized fraction); sorted by filing date descending.
- `convexvalue.ownership.holder_performance --cik 0001067983` — one
  institution's portfolio performance summaries (page 0-based, optional):
  portfolio size, turnover and the 1/3/5-year and since-inception returns;
  every `*Percentage` / `turnover` figure is a normalized fraction; sorted
  by period date descending.
- `convexvalue.ownership.holder_industry_breakdown --cik 0001067983` — one
  institution's industry weights for one 13F period (`year` + `quarter`
  together, both omitted = the latest ended UTC quarter); sorted by weight
  descending.
- `convexvalue.ownership.industry_summary --year 2025 --quarter 4` — the
  market-wide aggregate invested value per industry for one 13F period;
  sorted by value descending.
- `convexvalue.ownership.fund_holders --symbol VFIAX` — one fund's latest
  disclosed holders (shares, change, weight as a fraction); sorted by
  shares descending.
- `convexvalue.ownership.fund_holders_search --name "Vanguard 500"` — fund
  entity/series/class directory search with addresses and SEC file numbers.

`convexvalue.market.hours` answers one exchange's market-hours snapshot
(`--exchange NASDAQ`, optional `--timestamp`) or every exchange's (omit
`--exchange`, sorted by exchange); `convexvalue.market.holidays` answers one
exchange's holiday calendar (`--exchange` required, optional
`--start_date`/`--end_date` sent upstream as `from`/`to`, sorted by date
ascending). `is_market_open` / `is_closed` keep a real `False`; missing
prints stay `null`.

### FMP valuation & financial scores semantics (`convexvalue.fundamental.*`)

- `dcf` reads `discounted-cash-flow` (`--levered true` reads the levered
  variant). Upstream prints the market price under the title-case `"Stock
  Price"` key (`stockPrice`/`stock_price` accepted too); the row carries the
  `levered` flag of the endpoint actually read.
- `custom_dcf` reads `custom-discounted-cash-flow` (`--levered true` reads the
  levered variant). Only the set assumption parameters travel (`--revenue_growth_pct`,
  `--ebitda_pct`, `--tax_rate`, `--beta`, ... — 18 optional floats; `NaN`/`Inf`
  or a boolean is a parameter error). Rows are normalized to snake_case
  (upstream's `costofDebt` misspelling maps to `cost_of_debt`), sorted by
  numeric `year` descending and truncated locally to `--limit`.
- `owner_earnings` / `enterprise_values` read the per-period series, sorted by
  `date` descending and truncated locally to `--limit` (`enterprise_values`
  also takes `--period annual|quarter`, sent upstream).
- `financial_scores` reads the latest Altman Z / Piotroski F snapshot with the
  inputs behind them (working capital, total assets, retained earnings, EBIT,
  market cap, total liabilities, revenue).
- Shared boundaries: an empty upstream list is an empty success (`results=[]`);
  an error payload or non-array body raises; rows arriving but none usable is
  a failure, never a silent empty. Missing prints (`""` / `"NA"` / `"N/A"`)
  read as `null` while a real `0` stays `0`. Symbols accept the library form
  (`BRK.B` travels as `BRK-B`); a blank or non-string `--symbol` is rejected
  before any request.

### The official `OptionsChainsData` output

`derivatives.options.chains` answers with the official model: one record per contract on
the CLI/REST wire (one contract — one line), a columnar pandas-ready object
in Python (`.dataframe`, `.expirations`, `.straddle`, ...). CV prints
`implied_volatility` and `day_change_percent` as decimals and they pass
through untranslated (no double conversion). Provider-only cells
(`break_even_price`, `vwap`, `prev_close`, `exercise_style`,
`last_trade_price`, `fetched_at`, `underlying_change_to_break_even`) ride
along as declared extension columns; missing cells stay `null`, a real `0`
stays `0`, and every column carries exactly one cell per contract (never
silently zipped shorter). An empty chain is a success with `[]`.

### Client-side chain slicing filters

CV's upstream `POST /api/data/chains` accepts only `symbol` and `params` — there is no
server-side filter — so `derivatives.options.chains --provider convexvalue` slices the
flattened rows locally, before the model is built. All filters are optional and AND
together; every filter unset answers the whole chain exactly as before:

- `expiration`: one or more comma-separated `YYYY-MM-DD` dates (set membership);
- `dte_min` / `dte_max`: bounds on the contract's days to expiration (UTC-day floored at 0);
- `option_type`: `'call'` or `'put'` (case-insensitive: `'CALL'` and `' Put '` normalize; any
  other string, or a non-string, is a parameter error before any request);
- `strike_min` / `strike_max`: bounds on the strike price (finite, non-negative);
- `strike_count`: per expiration, keep this many unique strikes closest to the money
  (the chain's `underlying_price`, else the midpoint of the expiration's remaining unique
  strikes; ties break toward the lower strike). Applied after the other filters.

Bad values (`--expiration 20260918` — the CLI's `ast.literal_eval` types bare tokens —
blank strings, `2026-02-30`, `dte_min > dte_max`, `strike_min > strike_max`, a `bool` filter
(`--dte_min true`, JSON `"strike_count": true`, or the string spellings `'true'`/`'FALSE'`),
`NaN`/`Inf` strikes, `option_type='straddle'`) are parameter errors before any upstream
request — the strict gate holds at the OpenBB Core `ExtraParams` layer too, not only in the
package's own validators. The metadata reports the slice next to the raw upstream size:
`metadata == {'returned': <filtered rows>, 'contract_count': <raw upstream count>}`;
a filter matching 0 rows is a valid empty chain, not an error.

### Strict `str`-only text/identifier parameters

The OpenBB CLI runs `ast.literal_eval` on every token, so a bare pure-digit value arrives
typed (`--cik 1067983` becomes the `int` `1067983`). Across this package's `query`, `name`,
`symbol`, `cik`, `cusip` and `isin` parameters, a non-string value is rejected with a clean
`ValidationError` (0 upstream requests) telling the caller to quote pure digits as
`--cik '"1067983"'` or use `--batch` — never a silent `str(value)` coercion (a CIK/CUSIP's
leading zeros would be lost) and never a raw `AttributeError` from the official
`to_upper` validators.

### SQL `query` through every entry point (POST body)

`convexvalue.options.query` is the second POST command: its body carries
`sql` and `max_rows`. Because the SQL rides in the POST body, it may contain
commas `,` and semicolons `;` verbatim (GET parameter validation would
reject them); `GROUP BY 1, ...` and a trailing `;` are safe. The same request
works through every entry point:

- official CLI: `openbb convexvalue.options.query --sql "SELECT underlying_ticker, SUM(open_interest) AS total_oi FROM options_snapshots GROUP BY 1;"` (no `--provider`);
- Python SDK / in-process: `await query(ConvexvalueOptionsQueryQueryParams(sql="...", max_rows=5))`;
- batch/NDJSON: `{"command": "convexvalue.options.query", "params": {"sql": "SELECT ... ;", "max_rows": 5}}`.

### Structured `extra_filters` through every entry point

`convexvalue.options.screen` is the POST command: its body carries `columns`
and `extra_filters` as arrays. The field accepts a JSON array **or** a list,
so the same request works:

- official CLI locally: `--extra_filters '[{"field": "open_interest", "op": "gte", "value": 4}]'`
  (the CLI evaluates the literal into a list before validation);
- batch/NDJSON: `{"command": "convexvalue.options.screen", "params": {"extra_filters": [{"field": "open_interest", "op": "gte", "value": 4}]}}`;
- in-process: `ConvexvalueOptionsScreenerQueryParams(extra_filters=[...])`.

Invalid JSON is a parameter error before any upstream request; the upstream
always receives structured `{field, op, value}` objects, never text.

### Historical price semantics (interval, adjustment, segmentation)

`equity.price.historical`, `etf.historical` and `index.price.historical` read the ten FMP
chart endpoints through the CV proxy (equities, ETFs and `^`-prefixed indices all work):

- **Daily (`interval=1d`)**: `adjustment` picks the endpoint — `splits_only` (default)
  → `historical-price-eod/full`, `splits_and_dividends` →
  `historical-price-eod/dividend-adjusted`, `unadjusted` →
  `historical-price-eod/non-split-adjusted`. Only `full` carries
  `change` / `change_percent` / `vwap`; the adjusted shapes map `adjOpen`/`adjHigh`/
  `adjLow`/`adjClose` onto the OHLC columns. The `light` endpoint is intentionally unused
  (no OHLC, unreachable from the official parameter space).
- **Intraday (`1m`/`5m`/`15m`/`30m`/`1h`/`4h`)**: each interval maps to its own
  `historical-chart/<unit>` endpoint (all six resolve — no silent breakage like the official
  openbb-fmp 1.6.1 helper for `15m`/`30m`/`4h`). The request carries `nonadjusted`:
  `false` for the two adjusted modes, `true` for `unadjusted`. Bar timestamps stay naive
  `America/New_York` local time (no timezone conversion); rows get the requested `symbol`
  stamped (the intraday upstream omits it).
- **Default lookback**: omitting `start_date` counts back per interval from the explicit
  `end_date` or the current New York date — `1m` 5 days, `5m` 10, `15m` 15, `30m` 30,
  `1h` 60, `4h` 90, `1d` 90. An unparseable `end_date` skips the default so the parameter
  layer reports it.
- **Segmentation**: upstream caps every call's rows, so each window is split
  (oldest-first segments) — at most 3650 calendar days per daily call (far under the
  5000-row cap) and per-interval intraday budgets whose trading-day worst case stays
  strictly below the probed per-call row maxima (1m 1170 / 5m 624 / 15m 832 / 30m 273 /
  1h 438 / 4h 247 rows — bars only print on trading days, ~5 of every 7 calendar days).
  Segments are contiguous and non-overlapping; rows are de-duplicated on `(symbol, date)`
  and returned ascending. Comma-separated multi-symbol requests (accepted on the CLI via
  the `multiple_items_allowed` schema extra) fan out one segmented read per symbol.
- **Partial bar**: when the US regular session (Mon–Fri 09:30–16:00 ET) is open and the
  newest bar's day equals the current New York date, the command raises the official
  `OpenBBWarning` (last bar may be a partial-session snapshot); the metadata stays exactly
  `{returned: n}`.

### News semantics (official openbb_fmp request mode)

- Every call sends **one** upstream request whose `page` and `limit` pass
  through verbatim (`page` 0..100, `limit` 1..250, default 100 — FMP's caps).
  The command answers exactly that page: rows come back sorted newest first,
  and the metadata is `{feed, page, limit, returned}`. The caller pages by
  re-issuing the command with a bigger `--page` (the official openbb_fmp
  contract; no `offset`, no `has_more`/`total`/`coverage`).
- `news.company` with `--press_release false` (default) reads `news/stock`
  (or `news/stock-latest` without a symbol); `--press_release true` reads
  `news/press-releases` (or `news/press-releases-latest` without a symbol).
- `news.world` uses `--topic` (`general`, `fmp_articles`, `press_releases`,
  `stocks`, `forex`, `crypto`); for `forex`, `crypto`, `stocks`, and
  `press_releases`, passing `--symbol` reads the dated pair/symbol feed while
  omitting it reads the market's latest page (`*-latest`). `general` and
  `fmp_articles` reject `--symbol`.
- `start_date`/`end_date` pass through as `from`/`to` on dated feeds, exactly
  as given. On the undated endpoints (`*-latest`, `fmp-articles`) the command
  warns `start_date and end_date are not supported for this endpoint.` (the
  official openbb_fmp world_news text) and keeps the request moving. When
  `start_date`/`end_date` are omitted on `news.world`, they stay `None` — the
  standard WorldNews model's auto-populated 2-week window is overridden, so the
  undated endpoints never send a surprise window (and never warn).
- A failed request stays a failure: an HTTP 200 error payload (a bare string,
  a `{"Error Message": ...}` object, a `{"status": "ERROR", ...}` row) never
  poses as an empty page. A page mixing valid rows with malformed ones keeps
  its valid rows (a row without a title/URL or a parseable date is malformed).
  An empty page (`[]`) is an empty success.

## Tests

```bash
cd packages/openbb-convexvalue
python -m pytest
```

The suite mocks CV with `httpx.MockTransport` (no network, no credentials) and
asserts the exact upstream bodies: the 32-field chain `params`, the screen
filters after `extra_filters` parsing, the SQL/`max_rows` body, the aggregate
and open-close bodies, the FMP news single-request page+limit passthrough
(dated bodies verbatim, undated-endpoint warnings, HTTP 200 error payloads,
empty-page success) and the chart endpoints' interval/adjustment routing with
segmented windows, de-duplication, adj-key mapping and the partial-bar
warning. It also covers the official-model mapping (aligned
columns, null/zero semantics, empty chain), empty results, malformed rows,
429 stop semantics and redaction. Payload-shape short circuits live in
`test_payload_shapes.py`: a screen answer missing either `columns` or `rows`,
or a day answer carrying only the request echo (`symbol`/`from`), is a failed
request; an empty `{}` stays the documented "no bar" answer, and the Massive
`mas/aggs` 0-bar shape (`resultsCount: 0` with no `results` key) is a valid
empty answer while an echo-only or truncated body is not. The option-bars/
option-daily `symbol` accepts bare and space-padded OCC contract codes
(normalized to `O:...` on the wire) and rejects a bare underlying, blank,
`O:` alone and non-strings before any request.
