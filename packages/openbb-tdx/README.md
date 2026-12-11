# openbb-tdx

OpenBB V5 单源扩展：通过本机 `tdx-api` HTTP 服务查询 TDX 行情。装包即注册
`openbb_tdx` provider 与 `openbb_tdx.*` 命令命名空间，不需要仓库源码、`PYTHONPATH` 或任何
其他包的配合。

- 覆盖：沪深 A 股、港股（主板/GEM）、美股（无点号 ticker）、指数
  （SPX/DJI/IXIC/NDX/HSI/HSCEI/HSTECH）。
- 周期：`1m`、`5m`、`15m`、`30m`、`60m`、`1d`、`1w`、`1M`（不接受别名，大小写敏感）。
- 复权（`adjustment`）：`splits_and_dividends`（前复权 `qfq`，默认）、`unadjusted`（不复权 `none`）；指数标的（`SPX`/`HSI` 等）无除权除息，发往 `tdx-api` 时自动使用 `none`。
- 行情来源：本机 `tdx-api` 的 `/api/v1/quotes` 与 `/api/v1/klines`。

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

```bash
# 报价快照
openbb openbb_tdx.quote --symbol 600519.XSHG
openbb openbb_tdx.quote --symbol 00700.HK
openbb openbb_tdx.quote --symbol SPX

# 日线（不给 start_date 时取默认回看区间，1d = 90 天）
openbb openbb_tdx.historical --symbol 600519.XSHG --interval 1d

# 分钟线（起始日当天会继续翻页到覆盖早盘为止）
openbb openbb_tdx.historical --symbol AAPL --interval 5m --start_date 2026-02-10 --end_date 2026-02-10
```

### 默认 `start_date` 回看区间

不传 `start_date` 时，按 `interval` 补一个回看区间（避免用固定的最新 700 根去拉周线/月线，
那样会一口气取回十年前的数据）；基准日是 `end_date`（给了且可解析时）或标的所在交易所的
当地今天（美股按纽约日期，沪深/港股按上海日期，因此北京时间凌晨查询美股仍落在同一个
美股交易日）。显式传入 `start_date` 时原样保留。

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

直接调用 `adapter.fetch_price(..., start_date=None)` 仍走 tdx-api 的“最新 700 根”窗口，
默认回看只在命令层（Fetcher）补齐。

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
查询（`{"symbol": "600519.XSHG"}`）。

- 沪深：`600519.XSHG`、`600519.SH`、`600519.SS` 等价；`000001.XSHE`、`000001.SZ`
  等价；裸 6 位代码按前缀推断市场。
- 港股：`00700.HK`，前导零保留（`700.HK` 自动补齐为 5 位）。
- 美股：`AAPL`；`AAPL.US` 的 `.US` 会被剥离。带内部点号的类股（`BRK.B`）在请求前
  拒绝：tdx-api 的代码截断规则会让返回的 code 无法与请求匹配，请改用无点号 ticker。
- 指数：`SPX`、`DJI`、`IXIC`、`NDX`；`HSI`、`HSCEI`、`HSTECH`。

## 结果与错误语义

- 每条记录带 `source="tdx"`；`result.provider` 为 `openbb_tdx`。
- 上游 200 且无数据（空 quotes）→ 空结果 `[]`；只含标识字段的快照同样按空处理。
- 单个价格为空时整根 bar 保留（OHLC 均可为 null），量/额缺失为 null。
- K 线分页按官方游标跟随模式：`offset/limit/count/next_offset` 必须是真整数
  （`bool` 与浮点如 `0.0` 都被拒），count 与返回行数一致，cursor 缺失或倒退即失败；
  各页按 `meta.complete`/`meta.next_offset` 翻页，`KLINE_MAX_PAGES` 上限防死循环。
- 分钟线：美股会话跨北京时间午夜时按会话重建日期（仅 `.us` 市场、且只在
  “傍晚→清晨”跨越时滚动）；合并先按页序拼接并做 rollover，再去重并按时间
  升序排序，页序异常也能按时间升序返回；A 股/港股同日乱序 bar 保持原日期。
- 上游 HTTP 错误、非法 JSON、缺 data/meta 都映射为脱敏失败，错误链不携带原始文本。