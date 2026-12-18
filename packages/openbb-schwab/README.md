# openbb-schwab

Single-source OpenBB extension for US market data through an **authorized
`schwab-api` service**. Package boundaries:

- no Schwab credentials live here — `services/schwab-api` owns the OAuth
  tokens and proxies Schwab REST JSON untouched;
- one source per command: a request either answers with Schwab data or fails
  with Schwab's own error;
- every row keeps `source="schwab"`, and missing cells stay `null` (they are
  data, not errors).

Provider id: `schwab` (`--provider schwab`). Import name:
`openbb_schwab`.

## Configuration

| variable | meaning |
| --- | --- |
| `SCHWAB_API_BASE_URL` | base URL of the authorized service (required; unset disables the source) |
| `SCHWAB_API_KEY` | optional service-side `X-API-Key` |

Error messages strip URL queries, mask `SCHWAB_API_KEY` and truncate upstream
bodies, so the CLI never prints a credential.

## Install

```bash
uv pip install openbb-schwab-0.1.0-py3-none-any.whl
```

Dependencies: `openbb-core>=2.0.1,<3`, `openbb-equity>=2.0.0,<3`, `openbb-derivatives>=2.0.0,<3`, `openbb-etf>=2.0.0,<3`, `openbb-index>=2.0.0,<3` (official V5
standard-model routers), `httpx>=0.27`. The wheel registers the
`openbb_provider_extension` (`schwab`) entry point, so `openbb-build` finds
the provider and, together with the shared router package, the command
table. No source tree, `PYTHONPATH` or `/tmp` is needed after installation.

## Commands

The public commands ride the shared standard models; `--provider schwab`
selects this source:

```bash
export SCHWAB_API_BASE_URL=http://127.0.0.1:8010

# US equity quote
openbb equity.price.quote --provider schwab --symbol AAPL

# futures root quote (root resolves to the front month upstream)
openbb equity.price.quote --provider schwab --symbol /ES

# daily history (closed window; intraday intervals: 1m 5m 10m 15m 30m)
openbb equity.price.historical --provider schwab --symbol AAPL --start_date 2026-09-01 --end_date 2026-09-09
openbb equity.price.historical --provider schwab --symbol AAPL --interval 5m --start_date 2026-09-09 --end_date 2026-09-09 --extended false

# ETF daily history (the same candles under the shared ETF route)
openbb etf.historical --provider schwab --symbol SPY --start_date 2026-09-01 --end_date 2026-09-09

# index daily history (SPX/NDX/DJI/COMPX/RUT/VIX and ^-prefixed aliases)
openbb index.price.historical --provider schwab --symbol ^GSPC --start_date 2026-09-01 --end_date 2026-09-09

# option chain (dte and strike_count are mandatory; Schwab 502s on unfiltered chains)
openbb derivatives.options.chains --provider schwab --symbol AAPL --dte 45 --strike_count 20
```

Semantics worth knowing:

- symbols are normalized before dialing: index aliases (`SPX`, `^GSPC`,
  `^SPX`, `NDX`, `^NDX`, `DJI`, `^DJI`, `COMPX`, `IXIC`, `^IXIC`, `RUT`,
  `^RUT`, `VIX`, `^VIX`) map to Schwab's `$`-prefixed wire spelling
  (`$SPX`, ..., quotes add `indicative=true`), and US single-letter
  share-class tickers map to the Schwab REST slash form (`BRK.B` -> `BRK/B`,
  also on the option chain) — the returned rows always keep the caller's
  requested spelling (`symbol=BRK.B`, `symbol=^GSPC`);

- futures roots quote the front-month contract: a root with the Schwab
  leading slash (`/ES`, `/NQ`, `/YM`, `/RTY`, `/GC`, `/CL`, ...) is resolved
  upstream to the front month, and the payload is keyed by the resolved
  contract — the adapter reads that sole entry and keeps `symbol` at the
  requested root while `contract_symbol` (set for futures contracts only)
  carries the resolved contract (`symbol=/ES` -> `contract_symbol=/ESH27`)
  and `asset_type` is the upstream `assetMainType` (`FUTURE` / `EQUITY` / `INDEX`; null otherwise).
  The quote route accepts one symbol per call, so the fallback only ever
  picks a payload's single entry (several entries or none fail with an empty
  response). Upstream answers a null `netPercentChange` for futures, so
  `change_percent` is derived as `change / prev_close` (a normalized decimal);
  for `assetMainType: FUTURE`, `year_high`/`year_low` are null and K-lines
  for roots (the unadjusted spliced front-month series, via
  `equity.price.historical`) can show a roll gap at the roll — request a
  specific contract (`/ESH27`) for one delivery month;

- quotes expose both Schwab's reference block and session-separated figures:
  `close` (`regular.regularMarketLastPrice`), `last_timestamp` / `regular_timestamp`
  (America/New_York naive datetimes), `market_status` (`regular` / `pre_market` /
  `after_hours` / `closed`), `regular_change` / `regular_change_percent`,
  `extended_change` / `extended_change_percent`, and `name` (from
  `reference.description`). All three percent columns follow OpenBB's normalized
  decimal convention (`0.0437` = `4.37%`, declaring `x-unit_measurement: "percent"`
  and `x-frontend_multiply: 100`). Schwab rolls
  `quote.closePrice` (`prev_close`) over to the latest regular close around
  03:30 ET (and adjusts it on ex-dividend dates); during extended hours when
  `prev_close` differs from `close`, `change` / `change_percent` stay Schwab's
  raw move vs `prev_close` while `extended_change` / `extended_change_percent`
  hold the move vs `close`, and an `OpenBBWarning` flags the baseline mismatch;
- daily bars are dated by their America/New_York day; intraday bars are
  America/New_York naive datetimes;
- an omitted `start_date` gets the official per-interval default lookback
  (counted back from `end_date` when given, otherwise from the ET trading day)
  so one call never asks for an unbounded window the service would silently
  cap:

  | interval | default `start_date` |
  | --- | --- |
  | `1m` | today - 5 days |
  | `5m` | today - 10 days |
  | `10m`, `15m` | today - 15 days |
  | `30m` | today - 30 days |
  | `1d` | today - 90 days |
  | `1w` | today - 365 days |
  | `1M` | today - 1095 days |

  An explicit `start_date` always wins; `end_date` stays `None` unless given;
- during the US regular session (Mon-Fri 09:30-16:00 America/New_York), when
  the newest bar is dated the ET day that is still trading, the command emits
  the official `openbb_core` `OpenBBWarning`: `<symbol>: US market is currently
  open; the last bar may be a partial-session snapshot (OHLCV not final)`.
  Pre-market, after-hours, weekends and any earlier last bar stay silent. The
  row itself is unchanged data and `metadata` stays `{"returned": n}`;
- `etf.historical` and `index.price.historical` answer the same candles as
  the equity read (the fetchers, models, default lookbacks and partial-bar
  warning are identical); ETF symbols pass through plain, index aliases dial
  the `$` form above;
- the price history is one upstream request (official openbb_fmp pattern):
  `symbol`/`interval`/`extended` pass through and `start`/`end` carry the
  ET-anchored window when given; `adjustment` accepts only `splits_only`
  (default, matching Schwab's split-adjusted bars) and rejects other modes at
  validation time; Schwab caps a response at 40,000 candles and
  silently drops the oldest bars beyond it — the command reports exactly what
  upstream answered (ascending, clipped to the requested window), never a
  partial read and no `truncated` flag;
- a candle without a valid numeric `datetime` (missing/None/bool/text) is
  skipped with a warning: the page's valid bars survive, a malformed bar never
  raises a bare TypeError;
- the option chain answers with the **official `OptionsChainsData` model**:
  one row per contract on the CLI/REST wire (one contract — one line), a
  pandas-ready columnar object in Python with the official properties
  (`dataframe`, `expirations`, `straddle`, ...). Schwab's percent prints
  (`volatility`, `percentChange`) are normalized to the official decimal
  convention; provider-only cells (`break_even_price`, `exercise_style`,
  `theoretical_price`, `last_trade_price`, `fetched_at`) ride along as
  declared extension columns; `metadata.contract_count` is Schwab's
  server-reported total; an empty chain is a success with `[]`.

## Tests

```bash
cd packages/openbb-schwab
python -m pytest
```

The suite mocks the service with `httpx.MockTransport` (no network, no
credentials) and asserts the exact upstream requests: quote `symbols`, the
option chain `dte`/`strike_count`, the single history request with its
America/New_York ISO 8601 `start`/`end` datetime bounds, malformed-candle skipping, ascending
ordering, the official-model mapping (aligned columns, null/zero semantics,
empty chain) and the 503/`invalidSymbols`/redaction paths.
