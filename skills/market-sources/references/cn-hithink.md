# 同花顺 hithink：A 股全量能力（26 共享路由 + 89 专属路由）

`openbb-hithink` 把 26 项有 OpenBB 标准模型的能力挂载到官方共享路由（`--provider hithink`），其余 89 项同花顺独有能力按业务域挂在 `hithink.*` 下。凭据：`HITHINK_API_KEY`（兼容 `HITHINK_FINANCE_API_KEY`），可选 `HITHINK_BASE_URL`。

**通用规则**

- **日期参数一律 `YYYY-MM-DD`**（如 `--date 2026-12-11`）；8 位纯数字（`20261201`）被 OpenBB CLI 解析为整数触发校验错误。
- **`obb.derivatives.futures.info` 必须关键字传参**：写 `symbol="IC2612.CFE", provider="hithink"`；位置传参与 OpenBB 生成的 `(provider, **kwargs)` 签名冲突。
- **预签名链接安全**：`hithink.dumps.*` 返回的 `presigned_url` 是短期授权凭据（约 5 分钟–1 小时有效），仅在进程内直接下载，不要打印到对话或持久化日志。
- **端内边界**：主力资金流向、高频动向、筹码形态等标注「端内专用」的接口仅在同花顺 AI 客户端内可用，不在本扩展范围内。
- `equity.price.quote` 的 symbol 支持逗号多股批量（`600519.SH,000001.SZ`）；快照无中文名 `name`，需配合 `equity.search`。免费档高并发偶发瞬时 `code=5003`，已内置 `(1s, 3s, 8s)` 退避重试。
- **涨跌幅口径**：共享路由 `equity.price.quote`、`index.snapshots` 的标准 `change_percent` 已归一化为小数（`0.0125` = `1.25%`）；`hithink.*` 专属路由及透传的 `*_pct` 字段（如 `price_change_ratio_pct`、`turnover_ratio_pct`）保留上游原始百分点（`9.98` = `9.98%`）。

## 1. 26 条官方共享路由（`--provider hithink`）

| 域 | 路由 |
| --- | --- |
| 行情 | `equity.price.quote`（`1d` 快照，多股批量；`.SH`/`.SZ`/`.BJ`，别名 `.SS`/`.XSHG`/`.XSHE` 自动归一）、`equity.price.historical`（`1d`/`1w`/`1M`；`1w`/`1M` 走原生批量端点；默认近 365 天，最长 10 年）、`index.price.historical` |
| 检索 | `equity.search`（`asset_type` 可选，默认 `a-share`） |
| 基本面 | `equity.fundamental.{income,balance,cash}`、`equity.fundamental.ratios`（`report` 传 HiThink 报告码如 `2025-3`）、`equity.fundamental.metrics`、`equity.fundamental.historical_splits`（除权）、`equity.fundamental.dividends`（分红）、`equity.fundamental.filings`（公告列表；`limit`、`ctime` 游标、`classify`） |
| 日历 | `equity.calendar.ipo`（`market`：`sh_sz`/`bj`…；`status`：`upcoming` 等） |
| 指数板块 | `index.available`（`tag`：`cn_concept`/`industry`/`region`/`tszs`）、`index.constituents`、`index.snapshots` |
| 基金 | `etf.info`、`etf.holdings`、`etf.historical`（仅 `1d`）、`etf.search`（`asset_type` 默认 `fund-etf,fund-lof,fund-otc,fund-reits`）、`etf.sectors` |
| 期货 | `derivatives.futures.instruments`（品种目录）、`derivatives.futures.info`（合约信息）、`derivatives.futures.historical`（日线） |
| 新闻 | `news.company`（单只 A 股分时新闻）、`news.world`（6 栏目快讯；详见 news-calendars.md） |

```bash
openbb equity.fundamental.income --provider hithink --symbol 600519.SH --period annual --limit 4
openbb equity.fundamental.ratios --provider hithink --symbol 300033.SZ --report 2025-3
openbb equity.fundamental.metrics --provider hithink --symbol 600519.SH,000001.SZ
openbb equity.fundamental.dividends --provider hithink --symbol 600519.SH
openbb equity.fundamental.filings --provider hithink --symbol 300033.SZ
openbb equity.calendar.ipo --provider hithink --market sh_sz --status upcoming
openbb index.available --provider hithink --tag cn_concept
openbb index.constituents --provider hithink --symbol 000300.SH
openbb etf.info --provider hithink --symbol 510300.SH
openbb etf.holdings --provider hithink --symbol 510300.SH
openbb derivatives.futures.instruments --provider hithink
openbb derivatives.futures.historical --provider hithink --symbol IC2612.CFE
```

## 2. 89 条 `hithink.*` 专属路由（无 `--provider`）

| 业务域 | 路由（示例） |
| --- | --- |
| A 股特色盘面 | `hithink.a_share.limit_up_pool` / `limit_down_pool` / `limit_break_pool` / `limit_up_ladder` / `limit_up_statistics`（涨跌停池与连板天梯）、`hithink.a_share.dragon_tiger_list` / `dragon_tiger_institution` / `dragon_tiger_department_record` / `dragon_tiger_department_history`（龙虎榜）、`hithink.a_share.hot_stock_list` / `hot_stock_list_history` / `hot_stock_rank_trend`（热榜）、`hithink.a_share.auction_snapshot` / `auction_benchmark` / `auction_opportunities` / `auction_opportunity_dates`（竞价）、`hithink.a_share.skyrocket_list`、`hithink.a_share.anomaly_list` / `anomaly_stock` / `abnormal_monitor`（异动）、`hithink.a_share.adjustment_factors` |
| 指数个股反查 | `hithink.index.by_stock`（`thscode` 必填） |
| 公募基金 | `hithink.fund.nav` / `nav_snapshot`（`range` 可选；`nav_type` 支持逗号批量）、`hithink.fund.quota_summary` / `quota_list`（QDII 额度）、`hithink.fund.holders_top` / `holders_detail`、`hithink.fund.asset_allocation`、`hithink.fund.performance_indicators` / `returns` / `drawdowns` / `backtest_result` / `backtest_indicators` / `diagnostics`、`hithink.fund.manager_detail` / `manager_experience` / `manager_performance` / `manager_style`、`hithink.fund.company_detail` / `offerings` / `market_snapshot` / `news` / `dividends`、`hithink.fund.{income,balance}`、`hithink.fund.financial_indicators`、`hithink.fund.stock_history` / `stock_report_dates` / `bond_history` / `bond_report_dates` |
| 国内期货 | `hithink.futures.main_list` / `main_continuous_list` / `secondary_main_list`（主力合约）、`hithink.futures.contracts_list` / `commodity_index_list` / `variety_plates`、`hithink.futures.positions_contract_daily` / `positions_contract_historical` / `positions_variety_daily` / `positions_company_list` / `positions_company_variety_daily`（持仓）、`hithink.futures.basis_latest` / `basis_historical`（基差）、`hithink.futures.warehouse_receipts`（仓单）、`hithink.futures.intraday`、`hithink.futures.trading_schedule` / `session_timeline` |
| 国内期权 | `hithink.options.varieties` / `contracts` / `contract_detail` / `daily` / `intraday` / `session_timeline` |
| 港股新股 | `hithink.hk_share.ipo_calendar` / `ipo_applications` / `ipo_detail` |
| 新闻扩展 | `hithink.news.notice_list` / `notice_detail`（公告解读）、`hithink.news.article_detail` / `flash_refresh` / `topics` / `anomaly_analysis` |
| 全市场导出 | `hithink.dumps.daily_k`（10 年日线 Parquet）、`hithink.dumps.daily_k_10d`（近 10 日）、`hithink.dumps.adjustment_factors`（复权因子） |
| 元信息 | `hithink.meta.tickers_list` / `tickers_search` / `trading_days` |

```bash
openbb hithink.a_share.limit_up_pool --date 2026-12-11
openbb hithink.a_share.dragon_tiger_list --board_type all
openbb hithink.a_share.hot_stock_list --period day --limit 30
openbb hithink.a_share.auction_snapshot --thscodes 600519.SH
openbb hithink.index.by_stock --thscode 600519.SH
openbb hithink.news.notice_detail --seq '"60233885"'
openbb hithink.fund.nav --thscode 510300.SH --range month
openbb hithink.fund.quota_summary
openbb hithink.futures.positions_contract_daily --thscode IC2612.CFE --variety IC --date 2026-12-11
openbb hithink.futures.basis_latest
openbb hithink.options.varieties
openbb hithink.dumps.daily_k
openbb hithink.dumps.daily_k_10d
openbb hithink.dumps.adjustment_factors
```

## 3. Python SDK 示例

```python
from openbb import obb

# 官方共享路由（显式 provider="hithink"）
inc = obb.equity.fundamental.income(symbol="600519.SH", period="annual", limit=4, provider="hithink")
val = obb.equity.fundamental.metrics(symbol="600519.SH,000001.SZ", provider="hithink")
etf_h = obb.etf.holdings(symbol="510300.SH", provider="hithink")
# 注意：derivatives.futures.info 必须关键字传 symbol=...（不要位置传参）
fut_info = obb.derivatives.futures.info(symbol="IC2612.CFE", provider="hithink")

# 同花顺专属路由（obb.hithink.*，无需 provider）
lhb = obb.hithink.a_share.dragon_tiger_list(board_type="all")
pos = obb.hithink.futures.positions_contract_daily(thscode="IC2612.CFE", variety="IC", date="2026-12-11")
avg_series = pos.extra["results_metadata"].get("average_item", [])
```

`results_metadata` 中常见 `average_item`（席位/个股均值序列）、`data_status`、分页游标（`ctime`、`offset`、`seq`）等键；SDK 统一经 `res.extra["results_metadata"]` 读取。
