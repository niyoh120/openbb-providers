# openbb-akshare

OpenBB V5 单源扩展：AKShare 的 A 股与港股行情、国内期货日线、A 股/港股标的检索与中国宏观指标。装包即注册 `openbb_akshare` provider 与
`openbb_akshare.*` 命令命名空间，不依赖仓库源码或其他包。

- 覆盖：沪深 A 股报价与 K 线（`1m/5m/15m/30m/60m/1d/1w/1M`）、港股快照与
  日/周/月 K、港股分钟线；国内五大交易所期货日线（`SHFE/DCE/CZCE/CFFEX/GFEX`）；
  `equity.search` 标的检索（A 股目录 + 港股主板）；中国宏观指标
  （GDP/CPI/PPI/PMI/M0-M2/LPR/Shibor）。
- 复权（`adjustment`）：`splits_and_dividends`（前复权 `qfq`，默认）、`backward`（后复权 `hfq`）、`unadjusted`（不复权 `""`）；`1m` 走近 5 日分时接口（不复权）。
- 默认窗口：`--start_date` 缺省时按 `interval` 自动回看（见下表，避免拉取上市至今全量历史）；显式传入 `start_date` 时以传入值为准。期货日线同样默认回看 90 个自然日。
- SDK 接口（akshare `>=1.20.46,<1.21`，锁内实装 `1.20.74`）：
  `stock_zh_a_spot_em`、`stock_zh_a_hist_em`、`stock_zh_a_hist_min_em`、
  `stock_individual_info_em`、`stock_hk_spot_em`、`stock_hk_hist_em`、
  `stock_hk_hist_min_em`、`stock_info_a_code_name`、`stock_hk_main_board_spot_em`、
  `futures_zh_daily_sina`、`macro_china_gdp`、`macro_china_cpi`、
  `macro_china_ppi`、`macro_china_pmi`、`macro_china_money_supply_em`、
  `interest_rate_lpr_em`、`interest_rate_shibor_js`。

## 配置

| 变量 | 必需 | 说明 |
| --- | --- | --- |
| `AKSHARE_ENABLED` | 否 | `0/false/no/off` 关闭该源（默认开启）。 |

本包没有凭据，也没有可配置的上游 URL：SDK 内部固定东方财富端点。

## 命令

```bash
openbb openbb_akshare.quote --symbol 600519.XSHG
openbb openbb_akshare.quote --symbol 00700.HK
openbb openbb_akshare.historical --symbol 600519.XSHG --interval 1d --start_date 2026-02-01 --end_date 2026-02-10
openbb openbb_akshare.historical --symbol 600519.XSHG --interval 5m
openbb openbb_akshare.historical --symbol 00700.HK --interval 1d --start_date 2026-02-10 --end_date 2026-02-10
```

共享标准模型命令（`--provider akshare`）：

```bash
# 标的检索（A 股代码裸码如 600519；港股带 .HK 后缀如 00700.HK）
obb.equity.search(query="茅台", provider="akshare")
obb.equity.search(query="00700", is_symbol=True, provider="akshare")

# 国内期货日线（<代码>.<交易所>；expiration 选月份合约，缺省主连 <代码>0）
obb.derivatives.futures.historical("rb.SHFE", provider="akshare")
obb.derivatives.futures.historical("IF.CFFEX", expiration="2026-03", start_date="2026-01-01", provider="akshare")

# 中国宏观指标目录与序列
obb.economy.available_indicators(provider="akshare")
obb.economy.indicators(symbol="CN_GDP", country="china", provider="akshare")
obb.economy.indicators(symbol="CN_SHIBOR_1W", country="china", provider="akshare")

# 中国 CPI（country 必须显式传 china；官方标准字段的 CLI 默认仍是 united_states）
obb.economy.cpi(country="china", transform="yoy", provider="akshare")
obb.economy.gdp.nominal(provider="akshare")  # country 缺省即 china
```

## 符号（只接受字符串）

`symbol` 是纯字符串字段。官方 CLI 把裸数字解析成整数（`--symbol 600519` → 整数），
这会被拒绝（OpenBB 参数校验层即失败）且不发请求；整数、布尔、负数、空串同理。
批量/JSON 调用里的字符串可正常查询（`{"symbol": "600519.XSHG"}`），前导零保留
（`000999`、`00700.HK`）。

## A 股市场判定（与 SDK 一致）

东方财富端点按**代码前缀**推导市场：`market_code = 1 if symbol.startswith("6") else 0`
（akshare 1.20.74）。因此：

- `6` 开头 → 沪市；其余（`0/1/2/3`）→ 深市，正常可用；
- `5`/`9` 开头的沪市品种（基金、B 股）无法被该规则正确寻址 → 请求前明确报错；
- 与规则冲突的显式后缀（`000001.SH`、`600519.SZ`）→ 请求前明确报错，
  不会静默返回另一市场的同名标的。

## 默认 `start_date` 回看窗口

`equity.price.historical` 与 `derivatives.futures.historical` 调用省略 `start_date`
时，按 `interval` 从基准日（显式 `end_date`，缺省为交易所当地今天）回看以下自然日；
期货仅支持 `1d`：

| `interval` | 回看自然日 | 示例（基准日 2026-02-11） |
| --- | --- | --- |
| `1m` | 5 | `2026-02-06` |
| `5m` | 10 | `2026-02-01` |
| `15m` | 15 | `2026-01-27` |
| `30m` | 30 | `2026-01-12` |
| `60m` | 60 | `2025-12-13` |
| `1d` | 90 | `2025-11-13` |
| `1w` | 365 | `2025-02-11` |
| `1M` | 1095 | `2023-02-12` |

基准日优先取 `end_date`（`str`/`datetime`/`date` 均可）；`end_date` 缺省或无法
解析时取交易所当地今天（`Asia/Shanghai`）。

## 标的检索（equity.search）

- A 股目录每次检索都读（`stock_info_a_code_name`，含科创板/北交所）；港股主板
  目录（`stock_hk_main_board_spot_em`）在查询为空、带 `.HK` 后缀、含中文字符
  或 `is_symbol=True` 且为 ≤5 位纯数字（港股代码形态，A 股为 6 位）时追加读取。
- `is_symbol=True` 按代码子串匹配（包含精确命中）；否则按代码或名称匹配，
  大小写不敏感；命中行保留上游顺序，A 股行在前、港股行在后。
- 返回符号：A 股为裸码（`600519`），港股为 `代码.HK`（保留前导零，如 `09988.HK`）。

## 期货日线（derivatives.futures.historical）

- 符号形态 `<代码>.<交易所>`，仅支持国内五大交易所 `SHFE/DCE/CZCE/CFFEX/GFEX`
  （其余后缀在参数层拒绝）；`expiration="YYYY-MM"` 读月份合约（新浪 `<代码><YYMM>`），
  缺省读主连（`<代码>0`）。
- 新浪接口返回全量历史且无日期参数，调用窗口 `[start_date, end_date]` 在本地
  闭区间过滤；`start_date` 缺省时回看 90 个自然日。
- 额外列：`open_interest`（持仓，新浪 `hold`）、`settlement`（结算价，`settle`）；
  仅支持日线（`interval` 只接受 `1d`，参数层拒绝其它值）。

## 中国宏观指标（economy.available_indicators / indicators / cpi / gdp.nominal）

`economy.indicators` 支持的序列（`country` 接受 `china`/`cn`/`中国`/`chinese`，
缺省即中国；其它国家在参数层拒绝，请改用 `provider=oecd/imf`）：

| symbol | 含义 | 频率 | SDK 接口 |
| --- | --- | --- | --- |
| `CN_GDP` / `CN_GDP_YOY` | 名义 GDP 绝对值 / 同比 | 季度 | `macro_china_gdp` |
| `CN_CPI` / `CN_CPI_YOY` | CPI 全国当月 / 同比 | 月度 | `macro_china_cpi` |
| `CN_PPI` / `CN_PPI_YOY` | PPI 当月 / 同比 | 月度 | `macro_china_ppi` |
| `CN_PMI` | 官方制造业 PMI | 月度 | `macro_china_pmi` |
| `CN_M0` / `CN_M1` / `CN_M2` | M0/M1/M2 同比 | 月度 | `macro_china_money_supply_em` |
| `CN_LPR_1Y` / `CN_LPR_5Y` | LPR 1 年 / 5 年以上 | 月度 | `interest_rate_lpr_em` |
| `CN_SHIBOR_ON`…`CN_SHIBOR_1Y` | Shibor 定价（O/N/1W/2W/1M/3M/6M/9M/1Y） | 日度 | `interest_rate_shibor_js` |

- 未知 symbol 在参数层报错并列出全部支持值；日期窗口为本地闭区间过滤。
- `economy.available_indicators` 返回上述序列的静态目录（含 `symbol_root`、
  `frequency`、`currency=CNY`、`iso=CHN`），无网络语义（一次 SDK 读表也无：目录为纯静态）。
- `economy.cpi`：中国分支读 `macro_china_cpi`；`transform` 为 `index`（全国-当月）/ `yoy`
  （同比，默认）/ `period`（环比）；`frequency="annual"` 按年取均值并落在 `YYYY-12-31`。
  注意：官方标准字段的 CLI 默认仍是 `united_states`，因此中国 CPI 必须显式传
  `country=china`（传其它国家在参数层拒绝并提示改用 `provider=oecd/fred/imf`）。
- `economy.gdp.nominal`：读 `macro_china_gdp` 的绝对值列（季度，亿元人民币）；
  `country` 缺省即 china（本包该字段为 provider extra，`akshare` 按字母序最先
  注册，合并默认值由本源提供）。
- `GDP_YOY` 读现行 `macro_china_gdp` 的同比增长列；旧版 `macro_china_gdp_yearly` /
  `macro_china_cpi_yearly` 接口在 akshare 1.20.x 已移除，本包已迁移到现行接口列。

常规交易时段内（`Asia/Shanghai`，周一至周五；A 股 09:30–11:30、13:00–15:00；
港股 09:30–12:00、13:00–16:00）若最新一根 K 线的日期等于交易所当地今天，
`equity.price.historical` 会发出官方 `warnings.warn(..., OpenBBWarning)`：

```
600519.XSHG: CN market is currently open; the last bar may be a partial-session snapshot (OHLCV not final).
```

该告警只提示最后一根 bar 可能是未收盘快照（OHLCV 未定），查询照常返回全部数据；
午休、盘后、周末以及最后一根 K 线为昨日或更早时都不告警。

## 结果与错误语义

- 每条记录带 `source="akshare"`；`result.provider` 为 `openbb_akshare`。
- 报价 `change_percent` 将东方财富百分点数（如 `9.09`）按 OpenBB 标准归一化为小数（`0.0909` = `9.09%`）。
- 空 K 线窗口（`None`、无列空 DataFrame、零行 DataFrame）都返回 `[]`；行情快照为空或
  代码不在快照表中同样按空处理。
- 单个价格为空（含 `NaN` 与停牌标记 `-`/`--`）时整根 bar/报价保留，其余字段照常；
  名称是 `NaN` 时输出 null。
- 行情快照请求失败（429/HTTP 错误）直接报错，只有“代码不在快照表中”才回退单票接口。
- SDK 异常文本可能含端点 URL，对外只保留异常类名并切断错误链。
- 分钟线把 `start_date`/`end_date` 传给 SDK，并在本地再按窗口过滤一次。
- 检索/期货/宏观的 SDK 异常同样只保留异常类名并切断错误链；无列空目录/空期货表/
  空宏观表均为合法空结果（`[]`），缺列或非表回答直接报错。
- 宏观序列的单个数值为空（`NaN`/`--`）时该观测保留、`value` 为 null。