# openbb-akshare

OpenBB V5 单源扩展：AKShare 的 A 股与港股行情。装包即注册 `openbb_akshare` provider 与
`openbb_akshare.*` 命令命名空间，不依赖仓库源码或其他包。

- 覆盖：沪深 A 股报价与 K 线（`1m/5m/15m/30m/60m/1d/1w/1M`）、港股快照与
  日/周/月 K、港股分钟线。
- 复权（`adjustment`）：`splits_and_dividends`（前复权 `qfq`，默认）、`backward`（后复权 `hfq`）、`unadjusted`（不复权 `""`）；`1m` 走近 5 日分时接口（不复权）。
- 默认窗口：`--start_date` 缺省时按 `interval` 自动回看（见下表，避免拉取上市至今全量历史）；显式传入 `start_date` 时以传入值为准。
- SDK 接口（akshare `>=1.20.46,<1.21`，锁内实装 `1.20.74`）：
  `stock_zh_a_spot_em`、`stock_zh_a_hist_em`、`stock_zh_a_hist_min_em`、
  `stock_individual_info_em`、`stock_hk_spot_em`、`stock_hk_hist_em`、
  `stock_hk_hist_min_em`。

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

`equity.price.historical` 调用省略 `start_date` 时，按 `interval` 从基准日（显式
`end_date`，缺省为交易所当地今天）回看以下自然日：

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

## 盘中未收盘告警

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
- 空 K 线窗口（`None`、无列空 DataFrame、零行 DataFrame）都返回 `[]`；行情快照为空或
  代码不在快照表中同样按空处理。
- 单个价格为空（含 `NaN` 与停牌标记 `-`/`--`）时整根 bar/报价保留，其余字段照常；
  名称是 `NaN` 时输出 null。
- 行情快照请求失败（429/HTTP 错误）直接报错，只有“代码不在快照表中”才回退单票接口。
- SDK 异常文本可能含端点 URL，对外只保留异常类名并切断错误链。
- 分钟线把 `start_date`/`end_date` 传给 SDK，并在本地再按窗口过滤一次。