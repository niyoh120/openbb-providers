# openbb-tickflow

OpenBB V5 单源扩展：TickFlow 报价快照与日 K。装包即注册 `openbb_tickflow` provider 与
`openbb_tickflow.*` 命令命名空间，不依赖仓库源码或其他包。

- 覆盖：沪深、港股、美股的报价快照与**日 K（`interval` 只有 `1d`）**。
- 上游：`/v1/quotes`（按 5 个 symbol 分批）与 `/v1/klines`（`period=1d`）。

## 配置

| 变量 | 必需 | 说明 |
| --- | --- | --- |
| `TICKFLOW_API_KEY` | 是 | 以 `X-API-Key` 请求头发送；只出现在请求头，不进入错误、日志或覆盖元数据。缺失 = 源关闭并给出明确文案。 |
| `TICKFLOW_BASE_URL` | 否 | 上游根地址，默认 `https://api.tickflow.org`。只接受纯 http(s) URL：拒绝 userinfo、query、fragment（含空分隔符）、空白/控制字符与越界端口；拒绝时回显固定文案，不回显取值。显式空串 = 使用默认地址，缺失与非法仍可区分。 |

## 命令

```bash
openbb openbb_tickflow.quote --symbol 600519.XSHG
openbb openbb_tickflow.quote --symbol 700.HK
openbb openbb_tickflow.historical --symbol AAPL --interval 1d
openbb openbb_tickflow.historical --symbol 600519.XSHG --start_date 2026-02-01 --end_date 2026-02-10
```

## 默认回看窗口

`historical` 省略 `start_date` 时按 `interval` 取默认回看窗口：`1d` 为 **90 天**
（`DEFAULT_LOOKBACK_DAYS`）。基准日按交易所当地日历取：

- 给了 `end_date` 就以其为基准日（`start_date = end_date - 90 天`）；`end_date` 无法解析时
  不补默认值，交给参数校验层报错；
- 否则以**市场当地今天**为基准日：沪深、港股用 `Asia/Shanghai`，美股用 `America/New_York`，
  与宿主时区无关。

## 盘中未收盘告警

最新一根 K 线可能只是盘中快照（OHLCV 尚未定稿）。当同时满足下面两条时，
`historical` 会发出官方 `warnings.warn(..., OpenBBWarning)`：

1. 该 symbol 所属市场正处于常规交易时段（沪深 09:30–11:30、13:00–15:00；港股
   09:30–12:00、13:00–16:00；美股 09:30–16:00；均为周一至周五当地时间）；
2. 最新一根 K 线的日期等于交易所当地今天。

告警文案形如 `AAPL: US market is currently open; the last bar may be a partial-session snapshot (OHLCV not final).`
盘外、午休、周末与「最新一根是昨日」的情形都不告警；节假日日历不在判定范围内。

## 符号（只接受字符串）

`symbol` 是纯字符串字段。官方 CLI 把裸数字解析成整数（`--symbol 600519` → 整数），
这会被拒绝（OpenBB 参数校验层即失败）且不发请求；整数、布尔、负数、空串同理。
批量/JSON 调用里的字符串符号可正常查询（`{"symbol": "600519.XSHG"}`），前导零与后缀原样保留。

发往上游的符号会按供应商协议转换并保留：

| 用户写法 | 发往 TickFlow |
| --- | --- |
| `600519.XSHG` / `600519.SH` | `600519.SH` |
| `000001.XSHE` / `000001.SZ` | `000001.SZ` |
| `700.HK` | `00700.HK`（补足 5 位，供应商要求） |
| `AAPL` | `AAPL.US` |
| `AAPL.US` | `AAPL.US` |

## 结果与错误语义

- 每条记录带 `source="tickflow"`；`result.provider` 为 `openbb_tickflow`。
- 合法空（`data: []`）→ 空结果 `[]`；单个价格为 null 时其余字段保留；真实 0 保留。
- 畸形载荷一律是本源的脱敏错误：顶层非对象、缺 `data`、`data` 类型不符、行元素非对象、
  列模式缺时间列、列非数组或长度不对齐、非数值单元格。
- `interval` 只接受 `1d`；`5m` 等在参数校验层被拒绝（不发起请求）。
- `adjustment` 支持 `splits_and_dividends`（比例前复权 `forward`，默认）、`backward`（比例后复权 `backward`）与 `unadjusted`（不复权 `none`）；不支持的值在参数层拒绝。
- 交易窗口的 epoch 边界按市场时区计算（沪深 Asia/Shanghai、港股 Asia/Hong_Kong、
  美股 America/New_York），与宿主时区无关。