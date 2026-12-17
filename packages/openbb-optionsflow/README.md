# openbb-optionsflow

面向 OpenBB Platform V5（`openbb-core` / `openbb-derivatives` `>=2.0.0`）的期权异常大单（Unusual Options Flow）单源扩展包。安装后注册 `optionsflow` provider，挂载官方共享命令 `derivatives.options.unusual`。

## 凭据与连接配置

直连存储 `options_flow` 表的 PostgreSQL 数据库（只读 `SELECT`，每次调用短连接直连，无跨事件循环全局连接池）：

- 主配置：`OPTIONSFLOW_DATABASE_URL`（或 `~/.openbb_platform/user_settings.json` 中的 `"optionsflow_database_url"`）
- 支持协议头：`postgresql://`、`postgres://` 及 SQLAlchemy 风格 `postgresql+asyncpg://`（连接前自动归一为标准 `postgresql://`）

## 查询命令与参数

```bash
openbb derivatives.options.unusual --provider optionsflow \
  [--symbol TSLA] \
  [--start_date YYYY-MM-DD] \
  [--end_date YYYY-MM-DD] \
  [--alert_kind interval|hot] \
  [--interval_type 5Min] \
  [--option_type call|put] \
  [--side Bid|Ask] \
  [--sentiment bullish|bearish] \
  [--expiration YYYY-MM-DD] \
  [--min_premium 100000] \
  [--min_vol_oi 2.0] \
  [--dte_min 0] \
  [--dte_max 45] \
  [--max_multileg_percent 0.1] \
  [--sort_by timestamp|premium|vol_oi] \
  [--sort_dir desc|asc] \
  [--limit 50]
```

### 告警类别（alert_kind）：interval 与 hot 互斥

Unusual Whales 把同一笔大单以两类告警写入同一张 `options_flow` 表（复用 `interval_type` 列）：`🕑 Interval (5 Min)`（存为 `interval_type = '5Min'`，`interval_volume` 为 5 分钟窗口成交量）与 `🔥 Hot Contract`（存为 `interval_type = 'Hot'`，`interval_volume` 为该合约当日累计 `Overall Volume`）。同一笔交易往往几秒内先后触发两条（"孪生告警"），因此二者**互斥查询、绝不合并**：

- `--alert_kind interval`（默认）：SQL 下推 `LOWER(interval_type) <> 'hot'`，默认排除 Hot 行，避免孪生告警重复计数与口径混用；**没有 `all` 模式**（`--alert_kind all` 参数层直接报错）。
- `--alert_kind hot`：SQL 下推 `LOWER(interval_type) = 'hot'`，只返回 Hot Contract 行；**输出行完全不携带 `interval_type` 字段**（`model_dump()`、JSON、`to_df()` 列中均不存在该键）。
- `--interval_type 5Min`：仅在默认 `interval` 模式下按分钟窗口粒度过滤，大小写不敏感（`5min`/`5Min` 归一为 `5Min`；仅接受 `^[1-9]\d*min$` 的正分钟数，如 `10Min`/`15min`/`30Min`）。传 `--interval_type Hot`（任意大小写）在参数层直接报错并提示改用 `--alert_kind hot`；`--alert_kind hot` 与 `--interval_type` 同传同样参数层报错。
- `interval_volume` 语义按类别区分：`interval` 行为告警窗口成交量，`hot` 行为合约当日累计总成交量。

### 准确性约定

- **美东交易日切窗**：`start_date` / `end_date` 按 `America/New_York` 自然日 `[00:00:00 ET, 23:59:59.999999 ET]` 换算为 UTC 查询 `timestamp`；省略时默认取美东最近 7 天 `[today_et - 7d, today_et]`。
- **`sentiment` 服务端 SQL 下推**：按 Unusual Whales 方向定义在 SQL `WHERE` 子句中直接过滤（`bullish` = `Call@Ask` 或 `Put@Bid`；`bearish` = `Call@Bid` 或 `Put@Ask`），避免 `LIMIT` 后客户端截断漏单。
- **成交时 `dte` vs 合约 `expiration`**：`dte_min` / `dte_max` 过滤异动发生当刻的 DTE，`expiration` 精确过滤合约到期日 `YYYY-MM-DD`。
- **比例量纲防呆**：`otm_percent` 与 `multileg_percent` 为 `0..1` 小数比例（`0.1` = 10%），`max_multileg_percent` 仅接受 `[0.0, 1.0]`（误传 `10` 会在参数层拒绝）；`bid_percent` / `ask_percent` 为 `0..100` 整数百分比。
- **OCC 合约代码联动**：输出 `contract_symbol` 为无空格 OCC 代码（如 `TSLA260516C00300000`），可直接传给 `convexvalue.options.historical` 或 `convexvalue.options.open_close` 查询单合约 K 线。
