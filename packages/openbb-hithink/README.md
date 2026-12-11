# openbb-hithink

Standalone OpenBB V5 single-source extension for **Tonghuashun (HiThink) Financial Data REST API** (`https://fuyao.aicubes.cn`).

## Credentials

Follows official OpenBB V5 credential loading (`user_settings.json` > process env > `~/.openbb_platform/.env`):

- `HITHINK_API_KEY` (required; falls back to `HITHINK_FINANCE_API_KEY` when `HITHINK_API_KEY` is unset; `user_settings.json` key: `hithink_api_key`)
- `HITHINK_BASE_URL` (optional; default `https://fuyao.aicubes.cn`; `user_settings.json` key: `hithink_base_url`)

Apply for a free personal API Key at `https://fuyao.aicubes.cn/admin/`.

## Official OpenBB V5 Shared Commands (`--provider hithink`)

| Router | Commands |
| --- | --- |
| `openbb-equity` | `equity.price.quote`, `equity.price.historical`, `equity.search`, `equity.fundamental.{income,balance,cash,ratios,metrics,dividends,historical_splits,filings}`, `equity.calendar.ipo` |
| `openbb-index` | `index.available`, `index.constituents`, `index.snapshots`, `index.price.historical` |
| `openbb-etf` | `etf.search`, `etf.info`, `etf.historical`, `etf.holdings`, `etf.sectors` |
| `openbb-derivatives` | `derivatives.futures.{instruments,info,historical}` |
| `openbb-news` | `news.company`, `news.world` |

## HiThink-Exclusive Commands (`hithink.*`)

- `hithink.meta.*`: `tickers_list`, `tickers_search`, `trading_days`
- `hithink.a_share.*`: `adjustment_factors`, `auction_{snapshot,benchmark,opportunities,opportunity_dates}`, `limit_{up,down,break}_pool`, `limit_up_{ladder,statistics}`, `hot_stock_{list,list_history,rank_trend}`, `skyrocket_list`, `dragon_tiger_{list,institution,department_record,department_history}`, `abnormal_monitor`, `anomaly_{list,stock}`
- `hithink.index.*`: `by_stock`
- `hithink.hk_share.*`: `ipo_{applications,calendar,detail}`
- `hithink.fund.*`: `company_detail`, `market_snapshot`, `nav`, `nav_snapshot`, `returns`, `performance_indicators`, `drawdowns`, `{stock,bond}_history`, `{stock,bond}_report_dates`, `asset_allocation`, `holders_{detail,top}`, `manager_{detail,experience,performance,style}`, `financial_indicators`, `income`, `balance`, `diagnostics`, `dividends`, `offerings`, `news`, `quota_{summary,list}`, `backtest_{indicators,result}`
- `hithink.futures.*`: `variety_plates`, `contracts_list`, `main_continuous_list`, `main_list`, `secondary_main_list`, `commodity_index_list`, `intraday`, `positions_{variety_daily,company_variety_daily,contract_daily,contract_historical,company_list}`, `basis_{latest,historical}`, `warehouse_receipts`, `trading_schedule`, `session_timeline`
- `hithink.options.*`: `varieties`, `contracts`, `contract_detail`, `daily`, `intraday`, `session_timeline`
- `hithink.news.*`: `article_detail`, `topics`, `anomaly_analysis`, `flash_refresh`, `notice_{list,detail}`
- `hithink.dumps.*`: `daily_k`, `daily_k_10d`, `adjustment_factors`

Client-only endpoints (`端内专用`, e.g. `capital-flow`, `high-frequency`, `chip-shape`, `etf-net-flow`, `turnover-prediction`, `new-concepts`, `news/events/search`, `futures/fundamentals`) are intentionally excluded.
