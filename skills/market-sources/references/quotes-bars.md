# 行情源：报价与历史 K 线（quotes & bars）

5 家行情源（`akshare`/`tickflow`/`tdx`/`schwab`/`hithink`）用 `equity.price.quote` 查快照；6 家（另加 `convexvalue`）都能用 `equity.price.historical` 查 K 线，只换 `--provider`。ETF 与指数 K 线另走 `etf.historical`/`index.price.historical`（`convexvalue`、`hithink`、`tdx`、`schwab` 四家支持，只换 `--provider`）。

## 1. 源能力对照表

| 来源 | 支持市场 | `interval` 粒度 | `adjustment` 复权 | 报价字段差异（quote） | K 线字段差异（historical） | 关键限制与特性 |
| --- | --- | --- | --- | --- | --- | --- |
| `tdx` | A 股、港股、美股、常见指数（`SPX/DJI/IXIC/NDX/HSI/HSCEI/HSTECH`） | `1m`、`5m`、`15m`、`30m`、`60m`、`1d`、`1w`、`1M` | `splits_and_dividends`（前复权，默认）、`unadjusted`（指数自动按原始点位 `none` 查询） | 基础字段：`symbol`、`name`、`last_price`、`open`、`high`、`low`、`prev_close`、`volume`、`change`、`change_percent`、`source`（**无盘口 `bid`/`ask`、无 52 周高低点**） | `date`、`open`、`high`、`low`、`close`、`volume`、**`amount`（成交额）**、`symbol`、`source` | 省略 `start_date` 按粒度回看（见下表）；不支持 `BRK.B` 等带点美股代码 |
| `tickflow` | 沪深、港股、美股 | **仅 `1d`**（不支持分钟/周/月线） | `splits_and_dividends`（比例前复权，默认）、`backward`（比例后复权）、`unadjusted` | 同 `tdx` 基础 11 字段（无盘口、无 52 周高低点） | 同 `tdx`，含 **`amount`** | 非 `1d` 粒度参数层直接报错；比例复权保持涨跌幅不变（与东方财富差值前复权绝对价略有差异） |
| `akshare` | 仅 A 股、港股 | `1m`、`5m`、`15m`、`30m`、`60m`、`1d`、`1w`、`1M` | `splits_and_dividends`（前复权 `qfq`，默认）、`backward`（后复权 `hfq`）、`unadjusted` | 同 `tdx` 基础 11 字段（无盘口、无 52 周高低点） | 同 `tdx`，含 **`amount`** | 免密钥；A 股代码前缀须与市场后缀匹配；上游规则排除沪市 `5`/`9` 开头品种；`1m` 走近 5 日分时接口（不复权） |
| `schwab` | 美股、常见美股指数 | `1m`、`5m`、`10m`、`15m`、`30m`、`1d`、`1w`、`1M`（**有 `10m`，无 `60m`**） | 仅 `splits_only`（拆股复权，默认；传其它值参数层报错） | 基础字段外**独有 `bid`、`bid_size`、`ask`、`ask_size`、`year_high`、`year_low`**，以及分时段字段 **`close`（最近常规收盘价）、`last_timestamp`/`regular_timestamp`、`market_status`（`regular`/`pre_market`/`after_hours`/`closed`）、`regular_change`/`regular_change_percent`、`extended_change`/`extended_change_percent`** | `date`、`open`、`high`、`low`、`close`、`volume`、`symbol`、`source`（**无 `amount`**） | 美股日期按纽约时间；盘后/盘前（约 03:30 ET `closePrice` 滚动前或除息日）`prev_close != close` 时 `change_percent` 保持上游原始口径并附 `OpenBBWarning`，看盘外涨跌取 `extended_change_percent`；分钟线 `--extended true` / `extended=True` 含盘前盘后；单次最多 40,000 根；另挂 `etf.historical`/`index.price.historical`；美股多类股代码自动映射 `BRK.B` → `BRK/B`，美股指数别名自动映射 `SPX`/`^GSPC` → `$SPX`、`NDX`/`^NDX` → `$NDX`、`DJI`/`^DJI` → `$DJI`、`COMPX`/`IXIC`/`^IXIC` → `$COMPX`、`RUT`/`^RUT` → `$RUT`、`VIX`/`^VIX` → `$VIX` |
| `hithink` | 仅 A 股（`.SH`/`.SZ`/`.BJ`；别名 `.SS`/`.XSHG`/`.XSHE` 自动归一） | `1d`、`1w`、`1M`（无分钟线） | `splits_and_dividends`（前复权 `forward`，默认）、`backward`（后复权）、`unadjusted`（`none`） | 基础字段 + `amount`，**支持多股逗号批量**；快照无中文名 `name`（需配合 `equity.search`） | `date`、`open`、`high`、`low`、`close`、`volume`、`amount`、`symbol`、`source` | 历史窗口最长 10 年（省略起止默认近 365 天）；免费档高并发偶发瞬时 `code=5003`，已内置 `(1s, 3s, 8s)` 退避重试 |
| `convexvalue` | 美股、美股 ETF、常见美股指数（`^GSPC` 等） | `1m`、`5m`、`15m`、`30m`、`1h`、`4h`、`1d` | `splits_only`（默认，FMP `full` 日线）、`splits_and_dividends`（分红复权日线）、`unadjusted`（盘中对应 `nonadjusted=true`） | **不支持 `equity.price.quote`**（仅 `equity.price.historical` / `etf.historical` / `index.price.historical`） | `date`、`open`、`high`、`low`、`close`、`volume`、`vwap`、`change`、`change_percent`（后三者仅日线 `full` 形态；复权日线与盘中为空）、`symbol`、`source`；指数额外支持 `vwap`/`change` 列 | 省略 `start_date` 按回看表；**分钟线时间戳为纽约本地 naive 时间**；上游单次有行数上限，窗口自动分段去重合并；支持 `AAPL,SPY` 逗号多标的 |

## 2. CLI 用法

`symbol` 必须是字符串：沪股 `600519.SH`、深股 `000001.SZ`、港股 `00700.HK`、美股 `AAPL`；沪深也支持 `.XSHG`/`.XSHE`。数字代码带市场后缀保留前导零，并避免 CLI 把纯数字解析成整数（纯整数参数层被拒）。批量调用同样传 JSON 字符串，例如 `{"provider":"tdx","symbol":"00700.HK"}`。

```bash
openbb equity.price.quote --provider tdx --symbol 600519.SH
openbb equity.price.historical --provider tdx --symbol 00700.HK --interval 30m --start_date 2026-02-09 --end_date 2026-02-10
openbb equity.price.historical --provider akshare --symbol 600519.SH --interval 1d --adjustment backward
openbb equity.price.historical --provider tickflow --symbol AAPL --interval 1d --adjustment unadjusted
openbb equity.price.historical --provider schwab --symbol AAPL --interval 10m --extended true
openbb equity.price.historical --provider convexvalue --symbol AAPL --interval 5m --start_date 2026-02-09 --end_date 2026-02-10
openbb etf.historical --provider schwab --symbol SPY --interval 1d
openbb etf.historical --provider convexvalue --symbol SPY --interval 1d
openbb index.price.historical --provider convexvalue --symbol ^GSPC --interval 1d
openbb index.price.historical --provider schwab --symbol ^NDX --interval 1d
```

`--start_date`/`--end_date` 指定起止交易日；`--adjustment` 控制复权：`tdx`/`tickflow`/`akshare` 默认前复权 `splits_and_dividends`，`akshare`/`tickflow` 另支持 `backward` 与 `unadjusted`，`tdx` 另支持 `unadjusted`，`schwab` 仅 `splits_only`，`convexvalue` 支持 `splits_only`（默认）/`splits_and_dividends`/`unadjusted`（分钟线不带复权概念、由 `nonadjusted` 开关映射）。`1m` 是一分钟、`1M` 是一个月（大小写敏感，不做别名扩展）。

**ConvexValue 时间语义**：分钟线时间戳是**纽约本地 naive 时间**（`YYYY-MM-DD HH:MM:SS`，无时区后缀，按上游契约原样返回）；省略 `start_date` 时按下表默认回看（基准日为显式 `end_date` 或纽约今天）。

### 默认回看窗口（省略 `--start_date` 时）

`tdx`/`tickflow`/`akshare`/`schwab`/`convexvalue` 五家统一；`hithink` 固定默认近 365 天、最长 10 年。五家 Fetcher 按 `interval` 从基准日（优先显式 `end_date`，否则交易所当地今天：A 股/港股上海时区、美股纽约时区）向前推算；显式传入 `start_date` 时完全按指定区间查询，不截断。此举避免一次拉多年全量历史触发上游限流。

| `interval` | `1m` | `5m` | `10m` / `15m` | `30m` | `60m` / `1h` | `4h` | `1d` | `1w` | `1M` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 默认回看自然日 | 5 天 | 10 天 | 15 天 | 30 天 | 60 天 | 90 天 | **90 天** | 365 天 | 1095 天 |

> `convexvalue` 分钟档位是 `1h`/`4h`（无 `60m`），对应 60/90 天；上游单次调用有行数上限，历史窗口按预算自动分段（最旧段优先、合并去重、按时间升序返回），调用方无需关心。

### Schwab 盘前/盘后报价口径与基准差异告警

`equity.price.quote --provider schwab` 保留上游原始 `prev_close`（`quote.closePrice`）和 `change`/`change_percent`（`netChange` / `netPercentChange / 100`），同时拆出常规盘与盘外字段：

- `close` / `regular_change` / `regular_change_percent` / `regular_timestamp`：最近常规交易时段收盘与涨跌（来自 `regular.regularMarketNetChange` / `regularMarketPercentChange / 100`）；
- `extended_change` / `extended_change_percent`：相对最近常规收盘价 `close` 的盘外涨跌（来自 `quote.postMarketChange` / `postMarketPercentChange / 100`）；
- `market_status`：`regular` / `pre_market` / `after_hours` / `closed`。

Schwab 约在美东 **03:30 ET** 才把 `quote.closePrice` 滚动到上一交易日常规收盘价（除息日亦会调整 `closePrice`）。在 16:00 ET 至 ~03:30 ET 的盘后/早盘前窗口（或除息日），若 `prev_close != close` 且 `change_percent` 与 `extended_change_percent` 不一致，命令会写入一条 `OpenBBWarning` 提醒基线差异：**盘外单时段涨跌应读 `extended_change_percent`，常规盘涨跌读 `regular_change_percent`**。

> 注：全部自建行情源（`schwab`/`tdx`/`tickflow`/`akshare`/`hithink`）的 `change_percent`（含 Schwab 的 `regular_change_percent`/`extended_change_percent`、`index.snapshots`、`tdx.futures.quote`）均已对齐 OpenBB 官方标准模型（`x-unit_measurement: "percent"`，`x-frontend_multiply: 100`），统一返回**归一化小数**（`0.0437` = `4.37%`），与 `cboe`/`nasdaq`/`convexvalue` 口径一致。

### 盘中未收盘 K 线告警（官方 `OBBject.warnings`）

当对应市场（A 股 09:30–11:30 / 13:00–15:00 北京时间、港股 09:30–12:00 / 13:00–16:00 北京时间、美股 09:30–16:00 美东时间，周一至周五）处于常规交易时段，且返回的最新一根 K 线日期等于交易所当地今天时，5 家自建历史 K 线源（`tdx`/`tickflow`/`akshare`/`schwab`/`convexvalue`；`hithink` 不产生该告警）会通过标准 `warnings.warn(..., OpenBBWarning)` 写入 `OBBject.warnings`（提示最后一根 K 线可能为盘中未收盘快照，OHLCV 尚未定稿）；盘外、周末、昨日 K 线及指数不会触发。

## 3. SDK 非显然写法

```python
from openbb import obb

# 常规调用与 CLI 参数一一对应
q = obb.equity.price.quote(symbol="600519.SH", provider="akshare")
bars = obb.equity.price.historical(
    symbol="00700.HK", interval="30m", adjustment="splits_and_dividends",
    start_date="2026-02-09", end_date="2026-02-10", provider="tdx",
)
# convexvalue 支持逗号多标的（SDK 也可传单元素字符串）
us_bars = obb.equity.price.historical(symbol="AAPL,SPY", interval="1d", provider="convexvalue")
# index.snapshots 的 symbol 在 convexvalue 下允许多标的，SDK 用 list 写法
idx_snap_cv = obb.index.snapshots(symbol=["^GSPC", "^NDX"], provider="convexvalue")
# 标的检索（search: akshare|convexvalue|hithink|tdx|tickflow）
found = obb.equity.search(query="600519", is_symbol=True, provider="tdx")
```

## 4. 期货报价与 K 线

- `derivatives.futures.historical` 接受 `akshare|hithink|tdx`；仅 `hithink` 的 `symbol` 直接用上游合约代码（如 `IC2612.CFE`），`akshare` 与 `tdx` 同为纯品种 `<品种>.<交易所>` + 可选 `expiration` 形态（如 `IF.CFFEX` + `--expiration 2026-12`，传 `IC2612.CFE` 会报错），详见下条（另有 `derivatives.futures.instruments --provider hithink` 查品种目录）。
- `tdx` 期货专属路由：`tdx.futures.quote`（合约报价）与 `tdx.futures.search`（标的检索，只接受 `query` 与 `is_symbol`，无 `market` 参数）。`tdx.futures.quote` 与 `derivatives.futures.historical --provider tdx` 的 `symbol` 只接受**纯品种 `<品种>.<交易所>`** 形态（如 `IF.CFFEX`、`rb.SHFE`、`GC.COMEX`、`AU.SGE`）：省略 `expiration` 查主连（`IFL0`/`RBL8`/`GC00W`），传 `--expiration YYYY-MM` 查指定交割月（`--expiration 2026-12` → `IF2612`）。`tdx.futures.search` 返回 `symbol`（纯品种）+ `expiration`（`None` 或 `YYYY-MM`）+ `code`（上游展示代码，仅供展示）——调用方必须把 `symbol`+`expiration` 回填进 quote/historical；直接把 `IF2612.CFFEX`/`IFL0.CFFEX` 当 `symbol` 传入会被适配器追加 `L0`/`L8` 拼成 `IF2612L0` 导致 `rows=0`。
- `tdx.futures.search` 支持 CFFEX 全部八品种：股指 `IF`/`IH`/`IC`/`IM`（沪深300/上证50/中证500/中证1000）与国债 `TS`/`TF`/`T`/`TL`（2/5/10/30年期国债），查中文（`沪深300`、`10年期国债`、`股指期货`、`二债`…）或品种码均返回 `.CFFEX` 主连（`IFL0` → `IF.CFFEX`，`expiration=None`）+ 活跃季度合约（股指当月/下月/下季/隔季、国债当季/下季/隔季，结算日后自动滚动，`expiration=YYYY-MM` 可直接回查报价/K线）。
- `tdx.futures.search` 同时支持国内商品期货标准中文名别名（按交易所+品种码索引）：如 `螺纹钢`/`螺纹`→RB.SHFE、`热轧卷板`/`热卷`→HC.SHFE、`铁矿石`→I.DCE、`工业硅`→SI.GFEX（不会串到 SI.COMEX 白银）、`碳酸锂`→LC.GFEX、`原油`→SC.SHFE、`黄金`→AU.SHFE 等；`--is_symbol true` 时按代码不区分大小写做**跨市场子串匹配**（8 个目录市场+CFFEX），结果按 `(exchange, code)` 字母序排序——因此 `--is_symbol true --query rb` 会先返回 `RB.NYMEX`（NYMEX 汽油）再返回 `RB.SHFE`（螺纹钢，`"NYMEX" < "SHFE"`）；要锁定交易所请带上后缀（`--is_symbol true --query rb.SHFE`）或改用中文名（`--query 螺纹钢`，不传 `is_symbol`）。

```python
tdx_fq = obb.tdx.futures.quote(symbol="IF.CFFEX")                     # 主连 IFL0
# 指定交割月：obb.tdx.futures.quote(symbol="IF.CFFEX", expiration="2026-12")  → IF2612
tdx_fs = obb.tdx.futures.search(query="沪深300")   # 主连 + 活跃季度合约，含 symbol/expiration/code
tdx_alias = obb.tdx.futures.search(query="热轧卷板")  # 中文别名 → HC.SHFE
# 回填 search 结果：quote(symbol=tdx_fs.symbol, expiration=tdx_fs.expiration)
# 反例：quote(symbol="IF2612.CFFEX") 或 "IFL0.CFFEX" → rows=0（切勿把 code 当 symbol 传）
```

```bash
openbb tdx.futures.quote --symbol rb.SHFE                          # 螺纹钢主连 RBL8
openbb tdx.futures.quote --symbol IF.CFFEX --expiration 2026-12    # IF2612
openbb tdx.futures.search --query rb.SHFE --is_symbol true         # 锁定 SHFE 螺纹钢
openbb derivatives.futures.historical --provider tdx --symbol IF.CFFEX --expiration 2026-12 --interval 1d
openbb derivatives.futures.historical --provider hithink --symbol IC2612.CFE --interval 1d  # hithink 直接用合约代码，对比 tdx 纯品种形态
```

### 境外股指期货（ES/NQ/YM/RTY）

唯一稳定路径是 **`schwab`**：报价与 K 线都走 `equity.price.quote` / `equity.price.historical --provider schwab`，symbol 用带前导斜杠的根代码（`/ES`、`/NQ`）。上游把根自动解析为当月主力合约并按解析后合约作为 payload 键（`/ES` → `/ESH27`、`/NQ` → `/NQH27`、`/YM` → `/YMH27`、`/RTY` → `/RTYH27`、`/GC` → `/GCG27`、`/CL` → `/CLG27`、`/6E` → `/6EH27`、`/NKD` → `/NKDH27`，2026-12-18 实测）；适配器取该唯一条目，返回行 `symbol` **保持根代码**，`contract_symbol` 携带解析后合约（根代码直接命中时为 null），`asset_type` 为上游 `assetMainType`（`FUTURE`）。期货上游 `netPercentChange` 为 null（52 周高低点亦 null），`change_percent` 由 `change / prev_close` 推导为归一化小数；`bid`/`ask`/`volume`/`last_price` 正常返回。quote 路由一次只收一个 symbol（OpenBB core 自动拆逗号列表）。

根 K 线（`equity.price.historical`）是**未复权主力拼接序列**，换月处可能出现跳空；要单一交割月请传具体合约（`/ESH27`）。已验证可查根：`/ES /NQ /YM /RTY /EMD /NKD /6E /6J /6B /6A /6C /6S /GC /SI /HG /PL /PA /CL /NG /RB /HO /ZB /ZN /ZF /ZT /UB /ZC /ZS /ZW /ZM /BTC`；返回 0 行：`/HSI /DX /KC /SB /CC /CT /OJ /VX`。interval 与默认回看窗口同美股（`1d` 默认回看 90 天）。

```bash
openbb equity.price.quote --provider schwab --symbol /ES
openbb equity.price.historical --provider schwab --symbol /ES --interval 1d
openbb equity.price.historical --provider schwab --symbol /ESH27 --interval 1d   # 单一交割月，避免换月跳空
```

```python
row = obb.equity.price.quote(symbol="/NQ", provider="schwab").results[0]
# row.symbol == "/NQ", row.contract_symbol == "/NQH27", row.asset_type == "FUTURE"
# row.change_percent 为 change / prev_close 推导小数
bars = obb.equity.price.historical(symbol="/ES", interval="1d", provider="schwab")
```

其它源不可用/受限：`tdx.futures.search` 无 ES/NQ（境外仅 `YM.CBOT`）；`yfinance` quote `ES=F` 返回 `open/high/low/prev_close/volume/bid/ask` 但缺 `last_price`/`change`/`change_percent`，`derivatives.futures.historical` 默认回看 1 年（与 interval 无关）须显式传 `start_date`（symbol 接受 `ES`/`ES=F` + 可选 `expiration YYYY-MM`）；`hithink`、`akshare`、`convexvalue` 均不覆盖境外股指期货。
