---
name: market-sources
description: 用 OpenBB CLI（openbb 命令）或 Python 库（from openbb import obb）查沪深/香港/美国证券的报价与历史 K 线（含分钟线、周/月线、盘前盘后与复权），查 A股基本面/特色盘面/指数板块/公募基金与 ETF/国内期货期权/全市场 Parquet 导出（同花顺 hithink），查美股基本面/财务报表/分析师一致预期与前瞻预测/DCF 估值与财务评分/13F 与受益所有权/内部人与政客交易/SEC 披露/宏观与美债收益率/ETF 与指数成分-快照-检索/全球交易所交易时段与假日（convexvalue 付费 FMP），查美股期权链/期权异常大单（optionsflow）/合约行情/筛选/SQL、多源新闻，以及查 A股/港股/美股相关任务时的选源与回退。适用于指定数据源的查询、脚本集成，以及按来源分别呈现的多源对照。
---

# 用 OpenBB 查行情、基本面、期权和新闻

9 家自建单源 provider：OpenBB V5 共享路由 + `convexvalue.*`/`tdx.*`/`hithink.*` 专属路由（签名无 `provider`）。CLI 与 SDK 1:1 同构：`openbb <路由> --provider <来源> --k v` ↔ `obb.<路由>(k=v, provider="<来源>")`（`from openbb import obb`）。`--batch`：NDJSON `{"id":"x","command":"<路由>","params":{}}` 管道给 `openbb --batch`。读结果：CLI JSON 看 `ok`（true 取 `result.results`/`result.provider`，元信息在 `result.extra.results_metadata`）；SDK 读 `OBBject` 的 `.results`/`.provider`/`.extra`/`.warnings` 或 `.to_df()`。失败抛 `OpenBBError`（CLI `ok=false`）。

## 选源优先级与回退总表

点名时严格传 `--provider`/`provider=`，不静默切换；多源对照/新闻同一命令逐家换源并标注来源。未点名按顺位选**已安装、已配置且满足需求**者；高优先级不可用回退下一家，标注实际来源与原因。

| 场景 | 默认优先级 | 选源与回退说明 |
| --- | --- | --- |
| **A股 / 港股（报价与 K 线）** | `tdx` > `tickflow` > `akshare`（A股另选 `hithink`） | `tickflow` 仅 `1d`；`hithink` 仅 A股，`1d`/`1w`/`1M`（免分钟线直选 `hithink`） |
| **A股基本面 / 特色盘面 / 指数板块 / 公募基金 / 期货期权 / 全市场导出** | `hithink` | 26 官方共享 + 89 `hithink.*` 专属路由，见 [references/cn-hithink.md](references/cn-hithink.md) |
| **美股（报价与 K 线）** | `schwab` > `convexvalue`/`tdx` > `tickflow` | 快照/盘口优先 `schwab`（独有 `bid`/`ask`、52 周高低点与分时段字段 `close`、`market_status`、`regular_change*`、`extended_change*`；`convexvalue` 无 quote）；盘前盘后（`extended=True`）、`10m`、周/月线选 `schwab`（`tdx` 亦支持）；`convexvalue` 覆盖美股/ETF/指数日线（3 复权）+ 6 档分钟线（`4h`、多标的）；`tickflow` 仅日线 |
| **境外股指期货（ES/NQ/YM/RTY 报价与 K 线）** | `schwab` > `yfinance` | 唯一路径 `equity.price.quote` / `equity.price.historical --provider schwab` + 带前导斜杠的根代码（`/ES`、`/NQ`）：根自动解析为当月主力合约，`symbol` 保持根代码、`contract_symbol` 返回解析后合约（如 `/ESH27`）；期货上游 `netPercentChange` 为 null，`change_percent` 由 `change / prev_close` 推导；根 K 线是未复权主力拼接序列（换月处可能有跳空），要单一交割月请传具体合约 `/ESH27`；interval 与默认回看窗口同美股。备用 `yfinance`：quote `ES=F` 缺 `last_price`/`change`/`change_percent`，`futures.historical` 默认回看 1 年须显式传 `start_date`；`tdx` 仅 `YM.CBOT`，`hithink`/`akshare`/`convexvalue` 均不覆盖，详见 [references/quotes-bars.md](references/quotes-bars.md#4-期货报价与-k-线) |
| **美股期权链（`derivatives.options.chains`）** | `convexvalue` > `schwab` | 合约 K 线/单日行情/筛选/SQL 仅 `convexvalue` 有；合约行情先取活跃 `contract_symbol`，见 [references/us-options.md](references/us-options.md) |
| **美股期权异常大单（`derivatives.options.unusual`）** | `optionsflow` | 直连 `options_flow` 库表查大单异动（`alert_kind` 选 `interval`（默认，默认排除 Hot 孪生告警）或 `hot`（Hot Contract，行内无 `interval_type`），支持 `interval_type` 分钟窗口粒度、`sentiment`、`min_premium`、`min_vol_oi`、`dte`、`max_multileg_percent` 等），`contract_symbol` 可直接喂给 `convexvalue.options.{historical,open_close}`，见 [references/us-options.md](references/us-options.md) |
| **美股基本面 / 一致预期 / 公司档案 / 电话会纪要 / 估值与财务评分** | `convexvalue`（付费 FMP）> `yfinance`/`sec` | 报表（TTM/增速）/比率指标/分部收入/历史 EPS/纪要/一致预期/前瞻/公司档案/估值/财务评分/标识查询，见 [references/us-fundamentals-macro.md](references/us-fundamentals-macro.md) |
| **美股持股 / 13F / 内部人 / 政客 / SEC 披露 / 日历 / 美债 / ETF / 筛选 / 时段假日** | `convexvalue` > `sec`/`yfinance`/`nasdaq`/`fred` | `equity.ownership.*`、`convexvalue.ownership.*` 深持股、SEC 披露、日历、宏观/美债、`etf.*`、`index.*`、`search`/`screener`、`market.{hours,holidays}`，见 [references/us-fundamentals-macro.md](references/us-fundamentals-macro.md) |
| **新闻（公司 / 综合 / 专题）** | **所有覆盖该市场的源都可查** | 美股 `convexvalue` + `finnhub`；A股 `hithink` + `futunn`；港股 `futunn`；快讯多家同查，见 [references/news-calendars.md](references/news-calendars.md) |

**允许的 `provider`**（越界参数层报错）：`quote`：`akshare|hithink|schwab|tdx|tickflow`（5 家，`convexvalue` 不提供 quote）；`historical` 另加 `convexvalue`（6 家）；`equity.search`：`akshare|convexvalue|hithink|tdx|tickflow`；`equity.screener`：仅 `convexvalue`；`equity.fundamental.*` / `equity.estimates.{historical,forward_eps,forward_ebitda,forward_sales}` / `equity.ownership.*` / `equity.discovery.filings`：`convexvalue`（美股 FMP）+ `hithink`（A股），`consensus`/`price_target` 走 `nasdaq|yfinance`；`equity.calendar.earnings`：`convexvalue|futunn`；`derivatives.options.chains`：`schwab|convexvalue`；`derivatives.options.unusual`：仅 `optionsflow`；`derivatives.futures.historical`：`akshare|hithink|tdx`；`economy.*`：`akshare|convexvalue|futunn`；`fixedincome.government.*`：仅 `convexvalue`；`etf.*`：`convexvalue|hithink|schwab|tdx`；`index.*`：`convexvalue|hithink|schwab|tdx|tickflow`；`news.company`/`news.world`：`convexvalue|finnhub|futunn|hithink`（根项目装齐亦含官方免费 `yfinance`/`sec`/`oecd`/`fred`/`federal_reserve`/`imf`/`nasdaq`/`cboe`）。

## 按需读取参考目录

只 `read` 与任务匹配的 1–2 个文件，**不要读完全部**；互不重叠。

| 参考文件 | 覆盖范围 |
| --- | --- |
| [references/quotes-bars.md](references/quotes-bars.md) | 6 家 K 线 / 5 家报价源对照、Schwab 盘外分时段报价、回看窗口、盘中告警、期货 |
| [references/us-fundamentals-macro.md](references/us-fundamentals-macro.md) | `convexvalue`（FMP）非期权/新闻能力：报表/预期/估值/持股/SEC/宏观/ETF/指数/日历 |
| [references/us-options.md](references/us-options.md) | 期权链两家对照、期权异常大单 `optionsflow`、`convexvalue.options.{historical,open_close,screen,query}`、空链/单行护栏 |
| [references/cn-hithink.md](references/cn-hithink.md) | 同花顺 `hithink` 全量路由（26 共享 + 89 专属）：A股基本面/盘面/基金/期货期权/Parquet |
| [references/news-calendars.md](references/news-calendars.md) | 4 家新闻源与翻页、财报/财经日历、新闻引用 |
| [references/install-and-auth.md](references/install-and-auth.md) | 安装方式、9 家凭据与优先级、回退模板 |

## 通用骨架与核心避坑

- **`symbol` 必须为 `str`**：数字代码带市场后缀（`"600519.SH"`、`"00700.HK"`；沪深亦支持 `.XSHG`/`.XSHE`），整数参数层被拒，后缀保留前导零；CIK/CUSIP 同样保留前导零（`--cik 0000320193`）。`BRK.B` 在 `schwab`/`convexvalue` 自动转换，`tdx` 拒绝。
- **CLI 裸数字经 `ast.literal_eval` 变整数**：`--query 600519` 传入 int 被参数层拒绝，带前导零（`000001`）解析失败反而保留 str；shell 引号会被剥掉（`--query="600519"` 依旧剥），保 str 需嵌套引号（`--query '"600519"'`、`--seq '"0"'`、`--cik '"1067983"'`）或用 `--batch` JSON / SDK 直传字符串（search 类 `query` 均有此严格校验）。
- **CLI 日期一律 `YYYY-MM-DD`**；8 位纯数字被解析为整数而报错。`1m` 一分钟、`1M` 一个月，大小写敏感。
- **空值语义**：`results=[]`（期权链 `contract_count=0`）= 合法空；`null`/`None` = 缺值；`0`/`0.0` = 真实零；失败抛 `OpenBBError`（CLI `ok=false`）。
- **涨跌幅口径**：共享路由 `change_percent`（`equity.price.quote` 5 家、`index.snapshots`、期权链，及 Schwab `regular_change_percent`/`extended_change_percent`、`tdx.futures.quote`）均为 OpenBB 归一化小数（`0.0437` = `4.37%`），仅 `hithink.*` 专属路由的透传 `*_pct` 列（如 `price_change_ratio_pct`）保留百分点（`9.98` = `9.98%`）；Schwab 约 03:30 ET 才滚动 `prev_close`（除息日亦调整），盘外单时段涨跌读 `extended_change_percent`（基线不一致时发 `warnings`）。
- **`obb.derivatives.futures.info` 须关键字传参**：写 `symbol="IC2612.CFE", provider="hithink"`；位置传参撞 `(provider, **kwargs)` 签名。
- **`convexvalue.options.screen`/`query` 为 POST 路由**，签名无 `provider`（均不传）；`query` 不受 GET 逗号/分号拦截限制，可写完整 DuckDB 只读 SQL。护栏见 [references/us-options.md](references/us-options.md)。
- **凭据优先级**：`~/.openbb_platform/user_settings.json` > 进程环境变量 > `~/.openbb_platform/.env`（**不读** `./.env`）；见 [references/install-and-auth.md](references/install-and-auth.md)。

## 境外股指期货（ES/NQ/YM/RTY）速查

报价与 K 线都走 `equity.price.quote` / `equity.price.historical`，`--provider schwab`，symbol 用带前导斜杠的 Schwab 根代码（`/ES`、`/NQ`）；根自动解析为当月主力合约，返回行 `symbol` 保持根代码，`contract_symbol` 携带解析后合约（如 `/ESH27`），`asset_type` 为 `FUTURE`。期货上游 `netPercentChange` 为 null，`change_percent` 由 `change / prev_close` 推导（归一化小数）。根 K 线是**未复权主力拼接序列**，换月处可能有跳空，要单一交割月传具体合约 `/ESH27`；interval 与默认回看窗口同美股。

```bash
openbb equity.price.quote --provider schwab --symbol /ES
openbb equity.price.historical --provider schwab --symbol /NQ --interval 1d
```

```python
row = obb.equity.price.quote(symbol="/ES", provider="schwab").results[0]
# row.symbol == "/ES", row.contract_symbol == "/ESH27", row.change_percent 为推导小数
bars = obb.equity.price.historical(symbol="/ES", interval="1d", provider="schwab")
```

不可用：`tdx.futures.search` 无 ES/NQ（仅 `YM.CBOT`）；`yfinance` quote `ES=F` 缺 `last_price`/`change`/`change_percent`，且 `derivatives.futures.historical` 默认回看 1 年须显式传 `start_date`（支持 `ES`/`ES=F` + 可选 `expiration YYYY-MM`）；`hithink`、`akshare`、`convexvalue` 均不覆盖境外股指期货。quote 路由一次只收一个 symbol（OpenBB core 自动拆逗号列表）。
