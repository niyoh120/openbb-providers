---
name: market-sources
description: 用 OpenBB CLI（openbb 命令）或 Python 库（from openbb import obb）查沪深/香港/美国证券的报价与历史 K 线（含分钟线、周/月线、盘前盘后与复权），查 A 股基本面/特色盘面/指数板块/公募基金与 ETF/国内期货期权/全市场 Parquet 导出（同花顺 hithink），查美股基本面/财务报表/分析师一致预期与前瞻预测/DCF 估值与财务评分/13F 与受益所有权/内部人与政客交易/SEC 披露/宏观与美债收益率/ETF 与指数成分-快照-检索/全球交易所交易时段与假日（convexvalue 付费 FMP），查美股期权链/合约行情/筛选/SQL、多源新闻，以及查 A 股/港股/美股相关任务时的选源与回退。适用于指定数据源的查询、脚本集成，以及按来源分别呈现的多源对照。
---

# 用 OpenBB 查行情、基本面、期权和新闻

本项目包含 **8 家自建单源 provider**，对接 OpenBB 官方 V5 共享路由（`equity.*`、`economy.*`、`fixedincome.*`、`index.*`、`etf.*`、`derivatives.*`、`news.*`）及专属命名空间（`convexvalue.*`、`tdx.*`、`hithink.*`），同时支持两种调用方式：

- **命令行（CLI）**：`openbb <命令> --provider <来源> ...`（单次或 `--batch` NDJSON 批量）
- **Python 库（SDK）**：`from openbb import obb` 后调用 `obb.<路由>(..., provider="<来源>")`

用户点名来源时，直接按点名来源把小写来源名传给 `--provider` / `provider=`。用户只指定市场或
数据类型而未点名来源时，按下方 [数据源优先级与差异对照](#数据源优先级与差异对照) 选源与回退。
做多源对照或查新闻时，同一命令/方法换来源逐家查询，分别标明来源、时间和结果。

## 首次安装与配置

准备 `uv` 和 Python 3.11.5 或更高版本。

**方式 A：全局 CLI 工具（命令行调用）**

直接从 GitHub 安装，或在仓库根目录执行 `mise run tool-install` / `uv tool install .`（均暴露 `openbb` 与 `openbb-build`）：

```bash
# 从 GitHub 直接全局安装（推荐）：
uv tool install git+https://github.com/niyoh120/openbb-providers
openbb-build

# 或在本地仓库根目录安装：
uv tool install --reinstall . --constraints constraints.txt
openbb-build
```

> `uv tool` 使用独立的工具虚拟环境，仅用于终端执行 `openbb` 命令；在其它 Python 项目中
> `from openbb import obb` 时，需把包安装到目标项目的虚拟环境里（见方式 B / C）。

**方式 B：仓库内 workspace 环境（CLI + Python 库）**

```bash
uv sync --all-packages
uv run openbb-build
```

**方式 C：仓库外项目安装（GitHub 子目录或本地 wheel，CLI + Python 库）**

从 GitHub 按需安装单个或多个数据源（自动解析对应官方 V5 路由包，`uv` 与 `pip` 均支持）：

```bash
uv pip install openbb-cli==2.0.1 \
  "git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-tdx"
# 或在 uv 工程中：uv add "git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-tdx"
openbb-build
```

或在包含本地 `dist/`（八只 provider wheel）和 `constraints.txt` 的目录里：

```bash
uv venv .venv
source .venv/bin/activate
uv pip install --constraint constraints.txt openbb-cli==2.0.1 dist/openbb_*.whl
openbb-build
```

若外部项目只需要 Python 库而不需要 `openbb` 命令行，可只安装 `openbb-core==2.0.1`
及所需数据源 wheel（依赖会自动拉入对应的官方 V5 路由包），但**同样必须在该虚拟环境执行一次
`openbb-build`** 以生成静态 `openbb.package` 模块（增删数据源包后需重新执行）。

### 凭据配置与优先级

只需配置要用的数据源。凭据加载对齐 OpenBB 官方机制（`openbb-core 2.0.1`），优先级从高到低：

1. `~/.openbb_platform/user_settings.json` 中 `"credentials"` 的非空字段（键名小写，如
   `convexvalue_api_key`、`tdx_api_base_url`）
2. 进程环境变量（键名大写，如 `CONVEXVALUE_API_KEY`、`TDX_API_BASE_URL`）
3. `~/.openbb_platform/.env`（注意：**不会**读取当前工作目录的 `./.env`）

作为 Python 库调用时，还可以在进程内通过 `obb.user.credentials.<小写键名>` 运行时设置
（见下方 [Python 库方式调用](#python-库方式调用from-openbb-import-obb)）。

| 来源（`provider` 值） | 可查内容 | 共享路由 | 配置 |
| --- | --- | --- | --- |
| `akshare` | A 股、港股报价和 K 线、标的检索、国内期货日线、中国宏观指标（GDP/CPI/PPI/PMI/M0–M2/LPR/SHIBOR） | `equity.price.{quote,historical}`、`equity.search`、`derivatives.futures.historical`、`economy.{available_indicators,indicators,cpi,gdp.nominal}` | 默认启用，免密钥。`AKSHARE_ENABLED=0` 可关闭 |
| `tickflow` | 沪深、香港、美国证券报价、日线、标的检索、可用指数目录与指数快照 | `equity.price.{quote,historical}`、`equity.search`、`index.{available,snapshots}` | 必填 `TICKFLOW_API_KEY`，可选 `TICKFLOW_BASE_URL` |
| `tdx` | A 股、港股、美股、ETF、指数与国内/国际期货报价/K 线/检索 | `equity.price.{quote,historical}`、`equity.search`、`etf.historical`、`index.price.historical`、`derivatives.futures.historical` + 专属 `tdx.futures.{quote,search}` | `TDX_API_BASE_URL` 指向运行中的 tdx-api 服务，可选 `TDX_API_KEY` |
| `schwab` | 美股及常见美股指数行情、美股期权链 | `equity.price.quote`、`equity.price.historical`、`derivatives.options.chains` | `SCHWAB_API_BASE_URL` 指向已授权的 schwab-api 服务，可选 `SCHWAB_API_KEY` |
| `convexvalue` | 美股期权链/合约行情/筛选/SQL、美股/ETF/指数历史 K 线、美股基本面/财务报表/比率指标/电话会纪要/一致预期与前瞻预测/估值（DCF/自有现金流/EV）/财务评分/公司档案/持股 13F/内部人/政客/SEC 披露/受益所有权/机构绩效/行业配置/基金披露/交易所交易时段与假日、财报与财经日历、宏观/美债/收益率曲线、美股 ETF 全套、指数成分（含历史调仓）/快照/检索、股票搜索与 FMP 筛选，以及全通道 FMP 新闻 | 官方共享路由（`derivatives.options.chains`、`news.*`、`equity.*`、`economy.*`、`fixedincome.government.*`、`etf.*`、`index.*`）+ CV 专属路由（`convexvalue.{options,equity,ownership,market,fundamental}.*`） | 必填 `CONVEXVALUE_API_KEY`，可选 `CONVEXVALUE_API_BASE_URL` |
| `finnhub` | 美股公司新闻、综合新闻 | `news.company`、`news.world` | 必填 `FINNHUB_API_KEY`，可选 `FINNHUB_API_BASE_URL` |
| `futunn` | 港股、A 股公司新闻、中文快讯、美/港/A 股财报日历与全球财经日历 | `news.company`、`news.world`、`equity.calendar.earnings`、`economy.calendar` | 公开接口，免密钥 |
| `hithink` | 同花顺官方 A 股行情/财报/指标/估值/除权/公告/新股、指数板块、公募基金与 ETF、国内期货期权、港股新股、A 股特色盘面与 Parquet 导出 | 26 条官方共享路由（`equity.*`、`index.*`、`etf.*`、`derivatives.futures.*`、`news.*`）+ 89 条 `hithink.*` 专属路由 | 必填 `HITHINK_API_KEY`（兼容 `HITHINK_FINANCE_API_KEY`），可选 `HITHINK_BASE_URL` |

允许的 `provider` 值受已安装包约束：自建 8 家全装时，`equity.price.quote` 接受
`akshare|hithink|schwab|tdx|tickflow`（5 家，`convexvalue` 不提供 `quote`）；`equity.price.historical` 接受
`akshare|convexvalue|hithink|schwab|tdx|tickflow`（6 家）；`equity.search` 接受 `akshare|convexvalue|hithink|tdx|tickflow`；
`equity.screener` 接受 `convexvalue`；`equity.fundamental.*` / `equity.estimates.{historical,forward_eps,forward_ebitda,forward_sales}`（`consensus`/`price_target` 为 `nasdaq|yfinance`） / `equity.ownership.*` / `equity.discovery.filings` 由 `convexvalue`（美股 FMP）与 `hithink`（A 股）覆盖；`equity.calendar.earnings` 接受 `convexvalue|futunn`；
`derivatives.options.chains` 接受 `schwab|convexvalue`；`derivatives.futures.historical` 接受 `akshare|hithink|tdx`；
`economy.*` 接受 `akshare|convexvalue|futunn`；`fixedincome.government.*` 接受 `convexvalue`；
`etf.*` 接受 `convexvalue|hithink|tdx`；`index.*` 接受 `convexvalue|hithink|tdx|tickflow`；
`news.company` / `news.world` 接受 `convexvalue|finnhub|futunn|hithink`（安装根项目时亦包含官方免费 provider 如 `yfinance`/`sec`/`oecd`/`fred`/`federal_reserve`/`imf`/`nasdaq`/`cboe` 等）。传入未安装或不在允许列表内的来源会在参数层直接报错。

---

## 数据源优先级与差异对照

### 默认优先级与回退规则

用户未指定来源时，按下列顺序选取**已安装、已配置，且满足所求市场/时间粒度/字段需求**的来源：

| 场景 | 默认优先级 | 选源与回退说明 |
| --- | --- | --- |
| **A 股 / 港股（报价与 K 线）** | `tdx` > `tickflow` > `akshare`（A 股另可选 `hithink`） | `tickflow` 仅支持 `1d` 日线；`hithink` 仅覆盖 A 股且支持 `1d`/`1w`/`1M`（`1w`/`1M` 走原生批量端点），免分钟线时可直接选 `hithink` |
| **A 股基本面 / 特色盘面 / 指数板块 / 公募基金 / 国内期货期权 / 全市场导出** | `hithink` | 26 条官方共享路由 + 89 条 `hithink.*` 专属路由一站覆盖；需配置 `HITHINK_API_KEY`（兼容 `HITHINK_FINANCE_API_KEY`） |
| **美股（报价与 K 线）** | `schwab` > `convexvalue` / `tdx` > `tickflow` | `equity.price.quote` 实时快照/买卖盘口优先 `schwab`（独有 `bid`/`ask` 与 52 周高低点），备选 `tdx`/`tickflow`（`convexvalue` 不提供 `quote`）；历史 K 线中，盘前盘后（`extended=True`）、`10m` 或周/月线选 `schwab`（`tdx` 亦支持美股分钟线与周/月线），`convexvalue`（付费 FMP）覆盖美股/ETF/指数日线（3 种复权）与 6 档分钟线（含 `4h`，支持逗号多标的与长窗口自动分段），`tickflow` 仅覆盖日线与基础报价 |
| **美股期权链（`derivatives.options.chains`）** | `convexvalue` > `schwab` | 查单合约 K 线、单日行情、条件筛选或 SQL 均只有 `convexvalue` 专属路由 |
| **美股基本面 / 一致预期 / 公司档案 / 电话会纪要 / 估值与财务评分** | `convexvalue`（付费 FMP）> `yfinance` / `sec` | `convexvalue` 覆盖三大报表（含 TTM 与增速）、比率/指标（含 TTM）、原始申报财报、分部/地区收入、历史 EPS、电话会纪要、一致预期与前瞻预测、公司档案/同行/高管/薪酬/员工/历史市值/股本统计、估值与财务评分（`convexvalue.fundamental.{dcf,custom_dcf,owner_earnings,enterprise_values,financial_scores}`），以及精确标识查询 `convexvalue.equity.lookup`；可与官方免费 `yfinance`/`sec` 交叉对照 |
| **美股持股 / 13F / 内部人 / 政客 / SEC 披露 / 日历 / 美债 / ETF / 美股筛选 / 交易时段与假日** | `convexvalue`（付费 FMP）> `sec` / `yfinance` / `nasdaq` / `fred` | `convexvalue` 完整覆盖 `equity.ownership.{major_holders,institutional,form_13f,insider_trading,government_trades}`（`insider_trading` 含 `statistics=True`）、`convexvalue.ownership.{filings,beneficial_ownership,holder_performance,holder_industry_breakdown,industry_summary,fund_holders,fund_holders_search}`、`convexvalue.market.{hours,holidays}`、`equity.fundamental.filings`（含 `cik`）、`equity.discovery.filings`、`equity.calendar.earnings`、`economy.{calendar,risk_premium,indicators}`、`fixedincome.government.{treasury_rates,yield_curve}`、`etf.*` 全套、`index.{constituents,available,snapshots,search}`（`constituents` 含 `historical=True`）、`equity.estimates.{historical,forward_eps,forward_ebitda,forward_sales}`、`equity.search`（含 `mode=directory`）与 `equity.screener`（FMP `company-screener`） |
| **新闻（公司 / 综合 / 专题通道）** | **所有覆盖该市场的源都可查** | 美股可查 `convexvalue`（`news.company` 含 `press_release=True`、`news.world` 含 `topic` 与交易对 `symbol`）+ `finnhub`；A 股可查 `hithink`（个股分时新闻/6 栏目快讯/公告解读）+ `futunn`；港股查 `futunn`；全市场综合/快讯可同时查多家，按来源分别呈现 |

- **回退原则**：高优先级来源未配置、能力不满足（如粒度不支持）或请求失败时，自动按顺位回退下一家，并在结果中明确标注实际使用来源及跳过/失败原因。
- **点名优先**：用户明确指定来源时，严格使用该来源，不擅自静默切换。

### 各数据源字段、时间粒度与能力差异

#### 1. 行情源（`equity.price.quote` / `equity.price.historical`）

| 来源 | 支持市场 | `interval` 时间粒度 | `adjustment` 复权支持 | 报价字段差异（`equity.price.quote`） | K 线字段差异（`equity.price.historical`） | 关键限制与特性 |
| --- | --- | --- | --- | --- | --- | --- |
| `tdx` | A 股、港股、美股、常见指数（`SPX/DJI/IXIC/NDX/HSI/HSCEI/HSTECH`） | `1m`、`5m`、`15m`、`30m`、`60m`、`1d`、`1w`、`1M` | `splits_and_dividends`（前复权，默认）、`unadjusted`（指数自动按原始点位 `none` 查询） | 基础字段：`symbol`、`name`、`last_price`、`open`、`high`、`low`、`prev_close`、`volume`、`change`、`change_percent`、`source`（**无盘口 `bid`/`ask`、无 52 周高低点**） | `date`、`open`、`high`、`low`、`close`、`volume`、**`amount`（成交额）**、`symbol`、`source` | 省略 `start_date` 按粒度回看（见下方默认回看表）；不支持 `BRK.B` 等带点美股代码 |
| `tickflow` | 沪深、港股、美股 | **仅 `1d` 日线**（不支持分钟/周/月线） | `splits_and_dividends`（比例前复权，默认）、`backward`（比例后复权）、`unadjusted` | 同 `tdx` 基础 11 字段（**无盘口、无 52 周高低点**） | 同 `tdx`，含 **`amount`（成交额）** | 传入非 `1d` 粒度会在参数层直接报错；比例复权保持涨跌幅不变（与东方财富差值前复权绝对价略有差异） |
| `akshare` | 仅 A 股、港股 | `1m`、`5m`、`15m`、`30m`、`60m`、`1d`、`1w`、`1M` | `splits_and_dividends`（前复权 `qfq`，默认）、`backward`（后复权 `hfq`）、`unadjusted` | 同 `tdx` 基础 11 字段（**无盘口、无 52 周高低点**） | 同 `tdx`，含 **`amount`（成交额）** | 免密钥；A 股代码前缀须与市场后缀匹配；受上游规则限制排除沪市 `5`/`9` 开头品种；`1m` 走近 5 日分时接口（不复权） |
| `schwab` | 美股、常见美股指数 | `1m`、`5m`、`10m`、`15m`、`30m`、`1d`、`1w`、`1M`（**有 `10m`，无 `60m`**） | 仅 `splits_only`（拆股复权，默认；传其它值在参数层报错） | 除基础字段外，**独有 `bid`、`bid_size`、`ask`、`ask_size`、`year_high`、`year_low`** | `date`、`open`、`high`、`low`、`close`、`volume`、`symbol`、`source`（**无 `amount` 成交额**） | 美股日期按纽约时间；分钟线支持 `--extended true` / `extended=True` 包含盘前盘后；单次最多 40,000 根 |
| `hithink` | 仅 A 股（`.SH`/`.SZ`/`.BJ`；别名 `.SS`/`.XSHG`/`.XSHE` 自动归一） | `1d`、`1w`、`1M`（无分钟线） | `splits_and_dividends`（前复权 `forward`，默认）、`backward`（后复权）、`unadjusted`（`none`） | 基础字段 + `amount`（成交额），**支持多股逗号批量查询**；快照本身无中文名 `name`（需配合 `equity.search`） | `date`、`open`、`high`、`low`、`close`、`volume`、`amount`、`symbol`、`source` | 历史窗口最长 10 年（省略起止默认近 365 天）；免费档高并发偶发瞬时 `code=5003`，已内置 `(1s, 3s, 8s)` 退避重试 |
| `convexvalue` | 美股、美股 ETF、常见美股指数（`^GSPC` 等） | `1m`、`5m`、`15m`、`30m`、`1h`、`4h`、`1d` | `splits_only`（默认，FMP `full` 日线）、`splits_and_dividends`（分红复权日线）、`unadjusted`（不复权；盘中对应 `nonadjusted=true`） | **不支持 `equity.price.quote`**（仅提供 `equity.price.historical` / `etf.historical` / `index.price.historical` 历史 K 线） | `date`、`open`、`high`、`low`、`close`、`volume`、`vwap`、`change`、`change_percent`（后三者仅日线 `full` 形态；复权日线与盘中为空）、`symbol`、`source`；指数额外支持 `vwap`/`change` 列 | 省略 `start_date` 按粒度回看（见下方默认回看表）；**分钟线时间戳为纽约本地 naive 时间**；上游单次调用有行数上限，窗口按预算自动分段去重合并；支持 `AAPL,SPY` 逗号多标的 |

#### 2. 美股期权源（`derivatives.options.chains` 及专属期权路由）

| 来源 | 必填参数与返回范围 | 期权链字段差异（`derivatives.options.chains`） | 专属扩展能力 |
| --- | --- | --- | --- |
| `convexvalue` | 仅需 `symbol`，返回**全链快照** | 公共列（`contract_symbol`、`expiration`、`strike`、`option_type`、Greeks `delta/gamma/theta/vega`、`implied_volatility` 小数、`bid/bid_size/ask/ask_size`、`mark`、`theoretical_price`、`break_even_price`、`open_interest`、`volume`、OHLC、`change`/`change_percent`、`exercise_style`、`contract_size`、`last_trade_price`、`dte`、`fetched_at`）之外，**多出 `prev_close`、`vwap`、`underlying_change_to_break_even`** | 独有 4 条路由：单合约 K 线（`historical`）、单合约单日行情（`open_close`）、服务端筛选（`screen`）、只读 SQL（`query`） |
| `schwab` | **`dte` 与 `strike_count` 两项必填**，按到期天数与执行价档数截断 | 对齐全部公共列（`implied_volatility` 已换算为小数、`exercise_style` 已归一化为 `american`/`european`），**不含 `prev_close`、`vwap`、`underlying_change_to_break_even`** | 仅提供期权链快照，无合约级历史/筛选/SQL 路由 |

#### 3. 新闻源（`news.company` / `news.world` 及专属通道）

| 来源 | 覆盖市场与通道 | 分页与日期语义 | 文本与媒体字段差异 |
| --- | --- | --- | --- |
| `convexvalue` | 美股 `news.company`（`--press_release true` 查新闻稿，省略 `symbol` 查市场最新页）、`news.world`（`--topic` 支持 `general`/`fmp_articles`/`press_releases`/`stocks`/`forex`/`crypto`，`forex`/`crypto`/`stocks`/`press_releases` 支持 `--symbol` 查带日期交易对/标的流） | 上游页码 `page`（`0–100`）+ `limit`（`1–250`，默认 `100`）；带 `symbol` 时透传 `start_date`/`end_date`；省略日期时保持 `None`（不自动填充近两周窗口），市场最新页与 `fmp_articles` 即不传日期也不告警，显式传日期时这两类无日期端点仍按官方 openbb_fmp 文案告警 | 常规通道返回 `excerpt`（`body` 为 `None`）+ `images`；`topic=fmp_articles` 返回完整正文 `body`（`excerpt` 为 `None`）+ 独立 `author` + `images` |
| `finnhub` | 仅美股 `news.company`（必填 `symbol`）、`news.world`（近约 100 条快照） | 偏移量 `offset`（`0–500`）+ `limit`（`1–500`，默认 `100`）；`news.company` 省略日期默认近 7 个 UTC 自然日；`news.world` 仅在快照内按日期筛选 | 返回 `excerpt` 摘要 + `images` 头图；`body` 恒为 `None`，`author` 复用 `publisher` |
| `futunn` | A 股 / 港股 `news.company`（必填 `symbol`，关键词检索）、`news.world`（中文快讯快照，最多 200 条） | 偏移量 `offset`（`0–500`）+ `limit`（`1–500`，默认 `100`）；快讯日期在快照内筛选；部分通道失败时在 `results_metadata.coverage` 标明缺口 | 返回中文 `excerpt` / `body` + 独立 `author`，**无 `images` 字段**；免密钥 |
| `hithink` | A 股个股分时新闻 `news.company`（必填单只 A 股 `symbol`）、6 栏目快讯 `news.world`（默认 `tag_id=21103` A 股，另含公告/期货/异动/港股/美股）及 `hithink.news.*` 公告解读/专题 | `news.company` 传字符串游标 `offset`（首屏 `"first"`，后续回传 `results_metadata.offset`）；`news.world` 传数字串 `seq`（首屏 `"0"`，后续回传 `results_metadata.next_seq`） | 返回中文 `excerpt`、`images`、`author`/`publisher`；`news.company` 传整数 `offset` 会在参数层拒绝 |

---

## 命令行方式调用（CLI）

### 报价和 K 线

5 家行情源（`akshare`/`tickflow`/`tdx`/`schwab`/`hithink`）用 `equity.price.quote` 查快照；6 家行情源（另加
`convexvalue`）都能用 `equity.price.historical` 查 K 线，只换 `--provider`（`convexvalue` 另以
`etf.historical`、`index.price.historical` 提供 ETF 与指数 K 线）。
`symbol` 必须是字符串：沪股 `600519.SH`、深股 `000001.SZ`、港股 `00700.HK`、美股 `AAPL`。
沪深也支持 `.XSHG`、`.XSHE`。数字代码带市场后缀能保留前导零，并避免 CLI 把纯数字解析成整数
（纯整数会在参数层被拒）。批量调用同样传 JSON 字符串，例如 `{"provider":"tdx","symbol":"00700.HK"}`。

```bash
openbb equity.price.quote --provider tdx --symbol 600519.SH
openbb equity.price.historical --provider tdx --symbol 00700.HK --interval 30m --start_date 2026-02-09 --end_date 2026-02-10
openbb equity.price.historical --provider akshare --symbol 600519.SH --interval 1d --adjustment backward
openbb equity.price.historical --provider tickflow --symbol AAPL --interval 1d --adjustment unadjusted
openbb equity.price.historical --provider schwab --symbol AAPL --interval 10m --extended true
openbb equity.price.historical --provider convexvalue --symbol AAPL --interval 5m --start_date 2026-02-09 --end_date 2026-02-10
```

`1m` 是一分钟，`1M` 是一个月（大小写敏感，不做别名扩展）。用 `--start_date` 和 `--end_date` 指定起止交易日；`--adjustment` 控制复权（`tdx`/`tickflow`/`akshare` 默认前复权 `splits_and_dividends`，`akshare`/`tickflow` 另支持后复权 `backward` 和不复权 `unadjusted`，`tdx` 另支持 `unadjusted`，`schwab` 仅支持拆股复权 `splits_only`，`convexvalue` 支持 `splits_only`（默认）/`splits_and_dividends`/`unadjusted`，分钟线不带复权概念、由 `nonadjusted` 开关映射）。各源支持的粒度、复权、字段与取数范围差异见上方 [行情源差异表](#1-行情源equitypricequote--equitypricehistorical)。

ConvexValue 的美股/ETF/指数 K 线（`equity.price.historical` / `etf.historical` / `index.price.historical --provider convexvalue`）有两点时间语义要注意：分钟线时间戳是**纽约本地 naive 时间**（`YYYY-MM-DD HH:MM:SS`，无时区后缀，按上游契约原样返回）；省略 `start_date` 时按上表默认回看（基准日为显式 `end_date` 或纽约今天）。

**省略 `--start_date` 时的默认回看窗口（`tdx`/`tickflow`/`akshare`/`schwab`/`convexvalue` 五家统一；`hithink` 固定默认近 365 天、最长 10 年）**：为避免一次拉取多年全量历史触发上游限流，省略 `start_date` 时这五家 Fetcher 会按 `interval` 从基准日（优先用显式 `end_date`，否则取交易所当地今天：A 股/港股上海时区、美股纽约时区）向前推算默认 `start_date`；显式传入 `start_date` 时完全按调用方指定区间查询，不做截断：

| `interval` | `1m` | `5m` | `10m` / `15m` | `30m` | `60m` / `1h` | `4h` | `1d` | `1w` | `1M` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 默认回看自然日 | 5 天 | 10 天 | 15 天 | 30 天 | 60 天 | 90 天 | **90 天** | 365 天 | 1095 天 |

> `convexvalue` 的分钟线档位是 `1h`/`4h`（无 `60m`），对应默认回看 60/90 天；其上游单次调用有行数上限，
> 历史窗口会按预算自动分段（最旧段优先、合并去重、按时间升序返回），无需调用方关心。

**盘中未收盘 K 线告警（官方 `OBBject.warnings`）**：当对应市场（A 股 09:30–11:30 / 13:00–15:00 北京时间、港股 09:30–12:00 / 13:00–16:00 北京时间、美股 09:30–16:00 美东时间，周一至周五）处于常规交易时段，且返回的最新一根 K 线日期等于交易所当地今天时，5 家自建历史 K 线源（`tdx`/`tickflow`/`akshare`/`schwab`/`convexvalue`；`hithink` 不产生该告警）会通过标准 `warnings.warn(..., OpenBBWarning)` 写入 `OBBject.warnings`（提示最后一根 K 线可能为盘中未收盘快照，OHLCV 尚未定稿）；盘外、周末、昨日 K 线及指数不会触发。

### 美股期权

| 任务 | CLI 命令示例 |
| --- | --- |
| 查 Schwab 期权链（`--dte` 和 `--strike_count` 两项必填） | `openbb derivatives.options.chains --provider schwab --symbol AAPL --dte 45 --strike_count 20` |
| 查 ConvexValue 期权链 | `openbb derivatives.options.chains --provider convexvalue --symbol SPY` |
| 查某份合约的历史 K 线 | `openbb convexvalue.options.historical --symbol O:SPY260918C00600000 --start_date 2026-06-15 --end_date 2026-07-02` |
| 查某份合约的单日行情 | `openbb convexvalue.options.open_close --symbol O:SPY260918C00600000 --date 2026-09-02` |
| 筛选 SPY 合约（POST 路由，无需 `--provider`） | `openbb convexvalue.options.screen --underlying_symbol SPY --min_open_interest 1000 --extra_filters '[{"field":"delta","op":"gte","value":0.3}]'` |
| 对期权快照做只读 SQL 查询（POST 路由，无需 `--provider`） | `openbb convexvalue.options.query --sql "SELECT underlying_ticker, SUM(open_interest) AS total_oi FROM options_snapshots GROUP BY 1 ORDER BY total_oi DESC LIMIT 5"` |

- 查链时传标的代码（如 `SPY`）；查合约行情时传具体期权代码（如 `O:SPY260918C00600000`）。
- 两家期权链的隐含波动率均用小数表示，`0.25` 表示 25%。做对照时注明各自的快照时间、到期日和执行价。
- `convexvalue.options.screen` 和 `convexvalue.options.query` 均为 POST 路由，签名不含 `provider` 参数：
  - `screen` 支持命令行直接传 `--extra_filters '[...]'`，传入 `columns` 等数组或复杂过滤条件时推荐 `--batch` 以避免 shell 转义；
  - `query` 通过 POST body 直传 `sql` / `max_rows`，不受 GET 参数逗号 `,` / 分号 `;` 拦截限制，可在 CLI、Python SDK 和 `--batch` 中直接书写完整多列 DuckDB 只读 SQL：

```bash
printf '%s\n' '{"id":"s","command":"convexvalue.options.screen","params":{"underlying_symbol":"SPY","min_open_interest":1000,"extra_filters":[{"field":"delta","op":"gte","value":0.3}]}}' | openbb --batch
printf '%s\n' '{"id":"q","command":"convexvalue.options.query","params":{"sql":"SELECT underlying_ticker, count(*) AS n FROM options_snapshots GROUP BY 1 LIMIT 5","max_rows":10}}' | openbb --batch
```

### 估值与财务评分（`convexvalue.fundamental.*`，无需 `--provider`）

| 任务 | CLI 命令示例 |
| --- | --- |
| 查 DCF 公允价值（默认无杠杆） | `openbb convexvalue.fundamental.dcf --symbol AAPL` |
| 查杠杆 DCF（含债务调整） | `openbb convexvalue.fundamental.dcf --symbol AAPL --levered true` |
| 自定义 DCF 预测（只传要覆盖的假设，按年倒序） | `openbb convexvalue.fundamental.custom_dcf --symbol AAPL --revenue_growth_pct 8.5 --ebitda_pct 32 --limit 5` |
| 杠杆自定义 DCF | `openbb convexvalue.fundamental.custom_dcf --symbol AAPL --levered true --tax_rate 21` |
| 查股东盈余（按报告期，日期倒序） | `openbb convexvalue.fundamental.owner_earnings --symbol AAPL --limit 5` |
| 查企业价值历史（`--period quarter` 查季度） | `openbb convexvalue.fundamental.enterprise_values --symbol AAPL --period quarter --limit 8` |
| 查财务评分（Altman Z / Piotroski F 及其输入项） | `openbb convexvalue.fundamental.financial_scores --symbol AAPL` |

- 五条命令共用 FMP `/stable` 端点经 CV 代理：空结果返回 `results=[]`；上游错误对象或非数组
  响应报错；有行但无一可用也是失败，不会伪装成空成功。缺值打印（`""` / `"NA"` / `"N/A"`）读作
  `null`，真实 `0` 保留。`dcf`/`custom_dcf` 的每行带 `levered` 标志，行级 `source` 为 `convexvalue`。
- `custom_dcf` 的 18 个假设参数（`--revenue_growth_pct`、`--ebitda_pct`、`--tax_rate`、`--beta`、
  `--risk_free_rate` 等）只传被设置的；`NaN`/`Inf` 或布尔值在参数层报错。上游 `costofDebt` 拼写
  错误已映射为 `cost_of_debt`。
- 代码支持库内写法：`BRK.B` 自动转为 FMP 线上形式 `BRK-B`；空白或非字符串 `--symbol` 在请求前报错。

### 深度持股、SEC/前瞻预测/指数共享路由与交易时段（CV 速查）

**Batch 2B CV 专属命令**（无官方共享路由，不传 `--provider`；另含此前的 `convexvalue.equity.lookup` 与 `convexvalue.ownership.filings`）：

| 任务 | CLI 命令示例 |
| --- | --- |
| 受益所有权申报（Forms 3/4/5，百分比已归一化为小数） | `openbb convexvalue.ownership.beneficial_ownership --symbol AAPL --limit 20` |
| 机构绩效摘要（按 CIK，翻页取数） | `openbb convexvalue.ownership.holder_performance --cik 0001067983 --page 0 --limit 10` |
| 机构行业配置（`year` + `quarter` 必须成对给） | `openbb convexvalue.ownership.holder_industry_breakdown --cik 0001067983 --year 2025 --quarter 4` |
| 全市场行业汇总（13F） | `openbb convexvalue.ownership.industry_summary --year 2025 --quarter 4 --limit 20` |
| 某基金的持有人 | `openbb convexvalue.ownership.fund_holders --symbol VFIAX --limit 20` |
| 基金公司检索 | `openbb convexvalue.ownership.fund_holders_search --name "Vanguard 500" --limit 10` |
| 交易所交易时段（省略 `--exchange` 查全部） | `openbb convexvalue.market.hours --exchange NASDAQ` |
| 交易所假日（`--exchange` 必填） | `openbb convexvalue.market.holidays --exchange NASDAQ --start_date 2026-01-01 --end_date 2026-12-31` |

**官方共享路由 + `--provider convexvalue`**（FMP 数据经共享模型输出，行为与自建命令一致）：

| 任务 | CLI 命令示例 |
| --- | --- |
| 股东结构汇总 | `openbb equity.ownership.major_holders --provider convexvalue --symbol AAPL --limit 20` |
| 内部人交易及季度统计 | `openbb equity.ownership.insider_trading --provider convexvalue --symbol AAPL --statistics true --limit 50` |
| 按 CIK 查 SEC 披露（保留前导零） | `openbb equity.fundamental.filings --provider convexvalue --cik 0000320193` |
| 全市场最新申报流（窗口 ≤ 90 天） | `openbb equity.discovery.filings --provider convexvalue --form_type 8-K --start_date 2026-11-20 --end_date 2026-12-15` |
| 历史 EPS/分析师一致预期 | `openbb equity.estimates.historical --provider convexvalue --symbol AAPL --limit 4` |
| 前瞻 EPS/EBITDA/营收预测 | `openbb equity.estimates.forward_eps --provider convexvalue --symbol AAPL`<br>`openbb equity.estimates.forward_ebitda --provider convexvalue --symbol AAPL`<br>`openbb equity.estimates.forward_sales --provider convexvalue --symbol AAPL` |
| 指数成分与历史调仓 | `openbb index.constituents --provider convexvalue --symbol sp500`<br>`openbb index.constituents --provider convexvalue --symbol sp500 --historical true` |
| 指数快照与检索 | `openbb index.snapshots --provider convexvalue --symbol ^GSPC,^NDX`<br>`openbb index.search --provider convexvalue --query dow` |
| ETF 与指数历史 K 线 | `openbb etf.historical --provider convexvalue --symbol SPY --interval 1d`<br>`openbb index.price.historical --provider convexvalue --symbol ^GSPC --interval 1d` |

- 深度持股各命令的百分比字段统一由上游百分点归一化为小数（`66.49` → `0.6649`），真实 `0` 保留为 `0.0`，缺值读作 `null`。
- `convexvalue.equity.lookup` 与 `equity.fundamental.filings --cik` 均保留 CIK/CUSIP 前导零；`holder_industry_breakdown` 与 `industry_summary` 的 `year`+`quarter` 必须成对给，都省略才读最近已结束季度。
- `equity.discovery.filings` 的受理日窗口（`end - start`）不能超过 90 天，超宽窗口会在参数层被拒。

### 新闻与翻页

| 命令 | 适用场景 |
| --- | --- |
| `news.company --provider finnhub` | 查 Finnhub 标记到指定美股的报道，必填 `--symbol`（仅美股） |
| `news.world --provider finnhub` | 查最近约 100 条综合新闻快照 |
| `news.company --provider futunn` | 按港股或 A 股代码做关键词搜索，必填 `--symbol`；关键词命中只说明文章出现在搜索结果里 |
| `news.world --provider futunn` | 查中文快讯快照，最多 200 条 |
| `news.company --provider convexvalue` | 查股票新闻；加 `--press_release true` 查新闻稿；省略 `--symbol` 时读市场最新页 |
| `news.world --provider convexvalue` | 查综合新闻（`--topic` 可选 `general`/`fmp_articles`/`press_releases`/`stocks`/`forex`/`crypto`；`forex`/`crypto`/`stocks`/`press_releases` 支持 `--symbol` 指定交易对/标的）。省略 `--start_date`/`--end_date` 时保持 `None`（官方 WorldNews 默认近两周窗口在此被覆盖，不会自动填充） |
| `news.company --provider hithink` | 查单只 A 股分时新闻，必填 `--symbol`（如 `300033.SZ`），游标 `--offset` 须为字符串 |
| `news.world --provider hithink` | 查同花顺快讯（`--tag_id`: `21103` A股 / `34843` 公告 / `33775` 期货 / `21111` 异动 / `21105` 港股 / `21107` 美股），游标 `--seq` |

### 同花顺（`hithink`）专项：A 股基本面、特色盘面、指数、基金、期货期权与全市场导出

`openbb-hithink` 将具有 OpenBB 标准模型的 26 项能力直接挂载到官方共享路由（用 `--provider hithink` 调用），其余 89 项同花顺独有能力按业务域挂在 `hithink.*` 下：

| 场景 | CLI 命令示例 |
| --- | --- |
| A 股三大报表 / 指标 / 估值快照 | `openbb equity.fundamental.income --provider hithink --symbol 600519.SH --period annual --limit 4`<br>`openbb equity.fundamental.ratios --provider hithink --symbol 300033.SZ --report 2025-3`<br>`openbb equity.fundamental.metrics --provider hithink --symbol 600519.SH,000001.SZ` |
| 除权分红 / 公告列表与解读 / 新股日历 | `openbb equity.fundamental.dividends --provider hithink --symbol 600519.SH`<br>`openbb equity.fundamental.filings --provider hithink --symbol 300033.SZ`<br>`openbb hithink.news.notice_detail --seq 60233885`<br>`openbb equity.calendar.ipo --provider hithink --market sh_sz --status upcoming` |
| 指数与概念板块（目录/成分股/行情/个股反查） | `openbb index.available --provider hithink --tag cn_concept`<br>`openbb index.constituents --provider hithink --symbol 000300.SH`<br>`openbb hithink.index.by_stock --thscode 600519.SH` |
| A 股短线特色（涨跌停池/连板天梯/龙虎榜/热榜/竞价） | `openbb hithink.a_share.limit_up_pool --date 2026-12-11`<br>`openbb hithink.a_share.dragon_tiger_list --board_type all`<br>`openbb hithink.a_share.hot_stock_list --period day --limit 30`<br>`openbb hithink.a_share.auction_snapshot --thscodes 600519.SH` |
| 公募基金与 ETF（资料/净值/持仓/行业配置/QDII） | `openbb etf.info --provider hithink --symbol 510300.SH`<br>`openbb etf.holdings --provider hithink --symbol 510300.SH`<br>`openbb hithink.fund.nav --thscode 510300.SH --range month`<br>`openbb hithink.fund.quota_summary` |
| 国内期货与期权（品种/合约/日线/持仓/基差/仓单） | `openbb derivatives.futures.instruments --provider hithink`<br>`openbb derivatives.futures.historical --provider hithink --symbol IC2612.CFE`<br>`openbb hithink.futures.positions_contract_daily --thscode IC2612.CFE --variety IC --date 2026-12-11`<br>`openbb hithink.futures.basis_latest`<br>`openbb hithink.options.varieties` |
| 全市场 Parquet 预签名下载链接（10 年/10 日/复权因子） | `openbb hithink.dumps.daily_k`<br>`openbb hithink.dumps.daily_k_10d`<br>`openbb hithink.dumps.adjustment_factors` |

- **日期参数格式**：CLI 传日期统一使用 `YYYY-MM-DD`（如 `--start_date 2026-12-01`），避免 8 位纯数字（如 `20261201`）被 OpenBB CLI 解析为整数触发校验错误。
- **预签名链接安全**：`hithink.dumps.*` 返回的 `presigned_url` 为短期授权凭据（约 5 分钟–1 小时有效），仅在进程内直接下载，不要打印到对话或持久化日志。
- **端内边界**：主力资金流向、高频动向、筹码形态等标注为「端内专用」的同花顺接口仅在同花顺 AI 客户端内可用，不在本扩展范围内。

**ConvexValue 按上游页码取数。** `page` 从 `0` 开始，最大 `100`；`limit` 是每页条数，范围
`1–250`，默认 `100`。每次读取指定的一页，结果按发布时间倒序。查看 EURUSD 的前两页时，
保持交易对和每页条数相同，只递增页码：

```bash
openbb news.world --provider convexvalue --topic forex --symbol EURUSD --page 0 --limit 20
openbb news.world --provider convexvalue --topic forex --symbol EURUSD --page 1 --limit 20
```

带标的的查询会把用户给出的日期原样传给上游。市场最新页和 `topic=fmp_articles` 按最新内容返回：
省略日期时不发送任何日期字段（保持 `None`，不会自动填近两周窗口，也不告警）；显式传入日期
时这两类无日期端点会按官方 openbb_fmp 文案告警并继续。`result.extra.results_metadata.returned`
是**本页**条数；报告时写明读了哪几页。交易对标签以每篇文章返回的 `symbols` 为准。

**Finnhub 和富途按结果偏移量取数。** `offset` 是跳过的条数（`0–500`，默认 `0`），`limit`
是本次条数（`1–500`，默认 `100`）。每页 20 条时，第二页使用 `--offset 20 --limit 20`。查看
`result.extra.results_metadata.page.has_more` 决定是否继续。`news.company` 省略日期时默认近
7 个 UTC 自然日；`news.world` 的日期条件只筛选当前快照内的文章。

```bash
openbb news.company --provider finnhub --symbol AAPL --limit 10
openbb news.company --provider futunn --symbol 00700.HK --limit 10
```

### 读取 CLI JSON 输出

- `ok=true` 时从 `result.results` 取记录，从 `result.provider` 取本次来源（即 `--provider`
  的值）。固定结构的记录还带行级 `source`。`convexvalue.options.screen` 和
  `convexvalue.options.query` 保留用户请求的列，来源统一读 `result.provider`（`convexvalue`）。
- `results=[]` 表示该来源在本次条件或页码下返回零条。价格为 `null` 表示该字段缺值；数值
  `0` 按真实零值呈现。
- `ok=false` 时说明哪家查询失败及错误原因。富途新闻返回部分结果时，
  `result.extra.results_metadata.coverage` 会列出缺口。多源任务中分别呈现已取得的结果和各
  来源的状态。
- 新闻摘要逐条附发布时间、发布媒体和原文链接。例如，同时查两家的 AAPL 报道时，分别列出
  Finnhub 和 ConvexValue 的结果（同一命令 `news.company`，只换 `--provider`），并注明
  ConvexValue 查询的页码。

---

## Python 库方式调用（`from openbb import obb`）

在安装了本项目包并运行过 `openbb-build` 的 Python 环境中，直接导入 `obb` 即可调用同一套路由，
无需起子进程或解析 CLI JSON。

### 1. 导入与运行时凭据设置

凭据会自动按前述顺序加载（`user_settings.json` > 环境变量 > `~/.openbb_platform/.env`）。
也可以在脚本中直接覆盖当前进程的凭据（使用小写键名）：

```python
from openbb import obb

# 可选：在当前进程内动态指定服务地址或密钥（无需写入环境变量或文件）
obb.user.credentials.tdx_api_base_url = "http://127.0.0.1:8000"
obb.user.credentials.convexvalue_api_key = "your-key"
```

### 2. 常用共享与专属路由的 Python 调用示例

**行情、搜索、日历、宏观、ETF/指数与新闻共享路由**（始终显式传 `provider=...`）：

```python
from openbb import obb

# 快照与 K 线（quote: akshare | hithink | tickflow | tdx | schwab；historical 另加 convexvalue，
# 亦提供 obb.etf.historical 与 obb.index.price.historical，支持多标的 symbol="AAPL,SPY"）
q = obb.equity.price.quote(symbol="600519.SH", provider="akshare")
bars = obb.equity.price.historical(
    symbol="00700.HK",
    interval="30m",
    adjustment="splits_and_dividends",
    start_date="2026-02-09",
    end_date="2026-02-10",
    provider="tdx",
)
us_bars = obb.equity.price.historical(symbol="AAPL,SPY", interval="1d", provider="convexvalue")

# 标的检索与筛选（search: akshare|convexvalue|hithink|tdx|tickflow；screener: convexvalue）
found = obb.equity.search(query="600519", is_symbol=True, provider="tdx")
screen = obb.equity.screener(sector="Technology", mktcap_min=100_000_000_000, provider="convexvalue")

# 美股基本面 / 历史与前瞻预测 / 持股 13F / SEC 披露 / 指数快照 / 美债 / ETF（convexvalue 付费 FMP；
# 注意 obb.equity.estimates.consensus 是 PriceTargetConsensus，convexvalue 不支持，用 historical/forward_* 替代）
inc_us = obb.equity.fundamental.income(symbol="AAPL", period="annual", limit=4, provider="convexvalue")
est_us = obb.equity.estimates.historical(symbol="AAPL", provider="convexvalue")
fwd_eps = obb.equity.estimates.forward_eps(symbol="AAPL", provider="convexvalue")
disc = obb.equity.discovery.filings(start_date="2026-11-20", end_date="2026-12-15", form_type="8-K", provider="convexvalue")
inst_us = obb.equity.ownership.institutional(symbol="AAPL", provider="convexvalue")
yc_us = obb.fixedincome.government.yield_curve(provider="convexvalue")
etf_us = obb.etf.holdings(symbol="SPY", provider="convexvalue")
idx_snap_cv = obb.index.snapshots(symbol=["^GSPC", "^NDX"], provider="convexvalue")

# 中国宏观（akshare）、指数快照（tickflow）、财报与财经日历（futunn / convexvalue）
cn_cpi = obb.economy.cpi(country="china", transform="yoy", provider="akshare")
cn_lpr = obb.economy.indicators(symbol="CN_LPR_1Y", provider="akshare")
idx_snap = obb.index.snapshots(region="cn", provider="tickflow")
econ_cal = obb.economy.calendar(country="US", provider="futunn")

# 美股期权链（provider: schwab | convexvalue）
sw_chain = obb.derivatives.options.chains(
    symbol="AAPL",
    provider="schwab",
    dte=45,
    strike_count=20,
)
cv_chain = obb.derivatives.options.chains(symbol="SPY", provider="convexvalue")

# 公司新闻与综合新闻（provider: convexvalue | finnhub | futunn | hithink）
co_news = obb.news.company(symbol="AAPL", provider="finnhub", limit=10)
gen_news = obb.news.world(provider="futunn", limit=10)
```

**ConvexValue 与 TDX 专属路由**（默认即走对应来源，无需传 `provider`）：

```python
# 合约历史 K 线与单日行情（注意参数名为 symbol，传完整合约代码）
opt_bars = obb.convexvalue.options.historical(
    symbol="O:SPY260918C00600000",
    start_date="2026-06-15",
    end_date="2026-07-02",
)
opt_day = obb.convexvalue.options.open_close(
    symbol="O:SPY260918C00600000",
    date="2026-09-02",
)

# 合约筛选（POST 路由，不声明 provider 参数；可直接传原生 list[dict] / list[str]）
screened = obb.convexvalue.options.screen(
    underlying_symbol="SPY",
    min_open_interest=1000,
    extra_filters=[{"field": "delta", "op": "gte", "value": 0.3}],
    columns=["ticker", "delta", "open_interest"],
)

# 只读 SQL（POST 路由，不声明 provider 参数；可直接写含逗号 , 与分号 ; 的完整 SQL）
sql_res = obb.convexvalue.options.query(
    sql="SELECT underlying_ticker, SUM(open_interest) AS total_oi FROM options_snapshots GROUP BY 1 LIMIT 5"
)

# 标识反查（CIK / CUSIP / ISIN）与最新全市场 13F 披露流
cik_hit = obb.convexvalue.equity.lookup(cik="0000320193")
filings_latest = obb.convexvalue.ownership.filings(limit=10)

# 深度持股：受益所有权 / 机构绩效 / 行业配置 / 基金披露（百分比统一归一化为小数）
bo = obb.convexvalue.ownership.beneficial_ownership(symbol="AAPL", limit=20)
perf = obb.convexvalue.ownership.holder_performance(cik="0001067983", page=0, limit=10)
ind = obb.convexvalue.ownership.holder_industry_breakdown(cik="0001067983", year=2025, quarter=4)
summary = obb.convexvalue.ownership.industry_summary(year=2025, quarter=4, limit=20)
fh = obb.convexvalue.ownership.fund_holders(symbol="VFIAX", limit=20)
fh_search = obb.convexvalue.ownership.fund_holders_search(name="Vanguard 500", limit=10)

# 全球交易所交易时段与假日日历
mh = obb.convexvalue.market.hours(exchange="NASDAQ")   # 省略 exchange 查全部交易所
hol = obb.convexvalue.market.holidays(exchange="NASDAQ", start_date="2026-01-01", end_date="2026-12-31")

# 机构持仓明细与多主题新闻已全部归入官方共享路由（显式 provider="convexvalue"）：
holders = obb.equity.ownership.major_holders(symbol="AAPL", limit=20, provider="convexvalue")
pr = obb.news.company(symbol="AAPL", press_release=True, page=0, limit=20, provider="convexvalue")
fx = obb.news.world(topic="forex", symbol="EURUSD", page=0, limit=20, provider="convexvalue")
cr = obb.news.world(topic="crypto", symbol="BTCUSD", page=0, limit=20, provider="convexvalue")
ar = obb.news.world(topic="fmp_articles", page=0, limit=20, provider="convexvalue")

# 估值与财务评分（obb.convexvalue.fundamental.*，无需传 provider）
dcf_row = obb.convexvalue.fundamental.dcf(symbol="AAPL")
dcf_lev = obb.convexvalue.fundamental.dcf(symbol="AAPL", levered=True)
proj = obb.convexvalue.fundamental.custom_dcf(symbol="AAPL", revenue_growth_pct=8.5, ebitda_pct=32, limit=5)
owe = obb.convexvalue.fundamental.owner_earnings(symbol="AAPL", limit=5)
ev = obb.convexvalue.fundamental.enterprise_values(symbol="AAPL", period="quarter", limit=8)
scores = obb.convexvalue.fundamental.financial_scores(symbol="AAPL")

# TDX 期货报价与期货合约检索（search 只接受 query 与 is_symbol，无 market 参数）
tdx_fq = obb.tdx.futures.quote(symbol="IF2606.CFFEX")
tdx_fs = obb.tdx.futures.search(query="IF", is_symbol=True)
```

**同花顺（`hithink`）常用 Python 调用示例**：

```python
# 官方共享路由（显式 provider="hithink"）
inc = obb.equity.fundamental.income(symbol="600519.SH", period="annual", limit=4, provider="hithink")
val = obb.equity.fundamental.metrics(symbol="600519.SH,000001.SZ", provider="hithink")
etf_h = obb.etf.holdings(symbol="510300.SH", provider="hithink")
# 注意：derivatives.futures.info 必须用关键字传 symbol=...（不要位置传参）
fut_info = obb.derivatives.futures.info(symbol="IC2612.CFE", provider="hithink")

# 同花顺专属路由（obb.hithink.*，无需传 provider）
lhb = obb.hithink.a_share.dragon_tiger_list(board_type="all")
pos = obb.hithink.futures.positions_contract_daily(thscode="IC2612.CFE", variety="IC", date="2026-12-11")
avg_series = pos.extra["results_metadata"].get("average_item", [])
```

### 3. 读取 `OBBject` 结果

每次调用都返回一个 `OBBject` 实例：

```python
res = obb.equity.price.quote(symbol="600519.SH", provider="akshare")

res.provider                             # "akshare"
res.results                              # list[Data]（期权链除外，见下节）
res.extra.get("results_metadata", {})    # 分页、覆盖率、合约计数等元信息
res.warnings                             # 告警列表或 None

df = res.to_df()                         # pandas.DataFrame
rows = res.to_dict(orient="records")     # list[dict]
```

> **单行动态模型注意事项（`openbb-core 2.0.1`）**：`obb.convexvalue.options.query` 返回
> 动态列模型；当查询结果**恰好 1 行**（如 `SELECT count(*) AS n ...`）时，`res.to_df()` 和
> `res.to_dict()` 会触发 `openbb-core 2.0.1` 的标量 DataFrame 构造报错
> (`ValueError: If using all scalar values, you must pass an index`)。读取
> `options.query` 结果时，统一用模型导出写法更安全：
>
> ```python
> import pandas as pd
>
> rows = [row.model_dump() for row in sql_res.results]
> df = pd.DataFrame(rows)
> ```

### 4. 处理官方 `OptionsChainsData`（`obb.derivatives.options.chains`）

`obb.derivatives.options.chains(...)` 返回的 `res.results` 不是 `list[Data]`，而是 OpenBB 官方列式
`OptionsChainsData` 对象：

```python
res = obb.derivatives.options.chains(symbol="SPY", provider="convexvalue")
meta = res.extra.get("results_metadata", {})

# 方式一：to_df() 返回标准与扩展列（空链时安全返回空 DataFrame）
df_core = res.to_df()

# 方式二：非空时可用官方属性读取含衍生列的 DataFrame 及快捷字段
if meta.get("contract_count", 0) > 0:
    chain = res.results
    df_full = chain.dataframe   # 含 dte 等衍生列
    expirations = chain.expirations
    strikes = chain.strikes
    has_iv, has_greeks = chain.has_iv, chain.has_greeks
```

> **空链注意事项（`openbb-core 2.0.1`）**：当上游返回 0 条合约时，`res.to_df()` 会安全返回
> 空 `DataFrame`；但直接访问 `res.results.dataframe` 会抛 `OpenBBError`（提示缺少
> `underlying_price`），`repr(res.results)` 会抛 `AttributeError`。因此访问
> `res.results.dataframe` 前务必先判 `contract_count > 0`，或统一用 `res.to_df()`。

### 5. 错误处理与多源对照模板

参数校验失败（如把 `symbol` 传成整数 `600519`、Schwab 漏传 `dte`/`strike_count`、传入未安装的
`provider`）、凭据缺失或上游请求失败，在 Python SDK 中统一抛出 `OpenBBError`：

```python
from openbb import obb
from openbb_core.app.model.abstract.error import OpenBBError

results_by_source = {}
for provider in ("akshare", "tdx"):
    try:
        res = obb.equity.price.quote(symbol="600519.SH", provider=provider)
        results_by_source[provider] = {
            "ok": True,
            "rows": [row.model_dump() for row in res.results],
            "metadata": res.extra.get("results_metadata", {}),
        }
    except OpenBBError as exc:
        results_by_source[provider] = {"ok": False, "error": str(exc)}
```

Python 调用常见坑速查：

- **`symbol` 必须传 `str`**：传 `symbol=600519` 会直接在参数校验层抛 `OpenBBError`；A 股、港股请始终写带后缀的字符串（`"600519.SH"`、`"00700.HK"`）。
- **`obb.derivatives.futures.info` 使用关键字参数**：需写 `symbol="IC2612.CFE", provider="hithink"`，位置传参会与 OpenBB 生成的 `(provider, **kwargs)` 签名冲突。
- **`obb.convexvalue.options.screen` / `query` 无 `provider` 参数**：两条均为 POST 路由，直接传业务字段（如 `sql=...`、`extra_filters=[...]`），不要再传 `provider="convexvalue"`。
- **空结果 vs 异常**：上游正常返回空数据时不会抛异常，而是返回 `res.results == []`（期权链为 `contract_count == 0`）；`None` 表示缺值，`0` / `0.0` 表示真实零值。
