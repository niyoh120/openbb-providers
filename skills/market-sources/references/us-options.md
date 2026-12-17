# 美股期权（derivatives.options.{chains,unusual} 与 convexvalue 专属路由）

## 1. 期权链：`convexvalue` vs `schwab`

| 维度 | `convexvalue` | `schwab` |
| --- | --- | --- |
| 必填参数 | 仅 `symbol`，返回**全链快照**（可选客户端切片：`--expiration` 逗号分隔 `YYYY-MM-DD`、`--dte_min`/`--dte_max` 天数、`--option_type call\|put`、`--strike_min`/`--strike_max` 价格、`--strike_count` 每到期日最近 ATM 档数；`results_metadata.returned` = 过滤后行数，`contract_count` = 上游原始总数） | **`dte` 与 `strike_count` 两项必填**，按到期天数与执行价档数截断（缺任一在参数层报错） |
| 字段范围 | 全部公共列（`contract_symbol`、`expiration`、`strike`、`option_type`、Greeks `delta/gamma/theta/vega`、`implied_volatility` 小数、`bid/bid_size/ask/ask_size`、`mark`、`theoretical_price`、`break_even_price`、`open_interest`、`volume`、OHLC、`change`/`change_percent`、`exercise_style`、`contract_size`、`last_trade_price`、`dte`、`fetched_at`）之外，**多出 `prev_close`、`vwap`、`underlying_change_to_break_even`** | 对齐全部公共列（`implied_volatility` 已换算为小数、`exercise_style` 已归一化为 `american`/`european`），**不含 `prev_close`、`vwap`、`underlying_change_to_break_even`** |
| 专属扩展 | 单合约 K 线（`historical`）、单合约单日行情（`open_close`）、服务端筛选（`screen`）、只读 SQL（`query`） | 仅期权链快照，无合约级历史/筛选/SQL |

- 查链传标的代码（`SPY`）；查合约行情传完整期权代码（`O:SPY260918C00600000`）。
- **合约行情先取活跃 `contract_symbol`**：`convexvalue.options.{historical,open_close}` 只接受期权合约代码——先从 `derivatives.options.chains --provider convexvalue`（或 `convexvalue.options.screen`）拉活跃链取 `contract_symbol`，不要猜拼 OCC 日期/行权价（不存在的合约返回空结果而非报错）。裸写（`SPY260918C00600000`）或 Schwab 空格填充格式（`"SPY   261218C00688000"`）自动归一为 `O:...`；非合约代码（裸标的 `SPY`、空白、`O:`）参数层直接报错。已到期/零成交窗口返回合法空结果（`results=[]`，`results_metadata.returned=0`），不是失败。
- 两家隐含波动率均为小数（`0.25` = 25%）；对照时注明各自快照时间、到期日与执行价。

```bash
openbb derivatives.options.chains --provider schwab --symbol AAPL --dte 45 --strike_count 20
openbb derivatives.options.chains --provider convexvalue --symbol SPY
# CV 客户端切片：45 天内、每到期日取最近 ATM 10 档
openbb derivatives.options.chains --provider convexvalue --symbol SPY --dte_max 45 --strike_count 10
```

## 2. ConvexValue 专属期权路由（POST 路由，无 `--provider`）

`convexvalue.options.screen` 与 `convexvalue.options.query` 均为 POST 路由，签名不含 `provider`：

- `screen`：CLI 可直接传 `--extra_filters '[{"field":"delta","op":"gte","value":0.3}]'`；传入 `columns` 等数组或复杂过滤条件时推荐 `--batch` 避免 shell 转义。服务端参数含 `underlying_symbol`、`option_type`、`min/max_open_interest`、`min/max_volume`、`min/max_iv`、`delta_min/max`、`expiration_date`、`sort_by`（默认 `open_interest`）、`sort_dir`、`limit`、`columns`、`extra_filters`。
- `query`：POST body 直传 `sql` / `max_rows`，不受 GET 参数逗号 `,` / 分号 `;` 拦截限制，CLI、SDK、`--batch` 均可直接书写完整多列 DuckDB 只读 SQL（只读 SELECT/WITH，DDL/DML 服务端拒绝）。

```bash
openbb convexvalue.options.historical --symbol O:SPY260918C00600000 --start_date 2026-06-15 --end_date 2026-07-02
openbb convexvalue.options.open_close --symbol O:SPY260918C00600000 --date 2026-09-02
openbb convexvalue.options.screen --underlying_symbol SPY --min_open_interest 1000 --extra_filters '[{"field":"delta","op":"gte","value":0.3}]'
openbb convexvalue.options.query --sql "SELECT underlying_ticker, SUM(open_interest) AS total_oi FROM options_snapshots GROUP BY 1 ORDER BY total_oi DESC LIMIT 5"
```

`--batch` NDJSON（`screen` 复杂过滤 / `query` 完整 SQL）：

```bash
printf '%s\n' '{"id":"s","command":"convexvalue.options.screen","params":{"underlying_symbol":"SPY","min_open_interest":1000,"extra_filters":[{"field":"delta","op":"gte","value":0.3}]}}' | openbb --batch
printf '%s\n' '{"id":"q","command":"convexvalue.options.query","params":{"sql":"SELECT underlying_ticker, count(*) AS n FROM options_snapshots GROUP BY 1 LIMIT 5","max_rows":10}}' | openbb --batch
```

`screen`/`query` 保留用户请求的列，来源统一读 `result.provider`（`convexvalue`）。

## 3. 期权异常大单（`derivatives.options.unusual --provider optionsflow`）

直连 PostgreSQL `options_flow` 库表查询 Unusual Whales 期权异动大单（需配置 `OPTIONSFLOW_DATABASE_URL`）：

- **时间窗口**：`--start_date` / `--end_date` 按 **`America/New_York` 交易日自然日** `[00:00:00 ET, 23:59:59.999999 ET]` 切窗后转 UTC 查询；省略时默认取美东最近 7 天 `[today_et - 7d, today_et]`。
- **告警类别 `--alert_kind`：`interval`（默认）与 `hot` 互斥，无 `all` 模式**：UW 把同一笔大单以两类告警写入同一张表（复用 `interval_type` 列）：`Interval (5 Min)`（`interval_type='5Min'`，窗口成交量）与 `Hot Contract`（`interval_type='Hot'`，当日累计成交量），同一笔交易常几秒内双发（"孪生告警"）。默认 `interval` 下推 `LOWER(interval_type) <> 'hot'` 排除 Hot 行避免重复计数；`hot` 下推 `LOWER(interval_type) = 'hot'` 且**输出行完全不含 `interval_type` 字段**（JSON/DataFrame 均无此键）；`--alert_kind all` 参数层报错。
  - `--interval_type 5Min`：仅限默认 `interval` 模式的分钟窗口粒度过滤，大小写不敏感并归一为 `<N>Min`（仅正分钟数，如 `10Min`/`15min`/`30Min`）。`--interval_type Hot`（任意大小写）参数层报错并提示改用 `--alert_kind hot`；与 `--alert_kind hot` 同传同样报错（均 0 DB 调用）。
  - `interval_volume` 语义：`interval` 行 = 告警窗口成交量；`hot` 行 = 合约当日累计 `Overall Volume`。
- **过滤与排序参数**（全部可选，均下推至 SQL `WHERE` / `ORDER BY`，不会在 `LIMIT` 后漏单）：
  - `--symbol`：底层标的代码（如 `TSLA`；纯字符串校验）。
  - `--option_type`：`call` 或 `put`（亦兼容 `C` / `P`，大小写不敏感；输出统一为 `"call"` / `"put"`）。
  - `--side`：`Bid`（卖方主动砸买盘）或 `Ask`（买方主动扫卖盘），大小写不敏感。
  - `--sentiment`：`bullish`（`Call@Ask` 或 `Put@Bid`）或 `bearish`（`Call@Bid` 或 `Put@Ask`），大小写不敏感。
  - `--expiration`：精确合约到期日 `YYYY-MM-DD`。
  - `--dte_min` / `--dte_max`：**异动成交当刻**的剩余到期天数范围（区别于 `--expiration`）。
  - `--min_premium`：最小权利金总额（USD，`>= 0`）；`--min_vol_oi`：最小成交量/持仓量比（`>= 0`）。
  - `--max_multileg_percent`：最大多腿成交占比，**`0.0..1.0` 小数比例**（如 `0.1` 表示 `<= 10%`，过滤价差/展期多腿单；误传 `10` 参数层直接报错）。
  - `--sort_by`：`timestamp`（默认最新）| `premium`（最大金额）| `vol_oi`；`--sort_dir`：`desc`（默认）| `asc`；`--limit`：`1..1000`（默认 `50`）。
- **返回列与联动**：包含 `underlying_symbol`、`contract_symbol`（无空格标准 OCC 如 `TSLA260516C00300000`，**可直接喂给 `convexvalue.options.{historical,open_close}` 查该合约 K 线**）、`trade_timestamp`（UTC）、`expiration`、`strike`、`option_type`（`call`|`put`）、`side`（`Bid`|`Ask`）、`sentiment`、`average_price`、`total_value`、`dte`、`interval_volume`、`open_interest`、`vol_oi`、`otm_percent`（小数比例）、`bid_percent`/`ask_percent`（`0..100` 整数）、`multileg_percent`（小数比例）、`alert_kind`（`interval` 行另带 `interval_type` 如 `"5Min"`；`hot` 行无 `interval_type`）、`source="optionsflow"`。空结果返回 `results=[]`（`ok=true`）。

```bash
# 查全市场单腿多头大额异动（权利金 >= $250k，多腿占比 <= 10%，按金额降序；默认仅 5Min/10Min 等 Interval 告警，不含 Hot）
openbb derivatives.options.unusual --provider optionsflow --sentiment bullish --min_premium 250000 --max_multileg_percent 0.1 --sort_by premium --limit 20

# 查 TSLA 近端（<= 30 DTE）看涨异动
openbb derivatives.options.unusual --provider optionsflow --symbol TSLA --option_type call --dte_max 30

# 只看 Hot Contract 告警（行内无 interval_type 字段）
openbb derivatives.options.unusual --provider optionsflow --alert_kind hot

# 只看 5 分钟窗口告警
openbb derivatives.options.unusual --provider optionsflow --interval_type 5Min
```

## 4. Python SDK 写法

SDK 原生接受 `list[dict]` / `list[str]`（无需拼 JSON 字符串）：

```python
from openbb import obb

# 合约历史 K 线与单日行情（参数名为 symbol，传完整合约代码）
opt_bars = obb.convexvalue.options.historical(symbol="O:SPY260918C00600000", start_date="2026-06-15", end_date="2026-07-02")
opt_day = obb.convexvalue.options.open_close(symbol="O:SPY260918C00600000", date="2026-09-02")

# 合约筛选（POST 路由，不声明 provider；原生 list）
screened = obb.convexvalue.options.screen(
    underlying_symbol="SPY",
    min_open_interest=1000,
    extra_filters=[{"field": "delta", "op": "gte", "value": 0.3}],
    columns=["ticker", "delta", "open_interest"],
)

# 只读 SQL（可直接写含逗号 , 与分号 ; 的完整 SQL）
sql_res = obb.convexvalue.options.query(
    sql="SELECT underlying_ticker, SUM(open_interest) AS total_oi FROM options_snapshots GROUP BY 1 LIMIT 5"
)

# 期权链两家与期权异常大单
sw_chain = obb.derivatives.options.chains(symbol="AAPL", provider="schwab", dte=45, strike_count=20)
cv_chain = obb.derivatives.options.chains(symbol="SPY", provider="convexvalue")
unusual_flow = obb.derivatives.options.unusual(
    provider="optionsflow",
    symbol="TSLA",
    sentiment="bullish",
    min_premium=100000,
    max_multileg_percent=0.1,
    sort_by="premium",
)
hot_flow = obb.derivatives.options.unusual(provider="optionsflow", alert_kind="hot")  # Hot Contract 告警
```

## 5. 读结果护栏

### `OptionsChainsData`（`obb.derivatives.options.chains`）

`res.results` 不是 `list[Data]`，而是官方列式 `OptionsChainsData` 对象：

```python
res = obb.derivatives.options.chains(symbol="SPY", provider="convexvalue", dte_max=45, strike_count=10)
meta = res.extra.get("results_metadata", {})

# 方式一：to_df() 返回标准与扩展列（空链时安全返回空 DataFrame）
df_core = res.to_df()

# 方式二：非空时用官方属性读取含衍生列的 DataFrame 及快捷字段
# 判 "returned"（过滤后行数）而非 contract_count（上游原始总数）：切片把链滤空时二者不同。
if meta.get("returned", 0) > 0:
    chain = res.results
    df_full = chain.dataframe   # 含 dte 等衍生列
    expirations = chain.expirations
    strikes = chain.strikes
    has_iv, has_greeks = chain.has_iv, chain.has_greeks
```

> **空链护栏（`openbb-core 2.0.1`）**：上游返回 0 条合约时，`res.to_df()` 安全返回空 `DataFrame`；但直接访问 `res.results.dataframe` 会抛 `OpenBBError`（提示缺少 `underlying_price`），`repr(res.results)` 会抛 `AttributeError`。访问 `res.results.dataframe` 前务必先判 `returned > 0`（切片过滤后的实际行数；切片把链滤空时 `contract_count` 仍为上游原始总数），或统一用 `res.to_df()`。

### 单行 `options.query`（动态列模型）

> **单行动态模型护栏（`openbb-core 2.0.1`）**：`obb.convexvalue.options.query` 返回动态列模型；查询结果**恰好 1 行**（如 `SELECT count(*) AS n ...`）时，`res.to_df()` 和 `res.to_dict()` 会触发标量 DataFrame 构造报错（`ValueError: If using all scalar values, you must pass an index`）。统一用模型导出写法：

```python
import pandas as pd

rows = [row.model_dump() for row in sql_res.results]
df = pd.DataFrame(rows)
```
