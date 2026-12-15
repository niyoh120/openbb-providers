# 美股基本面、持股、SEC、宏观、ETF 与指数（convexvalue / FMP）

`convexvalue`（付费 FMP）通过官方共享路由（`--provider convexvalue`）与 CV 专属路由（无 `--provider`）覆盖以下全部能力。空结果返回 `results=[]`；缺值打印（`""`/`"NA"`/`"N/A"`）读作 `null`，真实 `0` 保留。

## 1. 财务报表与基础面（共享路由 `equity.fundamental.*` / `equity.*`）

| 能力 | 路由 | 要点 |
| --- | --- | --- |
| 三大报表 | `equity.fundamental.{income,balance,cash}` | `period` `annual`（默认）/`quarter`，`limit` 默认 5 |
| 报表增速 | `equity.fundamental.{income,balance,cash}_growth` | 同上；`yfinance`/`sec` 亦可交叉对照（`income_growth`/`balance_growth`/`cash_growth` 另有 `sec`） |
| TTM 与比率/指标 | `equity.fundamental.ratios`、`equity.fundamental.metrics` | `ratios` 的 `period` 含 `ttm`；`metrics` 的 `symbol` 在 convexvalue 为单标的（A 股 hithink 支持逗号批量） |
| 原始申报财报 | `equity.fundamental.reported_financials` | `statement_type` 默认 `balance`，`period` 默认 `annual` |
| 分部 / 地区收入 | `equity.fundamental.revenue_per_segment`、`equity.fundamental.revenue_per_geography` | 仅 `convexvalue` |
| 历史 EPS | `equity.fundamental.historical_eps` | `limit` 控制条数 |
| 电话会纪要 | `equity.fundamental.transcript` | 可按 `year`/`quarter` 过滤 |
| 一致预期与前瞻预测 | `equity.estimates.{historical,forward_eps,forward_ebitda,forward_sales}` | `historical` 含 `period`/`limit`；`forward_*` 含 `fiscal_period`（默认 `annual`）、`include_historical`。**`equity.estimates.consensus` 是 PriceTargetConsensus，`convexvalue` 不支持**（其 provider 仅 nasdaq 或 yfinance，`price_target` 同） |
| 公司档案 / 同行 | `equity.profile`、`equity.compare.peers` | `peers` 仅 `convexvalue` |
| 高管 / 薪酬 / 员工数 | `equity.fundamental.management`、`equity.fundamental.management_compensation`、`equity.fundamental.employee_count` | `management` 亦可用 `yfinance` 对照 |
| 历史市值 / 股本统计 | `equity.historical_market_cap`（含 `start_date`/`end_date`）、`equity.ownership.share_statistics` | 两者 `yfinance` 可对照 |
| 精确标识查询 | `convexvalue.equity.lookup` | 接受 `cik`/`cusip`/`isin`/`symbol` + `limit`；CIK/CUSIP 前导零必须保留（如 `cik="0000320193"`） |
| 股票搜索与筛选 | `equity.search`（`convexvalue` 下有 `mode`：默认 `search` 服务端关键词，`mode=directory` 一次性拉全量股票目录本地过滤/排序/翻页，另有 `limit`/`offset`/`exchange`）、`equity.screener`（仅 `convexvalue`，FMP company-screener；如 `mktcap_min=100_000_000_000`） | `equity.search` 的 5 家来源见 SKILL.md 速查 |

```bash
openbb equity.fundamental.income --provider convexvalue --symbol AAPL --period annual --limit 4
openbb equity.estimates.historical --provider convexvalue --symbol AAPL --limit 4
openbb equity.estimates.forward_eps --provider convexvalue --symbol AAPL
openbb equity.estimates.forward_ebitda --provider convexvalue --symbol AAPL
openbb equity.estimates.forward_sales --provider convexvalue --symbol AAPL
openbb convexvalue.equity.lookup --cik 0000320193
```

## 2. 估值与财务评分（`convexvalue.fundamental.*`，无 `--provider`）

| 任务 | CLI 示例 |
| --- | --- |
| DCF 公允价值（默认无杠杆） | `openbb convexvalue.fundamental.dcf --symbol AAPL` |
| 杠杆 DCF（含债务调整） | `openbb convexvalue.fundamental.dcf --symbol AAPL --levered true` |
| 自定义 DCF（只传要覆盖的假设，按年倒序） | `openbb convexvalue.fundamental.custom_dcf --symbol AAPL --revenue_growth_pct 8.5 --ebitda_pct 32 --limit 5` |
| 杠杆自定义 DCF | `openbb convexvalue.fundamental.custom_dcf --symbol AAPL --levered true --tax_rate 21` |
| 股东盈余（按报告期倒序） | `openbb convexvalue.fundamental.owner_earnings --symbol AAPL --limit 5` |
| 企业价值历史（`--period quarter` 查季度） | `openbb convexvalue.fundamental.enterprise_values --symbol AAPL --period quarter --limit 8` |
| 财务评分（Altman Z / Piotroski F 及输入项） | `openbb convexvalue.fundamental.financial_scores --symbol AAPL` |

- 五条命令共用 FMP `/stable` 端点经 CV 代理：空结果返回 `results=[]`；上游错误对象或非数组响应报错；有行但无一可用也是失败，不会伪装成空成功。`dcf`/`custom_dcf` 每行带 `levered` 标志，行级 `source` 为 `convexvalue`。
- `custom_dcf` 的 **18 个假设参数**（`revenue_growth_pct`、`ebitda_pct`、`depreciation_and_amortization_pct`、`cash_and_short_term_investments_pct`、`receivables_pct`、`inventories_pct`、`payable_pct`、`ebit_pct`、`capital_expenditure_pct`、`operating_cash_flow_pct`、`selling_general_and_administrative_expenses_pct`、`tax_rate`、`long_term_growth_rate`、`cost_of_debt`、`cost_of_equity`、`market_risk_premium`、`beta`、`risk_free_rate`）只传被设置的；`NaN`/`Inf` 或布尔值参数层报错。上游 `costofDebt` 拼写错误已映射为 `cost_of_debt`。
- 代码支持库内写法：`BRK.B` 自动转为 FMP 线上形式 `BRK-B`；空白或非字符串 `symbol` 请求前报错。

## 3. 共享持股与 13F（`--provider convexvalue`）

| 能力 | 路由与参数要点 |
| --- | --- |
| 股东结构汇总 | `equity.ownership.major_holders`（CV 另有 `year`/`quarter`/`page`） |
| 机构持仓 | `equity.ownership.institutional`（CV 支持 `year`+`quarter`） |
| 13F 持仓明细 | `equity.ownership.form_13f`（`symbol` 或 `cik` 二选一，CIK 前导零保留；`date`、`year`/`quarter`；`limit` 省略返回当期全部持仓行） |
| 内部人交易 | `equity.ownership.insider_trading`（`--statistics true` 追加季度统计；另有 `transaction_type`/`reporting_cik`/`page`） |
| 政客交易 | `equity.ownership.government_trades`（`chamber` 默认 `all`） |

```bash
openbb equity.ownership.major_holders --provider convexvalue --symbol AAPL --limit 20
openbb equity.ownership.insider_trading --provider convexvalue --symbol AAPL --statistics true --limit 50
```

## 4. 深度持股（`convexvalue.ownership.*`，无 `--provider`）

| 任务 | CLI 示例 |
| --- | --- |
| 最新全市场 13F 披露流 | `openbb convexvalue.ownership.filings --limit 10`（`symbol` 可选，`page` 翻页） |
| 受益所有权申报（Forms 3/4/5） | `openbb convexvalue.ownership.beneficial_ownership --symbol AAPL --limit 20` |
| 机构绩效摘要（按 CIK） | `openbb convexvalue.ownership.holder_performance --cik 0001067983 --page 0 --limit 10` |
| 机构行业配置 | `openbb convexvalue.ownership.holder_industry_breakdown --cik 0001067983 --year 2025 --quarter 4` |
| 全市场行业汇总（13F） | `openbb convexvalue.ownership.industry_summary --year 2025 --quarter 4 --limit 20` |
| 某基金的持有人 | `openbb convexvalue.ownership.fund_holders --symbol VFIAX --limit 20` |
| 基金公司检索 | `openbb convexvalue.ownership.fund_holders_search --name "Vanguard 500" --limit 10` |

- 百分比字段统一由上游百分点归一化为小数（`66.49` → `0.6649`），真实 `0` 保留为 `0.0`，缺值读作 `null`。
- `holder_industry_breakdown` 与 `industry_summary` 的 `year`+`quarter` **必须成对给**；都省略才读最近已结束季度。

## 5. SEC 披露（共享路由 `--provider convexvalue`）

| 任务 | CLI 示例 |
| --- | --- |
| 按 CIK 查披露（前导零保留） | `openbb equity.fundamental.filings --provider convexvalue --cik 0000320193` |
| 按代码查披露 | `openbb equity.fundamental.filings --provider convexvalue --symbol AAPL`（可加 `form_type`/`start_date`/`end_date`/`limit`） |
| 全市场最新申报流 | `openbb equity.discovery.filings --provider convexvalue --form_type 8-K --start_date 2026-11-20 --end_date 2026-12-15` |

> `equity.discovery.filings` 的受理日窗口（`end - start`）**不能超过 90 天**，超宽窗口参数层被拒。

## 6. 宏观、美债与收益率曲线

| 能力 | 路由 |
| --- | --- |
| 财经日历 | `economy.calendar --provider convexvalue`（可选 `country`/`impact`/`limit`） |
| 财报日历 | `equity.calendar.earnings --provider convexvalue`（可选 `symbol`/`limit`；`futunn` 亦可，见 news-calendars.md） |
| 风险溢价 | `economy.risk_premium --provider convexvalue`（仅 CV；可选 `country`/`limit`） |
| 宏观指标 | `economy.indicators --provider convexvalue`（`symbol` 必填；中国宏观用 `akshare`，见下） |
| 美债利率 / 收益率曲线 | `fixedincome.government.treasury_rates`、`fixedincome.government.yield_curve`（均仅 `convexvalue`，无额外参数） |

中国宏观对照（`akshare`，免密钥）：`economy.available_indicators`（指标目录）、`economy.cpi --country china --transform yoy`、`economy.gdp.nominal --country china`、`economy.indicators --symbol CN_LPR_1Y` 等。SDK：`obb.economy.cpi(country="china", transform="yoy", provider="akshare")`、`obb.economy.indicators(symbol="CN_LPR_1Y", provider="akshare")`、`obb.economy.calendar(country="US", provider="futunn")`、`obb.index.snapshots(region="cn", provider="tickflow")`。

## 7. ETF（`etf.*`，`convexvalue|hithink|tdx`）

| 能力 | 路由 |
| --- | --- |
| ETF 档案 / 持仓 / 行业与国家暴露 | `etf.info`、`etf.holdings`（CV 可加 `limit`）、`etf.sectors`、`etf.countries`、`etf.equity_exposure` |
| ETF 搜索 | `etf.search --provider convexvalue --query <关键词>`（`limit` 可选） |
| NPORT 披露 | `etf.nport_disclosure`（CV 支持 `quarter`/`limit`） |
| ETF 历史 K 线 | `etf.historical --provider convexvalue --symbol SPY --interval 1d`（同 equity 的 `interval`/`adjustment` 契约） |

## 8. 指数（`index.*`，`convexvalue|hithink|tdx|tickflow`）

| 能力 | CLI 示例 |
| --- | --- |
| 成分与历史调仓 | `openbb index.constituents --provider convexvalue --symbol sp500`<br>`openbb index.constituents --provider convexvalue --symbol sp500 --historical true` |
| 可用指数目录 | `openbb index.available --provider convexvalue`（`limit` 可选；hithink 用 `--tag cn_concept`） |
| 指数快照 | `openbb index.snapshots --provider convexvalue --symbol ^GSPC,^NDX`（CV 支持逗号多标的与 `region`） |
| 指数检索 | `openbb index.search --provider convexvalue --query dow` |
| 指数历史 K 线 | `openbb index.price.historical --provider convexvalue --symbol ^GSPC --interval 1d` |

## 9. 交易所交易时段与假日（`convexvalue.market.*`，无 `--provider`）

```bash
openbb convexvalue.market.hours --exchange NASDAQ      # 省略 --exchange 查全部交易所
openbb convexvalue.market.holidays --exchange NASDAQ --start_date 2026-01-01 --end_date 2026-12-31  # --exchange 必填
```

## 10. SDK 示例（共享路由始终显式 `provider="convexvalue"`）

```python
from openbb import obb

inc_us = obb.equity.fundamental.income(symbol="AAPL", period="annual", limit=4, provider="convexvalue")
est_us = obb.equity.estimates.historical(symbol="AAPL", provider="convexvalue")
fwd_eps = obb.equity.estimates.forward_eps(symbol="AAPL", provider="convexvalue")
disc = obb.equity.discovery.filings(start_date="2026-11-20", end_date="2026-12-15", form_type="8-K", provider="convexvalue")
inst_us = obb.equity.ownership.institutional(symbol="AAPL", provider="convexvalue")
holders = obb.equity.ownership.major_holders(symbol="AAPL", limit=20, provider="convexvalue")
insider = obb.equity.ownership.insider_trading(symbol="AAPL", statistics=True, limit=50, provider="convexvalue")
yc_us = obb.fixedincome.government.yield_curve(provider="convexvalue")
etf_us = obb.etf.holdings(symbol="SPY", provider="convexvalue")
idx_snap_cv = obb.index.snapshots(symbol=["^GSPC", "^NDX"], provider="convexvalue")

# CV 专属路由（无需 provider）
cik_hit = obb.convexvalue.equity.lookup(cik="0000320193")
filings_latest = obb.convexvalue.ownership.filings(limit=10)
bo = obb.convexvalue.ownership.beneficial_ownership(symbol="AAPL", limit=20)
perf = obb.convexvalue.ownership.holder_performance(cik="0001067983", page=0, limit=10)
ind = obb.convexvalue.ownership.holder_industry_breakdown(cik="0001067983", year=2025, quarter=4)
summary = obb.convexvalue.ownership.industry_summary(year=2025, quarter=4, limit=20)
fh = obb.convexvalue.ownership.fund_holders(symbol="VFIAX", limit=20)
fh_search = obb.convexvalue.ownership.fund_holders_search(name="Vanguard 500", limit=10)
mh = obb.convexvalue.market.hours(exchange="NASDAQ")   # 省略 exchange 查全部交易所
hol = obb.convexvalue.market.holidays(exchange="NASDAQ", start_date="2026-01-01", end_date="2026-12-31")

# 估值与财务评分
dcf_row = obb.convexvalue.fundamental.dcf(symbol="AAPL")
dcf_lev = obb.convexvalue.fundamental.dcf(symbol="AAPL", levered=True)
proj = obb.convexvalue.fundamental.custom_dcf(symbol="AAPL", revenue_growth_pct=8.5, ebitda_pct=32, limit=5)
owe = obb.convexvalue.fundamental.owner_earnings(symbol="AAPL", limit=5)
ev = obb.convexvalue.fundamental.enterprise_values(symbol="AAPL", period="quarter", limit=8)
scores = obb.convexvalue.fundamental.financial_scores(symbol="AAPL")

# 美股筛选（FMP company-screener）
screen = obb.equity.screener(sector="Technology", mktcap_min=100_000_000_000, provider="convexvalue")
```
