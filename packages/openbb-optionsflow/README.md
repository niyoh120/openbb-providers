# openbb-optionsflow

面向 OpenBB Platform V5（`openbb-core` / `openbb-derivatives` `>=2.0.0`）的期权异常大单（Unusual Options Flow）单源扩展包。安装后注册 `optionsflow` provider，挂载官方共享命令 `derivatives.options.unusual`。

## 凭据与连接配置

直连存储 `options_flow` 表的 PostgreSQL 数据库（只读 `SELECT`，每次调用短连接直连，无跨事件循环全局连接池）：

- 主配置：`OPTIONSFLOW_DATABASE_URL`（或 `~/.openbb_platform/user_settings.json` 中的 `"optionsflow_database_url"`）
- 兼容环境变量：当主配置未设置时自动回退读取 `FA_DATABASE_URL`
- 支持协议头：`postgresql://`、`postgres://` 及 SQLAlchemy 风格 `postgresql+asyncpg://`（连接前自动归一为标准 `postgresql://`）

## 查询命令与参数

```bash
openbb derivatives.options.unusual --provider optionsflow \
  [--symbol TSLA] \
  [--start_date YYYY-MM-DD] \
  [--end_date YYYY-MM-DD] \
  [--option_type call|put] \
  [--side Bid|Ask] \
  [--sentiment bullish|bearish] \
  [--expiration YYYY-MM-DD] \
  [--min_premium 100000] \
  [--min_vol_oi 2.0] \
  [--dte_min 0] \
  [--dte_max 45] \
  [--max_multileg_percent 0.1] \
  [--interval_type 5Min|Hot] \
  [--sort_by timestamp|premium|vol_oi] \
  [--sort_dir desc|asc] \
  [--limit 50]
```

### 准确性约定

- **美东交易日切窗**：`start_date` / `end_date` 按 `America/New_York` 自然日 `[00:00:00 ET, 23:59:59.999999 ET]` 换算为 UTC 查询 `timestamp`；省略时默认取美东最近 7 天 `[today_et - 7d, today_et]`。
- **`sentiment` 服务端 SQL 下推**：按 Unusual Whales 方向定义在 SQL `WHERE` 子句中直接过滤（`bullish` = `Call@Ask` 或 `Put@Bid`；`bearish` = `Call@Bid` 或 `Put@Ask`），避免 `LIMIT` 后客户端截断漏单。
- **成交时 `dte` vs 合约 `expiration`**：`dte_min` / `dte_max` 过滤异动发生当刻的 DTE，`expiration` 精确过滤合约到期日 `YYYY-MM-DD`。
- **比例量纲防呆**：`otm_percent` 与 `multileg_percent` 为 `0..1` 小数比例（`0.1` = 10%），`max_multileg_percent` 仅接受 `[0.0, 1.0]`（误传 `10` 会在参数层拒绝）；`bid_percent` / `ask_percent` 为 `0..100` 整数百分比。
- **OCC 合约代码联动**：输出 `contract_symbol` 为无空格 OCC 代码（如 `TSLA260516C00300000`），可直接传给 `convexvalue.options.historical` 或 `convexvalue.options.open_close` 查询单合约 K 线。
