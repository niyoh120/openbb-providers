# 验收记录（可复现）

本文件记录 `scripts/acceptance.py` 的运行结果。每次跑完覆盖写入 `out/acceptance.json`
（机器可读，含每条检查的上游请求 path 与退出码）。复现命令与逐阶段说明见
[运行方式](#运行方式)一节。

> **状态（2026-12-10，对齐 OpenBB 官方凭据机制 + `mise.toml` 后）**：`mise run acceptance`
> （`uv run --no-sync python scripts/acceptance.py`）**200 项全绿，0 失败**（新增
> `credentials/user-settings-json`、`credentials/openbb-dotenv`、`credentials/precedence`
> 3 项官方凭据加载与优先级实跑检查；八包离线单测 **853 项全绿**；`ruff@0.17.6 check` 与
> `format --check` 136 文件全净）。产物哈希与各项覆盖见下文。

## 最近一次运行（2026-12-10，对齐 OpenBB 官方凭据机制）

被测产物（SHA256，正式 `dist/` 八只 wheel + constraints；五家需凭据 provider 按官方
`Provider(credentials=...)` 重建，`openbb_akshare` / `openbb_futunn` / `openbb_market_routers`
与 `constraints.txt` 逐字节不变）：

| wheel | SHA256 |
| --- | --- |
| `openbb_akshare-0.1.0-py3-none-any.whl` | `591683ddbe059fd1cc619539b5064bcea888a023c846a4a84375cc19d0fbcaec` |
| `openbb_convexvalue-0.1.0-py3-none-any.whl` | `56704dcaeb3c2de9aa5dd6f0c7c0dbf98fa1a085806a0d8e79b71cfebbdb92be` |
| `openbb_finnhub-0.1.0-py3-none-any.whl` | `778bee02235139e4ec158514b1c60f28c9c72fd477d26219c9480e3f961669d7` |
| `openbb_futunn-0.1.0-py3-none-any.whl` | `2cf0c518e70096df64439c8fd1e5ccf82f531f29683cbfad8738c0d0465da647` |
| `openbb_market_routers-0.1.0-py3-none-any.whl` | `a29e117d05c238971d3768f83215137c8c10771fe9587f0bdc2c69f2a1c98075` |
| `openbb_schwab-0.1.0-py3-none-any.whl` | `1767a3a3b22305f557190efe629f9f0355a157e32185565d2c1b33f7527a84c7` |
| `openbb_tdx-0.1.0-py3-none-any.whl` | `af3b2baef3e89dd3f846fec7d566becf0d5c0e27375464c3906bf5d290252dec` |
| `openbb_tickflow-0.1.0-py3-none-any.whl` | `cac1536677e7c6342ba6d0091595ffba4c28f413213def08c6fa3e9a9e1ab43e` |
| `constraints.txt` | `76fc8a328425a0d6fb06a78a95399df7e4ec52c9d2b9184c01610412014891eb` |

结果：**200 项检查全部通过（0 失败）**，按阶段分布：

| 阶段 | 项数 | 覆盖 |
| --- | --- | --- |
| `stage-user-install` | 32 | Python 3.11/3.12/3.13 真实 resolver 安装（numpy 2.4.6/2.5.5/2.5.5、`uv pip check` 干净、73 包冻结、无 editable、marker 剥离 numpy 反例无解、loopback `equity.quote --provider tdx` 查询）+ solo TDX（兄弟 provider 被拒、`options.chains` 未注册） |
| `stage-install-alone` | 49 | 七家逐家单装：自家共享命令答对自家 wire（1 次请求）；全部 42 组兄弟组合被拒且 0 次上游请求 |
| `stage-all-together` | 105 | 22 条单次（全显式 `--provider`）、4 组同命令换 `--provider` 切换上游、未装 provider 值请求前被拒、OptionsChains 官方形状（两家）、CV 独有 4+4 命令、分页/日期透传、空值/429/503、payload-guard 8 项、numeric-strict 11 项（6 项既有 + 5 项终审单格故障）、脱敏、行级 source、无 CV 股价命令、官方凭据加载与优先级 3 项（`user_settings.json` / `~/.openbb_platform/.env` / 优先级） |
| `stage-batch-local` | 1 | 9 条 mixed batch（params 带 provider；1 条 429 失败项） |
| `stage-server` | 4 | openapi `POST /api/v1/convexvalue/options/screen`、POST 单次、4 条 mixed batch |

### 终审 P1 返工的 CLI 回归（共 5 项，全部通过）

独立终审（0d72ad9c 与 430dbd89）复现非有限数值单元格泄漏裸 `NaN`/`Infinity` 或裸抛
`OverflowError`/`ValueError`/pydantic 回显（含 CV 期权链 `strike_row[0]` 透传）。
修复后（各 provider 包在数值接收边界加有限性校验，CV `chain.py` 的 `strike` 走
`_required_float`），验收共 5 条单格故障检查，沿用既有 mock 与严格原始 stdout 校验
（`parse_constant` 拒绝非法 JSON 常量）：

| 检查 | 单格故障（其余字段/合约标识保持健康形状） | 固定来源错误（CLI 外层包装除外） | 上游请求 |
| --- | --- | --- | --- |
| `numeric-strict/schwab-chains` | Schwab 链仅 `bid="NaN"` | `Schwab option chain returned a non-numeric value` | 恰 1 次 `/api/v1/options/chains` |
| `numeric-strict/schwab-historical` | Schwab 历史仅 `open="NaN"`（时间戳合法） | `Schwab price history returned a non-numeric value` | 恰 1 次 `/api/v1/equity/price/historical` |
| `numeric-strict/tdx-historical` | TDX 历史仅 `close="1e999"` | `TDX returned a non-numeric value` | 恰 1 次 `/api/v1/klines` |
| `numeric-strict/cv-chains` | CV 链仅 `bid="NaN"` | `ConvexValue option chain returned a non-numeric value` | 恰 1 次 `/api/data/chains` |
| `numeric-strict/cv-chains-strike` | CV 链仅 `strike="NaN"` | `ConvexValue option chain returned a non-numeric value` | 恰 1 次 `/api/data/chains` |

修前/修后区分：修前 wheel 实测（同一 mock 夹具）五条全部 `ok=true` 且 stdout 含裸
`NaN`/`Infinity` 常量（schwab/cv chains 的 bid、cv chains 的 strike、schwab
historical 的 open、tdx 的 close），或裸抛 `OverflowError`/pydantic 回显（多形状
载荷）；终审证据见独立报告。修后五条全部 `ok=false`、固定文案、严格解析干净、恰一次
选定来源请求。正常对照（真实 0、数值字符串含 `"600.5"`、既有合法缺值、空链 `[]`）由
既有检查覆盖（`numeric-strict/*-finite`、`empty/*`、`options-chains/*-shape`），语义
保持：真实零是数据、null 缺值、数值字符串可解析。其余数值形状（`"Infinity"`/
`"-Infinity"`/`1e999`/超范围大整数/坏串/`None`/`True`）由各包参数化单测覆盖
（schwab +4、cv +12、tdx/akshare 各自新增）。断言对异常类型的检查按 ` -> ` 分段精确
匹配（修中曾用 `"ValueError" in message` 子串过滤，被正确类型名 `ConvexValueError`
误命中为假阳性，复审员 430dbd89 指出后已更正并复跑）。

要点复验（全部通过）：

- 同一命令换 `--provider` 命中不同上游：`equity.quote` tdx↔tickflow（`/api/v1/quotes` ↔
  `/v1/quotes`）、`equity.historical` tdx↔schwab、`options.chains` schwab↔convexvalue
  （`/api/v1/options/chains` ↔ `/api/data/chains`）、`news.company` finnhub↔convexvalue
  （`/api/v1/company-news` ↔ `/api/data/fmp/stable/news/stock`），provider 戳逐次对应。
- OptionsChains 官方形状两家齐全（underlying_symbol/contract_symbol/strike/option_type/
  expiration/open_interest/volume/bid/ask 全在），空链 `[]` 成功；`bid=0`/`bid=null`
  同页共存（真实零与缺值区分）。
- CV 新闻通道（2026-12-10 后续整合：原 4 条 `convexvalue.news.*` 专属命令已并入官方共享路由
  `news.company`（`--press_release true` 即原 press_releases）与 `news.world`（`--topic`
  forex/crypto/stocks/press_releases/general/fmp_articles，即原 forex/crypto/articles/general），
  wire 命中端点不变）。当时的 4 条专属命令无 `--feed` 参数、各命中
  `/api/data/fmp/stable/news/{press-releases,forex,crypto}` 与 `/api/data/fmp/stable/fmp-articles`。
  `news.world --provider finnhub` 带 `--symbol` 时按官方语义警告
  `Parameter 'symbol' is not supported by finnhub. Available for: convexvalue.` 并继续（exit 0）；
  Finnhub 的真实参数拒绝由 `news.company`（非美股代码、空白串，请求前失败 0 上游请求）覆盖。
- 单装隔离：42 组兄弟组合全部 `ok=false` 且 0 次上游请求（共享命令下是 provider
  Literal 校验、无支持者命令下是 Command not found）。

包内单测（本批非 editable wheel + 各包 `tests/`；历史记录，当前以最近一次运行为准）：

| 包 | 项数 |
| --- | --- |
| openbb-market-routers（已移除的历史基础包，仅存档） | 10 |
| openbb-akshare | 95 |
| openbb-convexvalue | 171 |
| openbb-finnhub | 95 |
| openbb-futunn | 59 |
| openbb-schwab | 98 |
| openbb-tdx | 181 |
| openbb-tickflow | 139 |
| **合计** | **848** |

独立终验（复审员 430dbd89）针对性复验**通过**：9/9 哈希与 60/60 `.py` 字节一致、新 CV wheel 非 editable 单测 171/171、官方 CLI `options.chains --provider convexvalue` 12/12（8 种异常 `strike` 全返固定 `ConvexValueError` + 4 项正常/空链对照）、`ruff@0.17.6` check/format 与本文件计数一致（证据目录 `/dev/shm/openbb-r2.23ZOuekU/`）。

ruff 0.17.6（constraints 钉住版本）两条命令均实际执行：
`ruff check packages/ scripts/` → All checks passed；`ruff format --check packages/
scripts/` → 136 files already formatted。

### 上一轮记录（数值返工前，192 项；以及 CV `strike` 收口前，196 项）

- 2026-12-10 CV `strike` 收口前批次（`openbb_convexvalue` `829f5513…`，其余 7 只 wheel
  与本批一致）：196 项全绿，单测合计 839，复审员 430dbd89 独立实跑定位 CV 链
  `strike_row[0]` 透传阻断，本批（197 项 / 单测 848）已收口取代。
- 2026-12-10 更早一批（数值返工前，akshare `b66fd40c…`、convexvalue `4966c44c…`、
  finnhub `16f0807f…`、futunn `4842cb2a…`、schwab `ef9561e1…`、tdx `1f4aca3b…`）：
  192 项全绿（0 失败），单测合计 829。

## 运行方式

```bash
uv run python scripts/acceptance.py
```

脚本自身会：

0. **stage-user-install（真实用户安装）**：在 `out/user-install/` 下为 Python 3.11/3.12/3.13
   各建全新 uv venv（隔离 HOME、无 PYTHONPATH），逐字执行 README 的仓库外安装命令
   `uv pip install --constraint constraints.txt openbb-cli==2.0.1 dist/openbb_*.whl`
   （真实 resolver，无 `--no-deps`）；先断言 marker 剥离的 numpy 双 pin 反例无解（修复前
   故障模式），再真实安装、`openbb-build`、`uv pip check`、冻结清单（CLI/Core/六个 CLI
   传递依赖、官方 V5 路由基础包（`openbb-equity`/`openbb-derivatives`/`openbb-news`/
   `openbb-economy`/`openbb-fixedincome`/`openbb-etf`/`openbb-index`，历史批次曾用仓库内
   `openbb-market-routers`，后续整合后为官方路由包）、八包、numpy 按 Python 分支
   2.4.6/2.5.5、无 editable），最后经 loopback 假上游跑一条真实查询
   （`equity.quote --provider tdx`）；另验证单装 openbb-tdx（含共享基础包）时：兄弟来源的
   `--provider` 值被拒绝、`options.chains` 命令整体未注册。uv cache 跨运行复用，
   不出网到非镜像；
1. 用 `uv venv` + `openbb-cli==2.0.1` 建隔离的 `out/venv`（仅官方 OpenBB，不装仓库源码）；
2. 启动 `scripts/mock_upstream.py`（回环 mock，覆盖七家上游契约，请求逐条写入
   `out/wire.ndjson`）；
3. 每个 CLI 子进程都在 `scripts/sitecustomize.py` 审计钩子下运行：禁止读 `.env`、
   禁止写 probe 目录外、禁止非 loopback 出网；`akshare` SDK 被脚本化替身替换
   （`scripts/akshare_probe_fixture.py`）；富途两个公网常量被重写到 loopback；
4. 逐家单装（`uv pip uninstall` 其余包 → 装一只 wheel → `openbb-build` → 单条真实
   CLI 命令经假上游返回数据，`--provider` 显式点名；再对每个兄弟来源断言：请求被
   拒绝——共享命令下是 provider Literal 校验失败，独有命令下是 Command not found——且
   请求数为 0）；
5. 联装八包（`openbb-build` 一次），跑单次命令（全部显式 `--provider`；命令表为官方 OpenBB
   V5 路由包注册表，共 8 家 provider）：四家行情 quote/historical、两家期权链、CV 独有命令
   （options.{historical,open_close,query}）、CV 新闻走官方共享路由（convexvalue company/press_releases
   （`news.company --press_release true`）/forex/crypto/articles（`news.world --topic ...`）、
   finnhub company/general、futunn company/general）及 CV 机构持仓（`equity.ownership.major_holders`）
   与指数快照（`index.snapshots --symbol ^GSPC`），四组"同命令换
   `--provider` 切换上游"（quote tdx↔tickflow、historical tdx↔schwab、chains
   schwab↔convexvalue、company finnhub↔convexvalue）；安装范围外的 `--provider` 值在
   请求前被拒；OptionsChains 官方形状（underlying_symbol/contract_symbol/strike/
   option_type/expiration/open_interest/volume/bid/ask）两家都断言；空/null、429/503、
   参数错误（含 `news.world --provider finnhub --symbol` 的
   `Parameter 'symbol' is not supported by finnhub.` 官方警告语义）、非 str symbol 拒绝、无 CV 股价命令断言；此前轮次的回归继续成立：
   `cv-news/page-0/1`（page+limit 透传、单次请求、metadata 精确断言）、
   `cv-news/forex-pair-dated/passthrough`、`cv-news/mixed-pair-page`、
   `cv-news/general-latest`（`news.world --provider convexvalue` 走 latest 页）、
   `world-news/finnhub`（offset 分页 metadata）与 `world-news/futunn`（flash 快照、
   行级 source=futunn）、`schwab-historical/single-request`、`tdx/repeat-page`；
   8 项 `payload-guard/*`（正式 CLI：AKShare CN/HK 快照非表格一次调用固定报错、
   TickFlow 布尔时间戳拒绝/epoch 0 合法 bar/非数值不回显、CV daily 'n/a' 报错、
   CV screen rows 错型经 `--batch` POST route 报错）；6 项 `numeric-strict/*`
   （正式 CLI："NaN"/"±Infinity"/"1e999"/超范围大整数五形状固定报错 + 严格
   parse_constant 解析 + 有限值对照）。记录单次命令访问的上游路径。
   参数校验失败时检查请求数为 0，上游返回 429 等错误时检查实际请求及错误结果；
6. 本地 mixed batch（NDJSON stdin，9 条，含 1 条 429 失败项；`symbol` 一律 JSON 字符串，
   `provider` 一律小写来源名）；
7. `--server` 模式：起官方 `openbb_core.api.rest_api:app`（uvicorn，同一沙箱 env），
   断言 openapi 里 `POST /api/v1/convexvalue/options/screen`，跑 POST 单次 +
   4 条 mixed batch（screen/news/quote/chain）。

验收运行时的隔离：整套验收需写 `out/`、建 venv 与下载 uv 托管解释器，机器根盘紧张时
把输出树指到 tmpfs（环境变量 `OPENBB_ACCEPTANCE_OUT=<目录>`，目录需可写；缺省为仓库内
`out/`）。本轮即以 `/dev/shm` 下的独立目录运行，结论与仓库内布局一致。

## 符号与 batch 写法（验收使用、也是对用户的契约）

- `--symbol` 一律带市场后缀的字符串：`600519.XSHG`、`00700.HK`、`AAPL`。
- `--provider` 一律小写来源名：`akshare`/`tickflow`/`tdx`/`schwab`/`convexvalue`/
  `finnhub`/`futunn`。
- 官方 CLI 会把纯数字参数解析成整数；symbol 字段是纯 str 契约，裸整数（`--symbol 600519`、
  `--symbol 700`）在参数层报 "Input should be a valid string"，上游请求数为 0。
- batch 的 `params` 里 provider/symbol 同样是 JSON 值：
  `{"provider": "tdx", "symbol": "600519.XSHG"}`；数字字面量 `600519` 会被类型校验拒绝
  （PARAMETER_ERROR，0 次上游请求）；布尔 `symbol` 同样被拒。

## 共享路由与单装隔离

- 共享命令直接由官方 OpenBB V5 路由包（`openbb-equity`、`openbb-derivatives`、`openbb-news`、
  `openbb-economy`、`openbb-fixedincome`、`openbb-etf`、`openbb-index`）声明，映射官方标准模型
  （EquityQuote/EquityHistorical/OptionsChains/CompanyNews/WorldNews 等）。各 provider 的
  fetcher_dict 用同一个模型名注册，Core 按 `--provider` 选择实现；8 家自建 provider 全装时
  `news.company` / `news.world` 接受 `convexvalue|finnhub|futunn|hithink`。
- 单装任何一家：共享命令仍可用，但 `--provider` 的可选值只剩已装来源；对未装来源的
  请求被 Literal 校验拒绝（0 次上游请求）。只由兄弟来源支持的命令（如单装 TDX 时的
  `options.chains`）在构建时被跳过，报 Command not found。
- 同一模型在不同来源间共享身份（键与类型一致），Core 合并 provider 时产生同一个
  对象类型；两家期权链都按官方 OptionsChains 形状输出。

## 复现边界

- 上游全部为模拟：没有真实账户、没有真实 .env、没有出网。
- 行情/期权的真实上游行为与字段以各 `packages/openbb-*/README.md` 的已验证说明为准；
  本验收证明的是"装 wheel → 官方 CLI → `--provider` 单源分发 → 结果与错误语义"的
  端到端契约。
- 富途公网常量重写只发生在 probe 进程（`PYTHONPATH` 注入的 sitecustomize），
  生产安装不受影响。
- akshare SDK 由 `scripts/akshare_probe_fixture.py` 脚本化替身提供（暴露 1.20.x 的
  `*_em` 名），验收不下载、不调用真实 SDK 网络接口。
