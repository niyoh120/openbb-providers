# 新闻与日历（news.*、equity.calendar.earnings、economy.calendar）

新闻摘要逐条附发布时间、发布媒体和原文链接；多源任务分别呈现已取得结果与各来源状态（失败注明原因），同一命令 `news.company`/`news.world` 只换 `--provider` 逐家查询。

## 1. 四家新闻源对照

| 来源 | 覆盖市场与通道 | 分页与日期语义 | 文本与媒体字段 |
| --- | --- | --- | --- |
| `convexvalue` | 美股 `news.company`（`--press_release true` 查新闻稿，省略 `symbol` 查市场最新页）；`news.world`（`--topic`: `general`/`fmp_articles`/`press_releases`/`stocks`/`forex`/`crypto`；`forex`/`crypto`/`stocks`/`press_releases` 支持 `--symbol` 查带日期交易对/标的流，`general`/`fmp_articles` 拒绝 `symbol`） | 上游页码 `page`（`0–100`）+ `limit`（`1–250`，默认 `100`）；带 `symbol` 时透传 `start_date`/`end_date`；省略日期保持 `None`（官方 WorldNews 默认近两周窗口在此被覆盖，不会自动填充），市场最新页与 `fmp_articles` 不传日期也不告警，显式传日期时这两类无日期端点按官方 openbb_fmp 文案告警并继续 | 常规通道返回 `excerpt`（`body` 为 `None`）+ `images`；`topic=fmp_articles` 返回完整正文 `body`（`excerpt` 为 `None`）+ 独立 `author` + `images`；交易对标签以每篇文章返回的 `symbols` 为准 |
| `finnhub` | 仅美股 `news.company`（必填 `symbol`）、`news.world`（近约 100 条快照） | 偏移量 `offset`（`0–500`）+ `limit`（`1–500`，默认 `100`）；`news.company` 省略日期默认近 7 个 UTC 自然日；`news.world` 仅在快照内按日期筛选 | `excerpt` 摘要 + `images` 头图；`body` 恒为 `None`，`author` 复用 `publisher` |
| `futunn` | A 股 / 港股 `news.company`（必填 `symbol`，关键词检索；关键词命中只说明文章出现在搜索结果里）、`news.world`（中文快讯快照，最多 200 条） | 偏移量 `offset`（`0–500`）+ `limit`（`1–500`，默认 `100`）；快讯日期在快照内筛选；部分通道失败时在 `results_metadata.coverage` 标明缺口（`status=partial` + `gaps`） | 中文 `excerpt`/`body` + 独立 `author`，**无 `images`**；免密钥 |
| `hithink` | A 股个股分时新闻 `news.company`（必填单只 A 股 `symbol`，如 `300033.SZ`）、6 栏目快讯 `news.world`（`tag_id`: `21103` A股 / `34843` 公告 / `33775` 期货 / `21111` 异动 / `21105` 港股 / `21107` 美股，默认 `21103`）及 `hithink.news.*` 公告解读/专题 | `news.company` 传字符串游标 `offset`（首屏 `"first"`，后续回传 `results_metadata.offset`；传整数参数层拒绝）；`news.world` 传数字串 `seq`（首屏 `"0"`，后续回传 `results_metadata.next_seq`） | 中文 `excerpt`、`images`、`author`/`publisher` |

## 2. 翻页机制速查

**ConvexValue 按上游页码**：`page` 从 `0` 起、最大 `100`；`limit` 每页条数 `1–250`（默认 `100`）。每次读取指定一页，结果按发布时间倒序。查看 EURUSD 前两页保持交易对与每页条数不变、只递增页码；`result.extra.results_metadata.returned` 是**本页**条数，报告时写明读了哪几页。

```bash
openbb news.world --provider convexvalue --topic forex --symbol EURUSD --page 0 --limit 20
openbb news.world --provider convexvalue --topic forex --symbol EURUSD --page 1 --limit 20
```

**Finnhub / 富途按结果偏移量**：`offset` 是跳过条数（`0–500`，默认 `0`），`limit` 本次条数（`1–500`，默认 `100`）。每页 20 条时第二页用 `--offset 20 --limit 20`；查看 `result.extra.results_metadata.page.has_more` 决定是否继续。

```bash
openbb news.company --provider finnhub --symbol AAPL --limit 10
openbb news.company --provider futunn --symbol 00700.HK --limit 10
```

**hithink 字符串游标**：`news.company --offset`（`"first"` → 回传值）、`news.world --seq`（`"0"` → 回传值）；游标必须是字符串。纯数字游标在 CLI 需嵌套引号：`--seq '"0"'`（shell 会剥掉一层引号，`--seq="0"` 同样传入 int 被参数层拒绝），或改用 `--batch` JSON / SDK 直传字符串。

## 3. ConvexValue 日期语义细节

带标的的查询把用户给出的日期原样传给上游。市场最新页与 `topic=fmp_articles` 按最新内容返回：省略日期时不发送任何日期字段（保持 `None`，不自动填近两周窗口，也不告警）；显式传入日期时这两类无日期端点按官方 openbb_fmp 文案告警并继续。

```python
pr = obb.news.company(symbol="AAPL", press_release=True, page=0, limit=20, provider="convexvalue")
fx = obb.news.world(topic="forex", symbol="EURUSD", page=0, limit=20, provider="convexvalue")
cr = obb.news.world(topic="crypto", symbol="BTCUSD", page=0, limit=20, provider="convexvalue")
ar = obb.news.world(topic="fmp_articles", page=0, limit=20, provider="convexvalue")

# 其余三家（同一命令，只换 provider）
co_news = obb.news.company(symbol="AAPL", provider="finnhub", limit=10)
gen_news = obb.news.world(provider="futunn", limit=10)
```

## 4. 财报日历与财经日历

| 任务 | 路由与要点 |
| --- | --- |
| 美股财报日历 | `equity.calendar.earnings --provider convexvalue`（可选 `symbol`、`limit`） |
| 美/港/A 股财报日历 | `equity.calendar.earnings --provider futunn`（`market`: `us`/`hk`（默认）/`cn`，`limit` 默认 200、至多 1000） |
| 全球财经日历 | `economy.calendar --provider futunn`（`country`: `US`/`CN`/`HK`…，`limit` 默认 500、至多 2000） |
| 全球财经日历（含影响力） | `economy.calendar --provider convexvalue`（可选 `country`/`impact`/`limit`） |
| akshare 宏观指标（非日历） | `economy.available_indicators`、`economy.cpi --country china --transform yoy`、`economy.gdp.nominal --country china`、`economy.indicators --symbol CN_LPR_1Y` |

futunn 两个日历均带 `results_metadata` 中的 coverage 块：某地区链路失败计为缺口（`status=partial` + `gaps`），完全不返回则整体报错。

## 5. 引用与多源呈现规则

- 每条新闻摘要附：发布时间、发布媒体、原文链接；同时查两家的 AAPL 报道时分别列出 Finnhub 与 ConvexValue 结果（同一命令只换 `--provider`），注明 ConvexValue 查询的页码。
- `ok=false` 时说明哪家失败及原因；futunn 部分结果用 `coverage` 列出缺口；多源任务分别呈现各来源状态。
