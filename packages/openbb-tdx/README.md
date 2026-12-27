# openbb-tdx

OpenBB V5 单源扩展：通过本机 `tdx-api` HTTP 服务查询 TDX 行情。装包即注册
`openbb_tdx` provider 与 `openbb_tdx.*` 命令命名空间，不需要仓库源码、`PYTHONPATH` 或任何
其他包的配合。

- 覆盖：沪深 A 股、港股（主板/GEM）、美股（无点号 ticker）、指数
  （SPX/DJI/IXIC/NDX/HSI/HSCEI/HSTECH）、国内期货（SHFE/DCE/CZCE/CFFEX/GFEX）、
  国际期货（COMEX/NYMEX/CBOT）与上海黄金交易所现货递延（AU.SGE/AG.SGE/AU9999.SGE）。
- 周期：`1m`、`5m`、`15m`、`30m`、`60m`、`1d`、`1w`、`1M`（不接受别名，大小写敏感）。
- 复权（`adjustment`）：`splits_and_dividends`（前复权 `qfq`，默认）、`unadjusted`（不复权 `none`）；指数与期货标的（`SPX`/`HSI`/`rb.SHFE` 等）无除权除息，发往 `tdx-api` 时自动使用 `none`。
- 行情来源：本机 `tdx-api` 的 `/api/v1/quotes`、`/api/v1/klines` 与目录端点
  `/api/v1/instruments`、`/api/v1/instruments/search`、`/api/v1/instruments/info`。

## 配置

| 变量 | 必需 | 说明 |
| --- | --- | --- |
| `TDX_API_BASE_URL` | 是 | tdx-api 根地址，如 `http://127.0.0.1:8011`。只接受纯 http(s) URL：拒绝 userinfo、query、fragment（含空分隔符）、空白/控制字符与越界端口，拒绝时的错误文案只点变量名，不回显取值。 |
| `TDX_API_KEY` | 否 | 以 `X-API-Key` 请求头发送；只出现在请求头，不进入错误信息、日志或覆盖元数据。 |

三种状态严格区分：变量缺失或显式空串 = 源关闭（命令明确报 disabled）；变量存在但非法 =
固定文案的配置错误（若同时有 URL 与 key 的错误，先报 URL）。校验在请求编码前完成，原始环境
变量不做 strip，带首尾空白的值按非法处理。密钥含空白/控制字符/非 ASCII 时同样按固定文案拒绝，
固定文案只点变量名、不回显取值。

## 命令

共享官方路由（`--provider tdx`）：

```bash
# 报价快照
openbb equity.price.quote --symbol 600519.XSHG --provider tdx
openbb equity.price.quote --symbol 00700.HK --provider tdx
openbb equity.price.quote --symbol SPX --provider tdx

# 日线（不给 start_date 时取默认回看区间，1d = 90 天）
openbb equity.price.historical --symbol 600519.XSHG --interval 1d --provider tdx

# 分钟线窗口一次返回（服务端按 start/end 过滤，不再翻页）
openbb equity.price.historical --symbol AAPL --interval 5m --start_date 2026-02-10 --end_date 2026-02-10 --provider tdx

# 股票搜索（目录翻页 + 精确代码快路径）
openbb equity.search --query 600519 --provider tdx
openbb equity.search --query 贵州茅台 --provider tdx

# ETF / 指数历史 K 线
openbb etf.historical --symbol 510300.SH --interval 1d --provider tdx
openbb index.price.historical --symbol SPX --interval 1d --provider tdx
openbb index.price.historical --symbol 000300.XSHG --interval 1d --provider tdx

# 期货历史 K 线（主连或指定 YYYY-MM 月合约）
openbb derivatives.futures.historical --symbol rb.SHFE --interval 1d --provider tdx
openbb derivatives.futures.historical --symbol GC.COMEX --expiration 2026-12 --interval 1d --provider tdx
```

`tdx.futures.*` 专属路由（本包核心扩展挂载；期货实时报价与搜索在官方 V5
没有对应的标准模型，因此放在 provider 命名空间下）：

```bash
# 期货实时报价（无 expiration 为主连，SGE 现货递延直接用产品符号）
openbb tdx.futures.quote --symbol rb.SHFE
openbb tdx.futures.quote --symbol GC.COMEX --expiration 2026-12
openbb tdx.futures.quote --symbol AU.SGE

# 期货合约搜索（品种码 / 用户 symbol / 中文产品名，含 CFFEX 合成目录）
openbb tdx.futures.search --query si
openbb tdx.futures.search --query 工业硅
openbb tdx.futures.search --query RB --is_symbol true
openbb tdx.futures.search --query 沪深300
openbb tdx.futures.search --query 10年期国债
```

搜索覆盖国内期货全品种中文别名（`螺纹钢`、`热轧卷板`、`工业硅`、`碳酸锂` 等按
交易所 + 品种码索引，跨交易所重码如 `SI.GFEX` 工业硅与 `SI.COMEX` 白银互不串扰）；
CFFEX 因服务端无目录而由本地合约日历合成（IF/IH/IC/IM 股指与 TS/TF/T/TL 国债），
返回主连（`IFL0` → `IF.CFFEX`）与活跃季度合约（股指当月/下月/下季/隔季、国债当季/下季/隔季，
结算日后自动滚动），`symbol` + `expiration` 可直接回查报价与 K 线。`--is_symbol true`
只匹配代码与 symbol，不匹配中文名。

### 默认 `start_date` 回看区间

不传 `start_date` 时，按 `interval` 补一个回看区间（不同粒度用不同回看天数，避免周线/月线
一口气取回多年前数据）；基准日是 `end_date`（给了且可解析时）或标的所在交易所的
当地今天（美股按纽约日期，沪深/港股按上海日期，因此北京时间凌晨查询美股仍落在同一个
美股交易日）。显式传入 `start_date` 时原样保留。直接调用
`adapter.fetch_price(..., start_date=None, end_date=None)` 时不做客户端回看：请求带
`end=<交易所当地今天>`，由服务端给出自己的默认窗口（最新 100 根），默认回看只在命令层
（Fetcher）补齐。

| `interval` | 默认回看天数 |
| --- | --- |
| `1m` | 5 |
| `5m` | 10 |
| `15m` | 15 |
| `30m` | 30 |
| `60m` | 60 |
| `1d` | 90 |
| `1w` | 365 |
| `1M` | 1095 |

### 盘中未收盘 K 线告警

若最新一根 K 线的日期等于交易所当地今天，且该市场此刻处于常规交易时段（沪深
09:30–11:30 / 13:00–15:00，港股 09:30–12:00 / 13:00–16:00，美股纽约 09:30–16:00，均为
周一至周五），返回结果的同时发一条官方 `OpenBBWarning`：

```
AAPL: US market is currently open; the last bar may be a partial-session snapshot (OHLCV not final).
```

盘外、周末、最后一根为昨日及更早的 K 线、以及指数标的（`SPX`/`HSI` 等，指数是点位、
不存在未收盘个股 bar）都不发告警。告警只提示数据可能未定稿，不改动返回的行，也不写入
`results_metadata`；节假日日历未内置，工作日一律按开市处理。

## 符号（只接受字符串）

`symbol` 是**纯字符串**字段。官方 CLI 会把裸数字参数解析成整数（`--symbol 600519`
→ 整数 `600519`），这被明确拒绝并提示使用带后缀的写法；整数、布尔、负数、空串
在校验层直接失败，不发起任何上游请求。批量/JSON 调用里符号本来就是字符串，可正常
查询（`{"symbol": "600519.XSHG"}`）。搜索类 `query` 字段同样**只收字符串**：
整数与布尔在参数层被拒，纯数字查询请用嵌套引号（`--query '"600519"'`）或 `--batch`
JSON 管道。

- 沪深：`600519.XSHG`、`600519.SH`、`600519.SS` 等价；`000001.XSHE`、`000001.SZ`
  等价；裸 6 位代码按前缀推断市场。
- 港股：`00700.HK`，前导零保留（`700.HK` 自动补齐为 5 位）。
- 美股：`AAPL`；`AAPL.US` 的 `.US` 会被剥离。带内部点号的类股（`BRK.B`）在请求前
  拒绝：tdx-api 的代码截断规则会让返回的 code 无法与请求匹配，请改用无点号 ticker。
- 指数：`SPX`、`DJI`、`IXIC`、`NDX`；`HSI`、`HSCEI`、`HSTECH`；CN 指数用带后缀的
  6 位代码（`000300.XSHG`，裸 6 位代码有股票/指数歧义，只用于 `equity.search`）。
- 期货/SGE：`<品种码>.<交易所>`，如 `rb.SHFE`、`TA.CZCE`、`si.GFEX`、`GC.COMEX`、
  `CL.NYMEX`、`ZC.CBOT`；月合约用 `expiration=YYYY-MM`（国内 `RB2610`、国际
  `GC26Z`），不给 expiration 为主连（国内商品 `L8`、CFFEX `L0`、国际 `00W`）；
  SGE 现货递延：`AU.SGE`、`AG.SGE`、`AU9999.SGE`（无 expiration 概念）。

## 结果与错误语义

- 每条记录带 `source="tdx"`；`result.provider` 为 `openbb_tdx`。
- 上游 200 且无数据（空 quotes）→ 空结果 `[]`；只含标识字段的快照同样按空处理。
- 单个价格为空时整根 bar 保留（OHLC 均可为 null），量/额缺失为 null。
- K 线窗口模式一次请求：带 `start_date` 时发 `start`（可选 `end`），只给 `end_date` 时仅发
  `end`，两者都不给时发 `end=<交易所当地今天>`；窗口请求永不携带 `offset`/`limit`，窗口元数据
  契约为 `complete`（bool）、`count`（真整数且与返回行数一致）、`limit`（真整数 ≥ 1）、
  `truncated`（仅 `None`/`"limit"`/`"max_window_bars"`）、`offset`（若出现必须是真整数 `0`），
  违约即失败。
- 窗口超过服务端 20000 根上限（`meta.truncated="max_window_bars"`）时照常返回最新窗口内的行，
  同时发一条官方 `OpenBBWarning`：

  ```
  TDX kline window exceeded the service's 20000-bar cap; the oldest bars of the requested range are missing (meta.truncated=max_window_bars).
  ```
- 分钟线：美股会话跨北京时间午夜时按会话重建日期（仅 `.us` 市场、且只在
  “傍晚→清晨”跨越时滚动）；窗口答案一次完整送达，rollover 在单条升序序列上跑一次，
  然后去重并按时间升序排序，线序异常也能按时间升序返回；A 股/港股同日乱序 bar 保持原日期。
- 上游 HTTP 错误、非法 JSON、缺 data/meta 都映射为脱敏失败，错误链不携带原始文本。

## 期货与搜索语义

- `tdx.futures.quote`：`/quotes` 单行快照，字段含 `name`（产品或合约名）、`last_price`、
  `open/high/low`、`prev_close`、`volume`、`change`、`change_percent`（与 `equity.price.quote`
  一致采用 OpenBB 标准归一化小数，`0.0147` = `1.47%`）；上游 200 且无数据
  或快照只含标识字段时按空结果处理。
- `tdx.futures.search`：按市场 fan-out 翻页 `/instruments`（SHFE/DCE/CZCE/GFEX/COMEX/NYMEX/CBOT/SGE，
  CFFEX 目录在服务端禁用），本地匹配 code/name/symbol 与中文品种别名
  （`DOMESTIC_FUTURES_ALIASES` 按（交易所，品种码）索引），过滤辅助连续码（次连 L7、加权 L9、
  连续 00Y 只保留主连形态），并在 8 市场目录拉取成功后合成 CFFEX 目录（IF/IH/IC/IM/TS/TF/T/TL，
  主连 + 活跃季度合约，见上文）一起匹配，结果按 (exchange, code) 去重排序，每行给出可直接回查报价/K线
  的 `symbol` 与月合约 `expiration`；任一市场失败整体报错（all-or-nothing），空 `query` 不发请求。
- `equity.search`：6 位 CN 裸码与带 `.HK` 后缀的数字代码走 `/instruments/info` 精确快路径，
  未命中或其余查询翻页 `/instruments/search`；EX 搜索额外匹配 desc 字段，返回前重新按
  code/name/symbol 语义过滤；任一市场失败或目录不完整整体报错（all-or-nothing）。
- 指数与期货历史 K 线同样按 `interval` 补默认 `start_date` 回看窗口；指数是点位、期货是
  合约快照，均不触发盘中未收盘告警。
