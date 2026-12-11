# 单源 OpenBB 扩展（七家）— 共享路由 + `--provider` 切换

面向官方 OpenBB Platform（openbb-core / openbb-cli **2.0.1**）的独立单源扩展集合。八个
workspace 成员、八只独立 wheel：七家数据源包（可逐家安装）加一个共享路由基础包
`openbb-market-routers`。装上后自动注册 provider（来源名小写：`akshare`、`tickflow`、
`tdx`、`schwab`、`convexvalue`、`finnhub`、`futunn`）。

命令走 OpenBB 官方共享路由：`equity.quote`、`equity.historical`、`options.chains`、
`news.company`、`news.general` 由本地基础包 `openbb-market-routers` 声明，绑定 OpenBB
官方标准模型（`EquityQuote`、`EquityHistorical`、`OptionsChains`、`CompanyNews`、
`WorldNews`）；每个 provider 包都依赖这个基础包，因此单装任何一家都能得到共享命令
（`--provider` 的可选值只包含已安装的来源）。provider 之间互不依赖，一家装上后其余来源
的 `--provider` 值会被拒绝；`options.chains` 只在装了 Schwab 或 ConvexValue 时出现。
ConvexValue 另有独有命令 `convexvalue.options.*` 与 `convexvalue.news.*`。任何查询都用
`--provider <来源>` 点名数据源；同一命令换 `--provider` 即换上游。没有公共分发器：官方
CLI + `openbb-build` 就是全部入口。

安装边界：`equity`/`options`/`news` 是官方 V5 也使用的命名空间。官方 V5 的路由扩展
（`openbb-equity`、`openbb-derivatives`、`openbb-news` 等）注册相同 entry-point 名，
同装时 core 的装载机制（entry points 按 `(name, value)` 排序、后装载者覆盖同名插槽）
决定哪个路由占住插槽——例如 `news.general` 让位给官方世界新闻，`news.company` 走官方
路由但仍能看到本项目 provider（可用 `--provider <来源>` 调用）。该覆盖机制由模拟同名
入口与 openbb-core 2.0.1 的装载行为验证（共享包 README 另对 PyPI openbb-news **2.0.0**
的解包源码与安装后行为做过单独实证）；本仓库验收环境安装的是本项目 wheel +
`openbb-cli==2.0.1`，未实测其它版本官方 2.x 路由扩展包的安装。推荐在干净环境安装
本项目 wheel 与 `openbb-cli==2.0.1`。详见 `packages/openbb-market-routers/README.md`。

## 包一览

| 包（wheel 同名） | provider | 覆盖的共享命令 | 专属命令 | 配置 |
|---|---|---|---|---|
| `packages/openbb-tickflow` | `tickflow` | `equity.quote`、`equity.historical` | — | `TICKFLOW_API_KEY`，可选 `TICKFLOW_BASE_URL` |
| `packages/openbb-tdx` | `tdx` | `equity.quote`、`equity.historical` | — | `TDX_API_BASE_URL`，可选 `TDX_API_KEY` |
| `packages/openbb-akshare` | `akshare` | `equity.quote`、`equity.historical` | — | 无凭据；`AKSHARE_ENABLED=0` 可关闭 |
| `packages/openbb-schwab` | `schwab` | `equity.quote`、`equity.historical`、`options.chains` | — | `SCHWAB_API_BASE_URL`，可选 `SCHWAB_API_KEY` |
| `packages/openbb-convexvalue` | `convexvalue` | `options.chains`、`news.company`、`news.general` | `convexvalue.options.{historical,open_close,screen,query}`、`convexvalue.news.{press_releases,forex,crypto,articles}` | `CONVEXVALUE_API_KEY`，可选 `CONVEXVALUE_API_BASE_URL` |
| `packages/openbb-finnhub` | `finnhub` | `news.company`、`news.general` | — | `FINNHUB_API_KEY`，可选 `FINNHUB_API_BASE_URL` |
| `packages/openbb-futunn` | `futunn` | `news.company`、`news.general` | — | 无凭据 |
| `packages/openbb-market-routers` | —（基础包，无 provider） | 承载上表全部共享命令 | — | 无凭据；由各 provider 包依赖带入 |

各包只声明自己用到的直接依赖。装 wheel 即得命令，无需本仓库源码、`PYTHONPATH` 或临时目录。

## 使用

从 GitHub 直接安装（推荐用 `uv`，自动按根 `pyproject.toml` 的 `[tool.uv.sources]` 从同一提交解析全部 workspace 成员，不会误装 PyPI 同名包）：

```bash
# 1. 全局安装全部七家数据源 + openbb / openbb-build CLI：
uv tool install git+https://github.com/niyoh120/openbb-providers
# 可选锁定三方依赖版本：
# uv tool install git+https://github.com/niyoh120/openbb-providers \
#   --constraints https://raw.githubusercontent.com/niyoh120/openbb-providers/main/constraints.txt
openbb-build                # 装完或重装后执行一次，生成命令注册表

# 2. 在外部 Python 项目中按需只装单个或多个数据源（uv 自动连带解析 openbb-market-routers）：
uv pip install openbb-cli==2.0.1 \
  "git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-tdx"
# 或在 uv 项目中：
# uv add "git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-tdx"
openbb-build
```

> 若使用标准 `pip`（非 `uv`），`pip` 不会读取 `[tool.uv.sources]`，因此必须显式同时指定 `openbb-market-routers` 与目标 provider 的 `#subdirectory=` 地址：
> `pip install openbb-cli==2.0.1 "openbb-market-routers @ git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-market-routers" "openbb-tdx @ git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-tdx"`，然后执行 `openbb-build`。

本地全局安装测试（推荐通过 `mise` 或直接用 `uv tool`，自动暴露 `openbb` 与 `openbb-build`）：

```bash
mise run tool-install       # 等价于下面两条 uv tool + openbb-build 命令，重装也用同一条
# 或直接执行：
uv tool install --reinstall . --constraints constraints.txt
openbb-build                # 装完或重装后执行一次，生成命令注册表
openbb equity.quote --provider tdx --symbol 600519.XSHG
```

卸载：`mise run tool-uninstall`（或 `uv tool uninstall openbb-providers`）；查看全部本地任务：`mise tasks ls`。
若只需按 wheel 安装部分数据源（以 `akshare` 为例）：

```bash
uv tool install openbb-cli==2.0.1 \
  --constraints constraints.txt \
  --with-executables-from openbb-core \
  --with dist/openbb_market_routers-0.1.0-py3-none-any.whl \
  --with dist/openbb_akshare-0.1.0-py3-none-any.whl
openbb-build
```

在仓库内用 workspace 环境运行：

```bash
uv sync --all-packages      # 同步 workspace 与锁定的依赖
uv run openbb-build         # 注册已安装的扩展（装/升级 wheel 之后执行一次）
uv run openbb equity.quote --provider tdx --symbol 600519.XSHG
```

换一家查同一命令，只改 `--provider`：

```bash
uv run openbb equity.quote --provider tickflow --symbol 600519.SH
uv run openbb news.general --provider finnhub
```

批量与 server 模式里，`provider` 写在 params 里（例如 batch NDJSON 一行
`{"id":"q","command":"equity.quote","params":{"provider":"tdx","symbol":"600519.XSHG"}}`）。

配置模板见 `config.example.env`（只含占位符）。凭据加载对齐 OpenBB 官方机制（`openbb-core 2.0.1` 优先级从高到低）：
- `~/.openbb_platform/user_settings.json` 的 `"credentials"` 非空字段（键名小写，与下表对应，如 `"finnhub_api_key"`、`"tdx_api_base_url"`、`"convexvalue_api_key"`）；
- 进程环境变量（当 `user_settings.json` 未设置或为空时生效，且优先于 `~/.openbb_platform/.env`）；
- `~/.openbb_platform/.env`（可将 `config.example.env` 复制到该路径填值，OpenBB 启动时自动加载）。
不会读取当前工作目录的 `./.env`。Python 要求 `>=3.11.5`（akshare 1.20.x 的下限）。

## 依赖锁与约束

`pyproject.toml` + `uv.lock` 是本仓库自己的 uv 工程（成员 `packages/*`），根项目统一声明
`openbb-cli==2.0.1` 与全部七家扩展；`uv sync --all-packages` 后 `uv run openbb-build` 即可
使用。`constraints.txt` 由 `uv export --frozen` 从这把锁生成（保留全部环境 marker，含
numpy 按 Python 版本分叉的两条 pin），可直接作为 `uv pip install --constraint` 输入，用于
仓库外按 wheel 安装（`uv pip install --constraint constraints.txt openbb-cli==2.0.1
dist/openbb_*.whl`）。

## 配置约定

| 来源 | 必需 | 可选 |
|---|---|---|
| TickFlow | `TICKFLOW_API_KEY`（缺失时该源报 disabled） | `TICKFLOW_BASE_URL` |
| TDX | `TDX_API_BASE_URL`（http(s) 根，指向 tdx-api 服务；空则源关闭） | `TDX_API_KEY`（X-API-Key） |
| AKShare | 无 | `AKSHARE_ENABLED=0/false/off` 关闭 |
| Schwab | `SCHWAB_API_BASE_URL`（已授权的 schwab-api 服务） | `SCHWAB_API_KEY` |
| ConvexValue | `CONVEXVALUE_API_KEY` | `CONVEXVALUE_API_BASE_URL` |
| Finnhub | `FINNHUB_API_KEY` | `FINNHUB_API_BASE_URL` |
| Futunn | 无（公开网页接口） | — |

## 参数取值（不做别名扩展）

- `interval` 只接受文档列出的字面值，大小写敏感（`1M` 月线 / `1m` 一分钟线）；传 `1h`、
  `60`、`d` 等别名会直接报参数错误。
- `adjustment`（复权方式，对齐 OpenBB 官方参数名并扩展 `backward` 后复权）：
  - `akshare` / `tickflow`：`splits_and_dividends`（前复权，默认；AKShare 映射 `qfq`，TickFlow 映射比例前复权 `forward`）、`backward`（后复权；AKShare `hfq`，TickFlow `backward`）、`unadjusted`（不复权）；
  - `tdx`：`splits_and_dividends`（前复权 `qfq`，默认）、`unadjusted`（`none`）；指数标的（`SPX`/`HSI` 等）无除权除息，发往 `tdx-api` 时自动使用 `none`；
  - `schwab`：仅接受 `splits_only`（默认，上游固定返回拆股复权）；传入不被所选来源支持的值会在参数层拒绝（0 次上游请求）。
- `--symbol` 是**字符串**，推荐始终带市场后缀：沪深 `600519.XSHG` / `000001.XSHE`、
  港股 `00700.HK`、美股 `AAPL`。官方 CLI 会把纯数字参数解析成整数（`600519` -> int），
  符号字段是纯 str 契约：裸整数在参数层被拒（"Input should be a valid string"），
  不会发出任何上游请求。CLI 文本参数与 batch JSON 里都写带后缀的字符串
  （batch 里 `{"symbol": "600519.XSHG"}`）。
- TDX 的分页按官方游标跟随模式：meta 的 `offset/limit/count/next_offset` 必须是
  真整数（bool 与浮点都被拒），按 `meta.complete`/`meta.next_offset` 翻页并设
  `KLINE_MAX_PAGES` 上限；未给 `start_date` 时默认取最新 700 根，分钟线覆盖到起始日
  当天早盘才停止翻页；合并后去重并按时间升序返回。
- AKShare 的 A 股市场由东方财富按代码前缀推导（`6` 开头沪市，其余深市），与后缀冲突的
  写法（如 `000001.SH`）在请求前拒绝，避免静默返回深市同名标的；空 K 线窗口返回 `[]`，
  行情快照请求失败（429/HTTP 错误）直接报错，只有代码不在快照表中时才回退到单票接口。

## 符号与粒度

- 沪深 `600519.XSHG` / `000001.XSHE`（`SH/SS/XSHG`、`SZ/XSHE` 后缀等价）；港股
  `00700.HK`（前导零保留）；美股 `AAPL`。示例一律用带市场后缀的完整写法。
- TickFlow 上游符号会转换（`600519.XSHG -> 600519.SH`、`AAPL -> AAPL.US`），K 线仅 `1d`，
  传 `5m` 等在参数校验层直接报错。
- TDX 覆盖股类（沪深 A 股、港股含 GEM、美股）与指数（SPX/DJI/IXIC/NDX/HSI/HSCEI/HSTECH）；
  带点美股代码（`BRK.B`）在请求前拒绝并提示改用无点写法。期货/SGE 在 TDX 的映射范围外，
  请求这类符号会明确报错。
- AKShare 走 1.20.x 的 `*_em` 接口套件（`stock_zh_a_spot_em`、`stock_zh_a_hist_em`、
  `stock_hk_spot_em`、`stock_hk_hist_em` 等）。
- Schwab 日线按 America/New_York 日期，分钟线为纽约本地时间；`--extended true` 含盘前盘后。
- 新闻日期一律 UTC 自然日闭区间。

## 结果与错误语义（七家一致）

- 每条记录带 `source`（来源小写名）；`result.provider` 为本次 `--provider` 的值。
- 上游"请求成功但无数据" → 空结果 `[]`、`ok=true`；Finnhub/Futunn 新闻的
  `extra.results_metadata` 给出 `page` 等结果计数。
- 上游 HTTP 错误、非法响应、无凭据 → `ok=false` 加脱敏错误（去 URL query、掩码密钥、
  不暴露异常链）；429/401/402 让该源在本次命令内停止，不换源。
- ConvexValue 独有命令的行级 `source` 固定为 `convexvalue`；`options.screen`/
  `options.query` 保留服务端原始列，顶层 `provider="convexvalue"` 标识来源。
- `convexvalue.news.*` 分页：官方 openbb_fmp 模式——`page` 0..100、`limit` 1..250
  （默认 100）原样透传，每次调用恰好 1 次上游请求，metadata 为
  `{feed, page, limit, returned}`；翻页靠增大 `--page` 重发命令。

## 测试与验收

仓库根目录提供 `mise.toml`（固定 Python 与 `uv`，不包含 `.env` 自动加载），常用开发与验证命令：

```bash
mise tasks ls                        # 查看全部任务
mise run build                       # 构建八只 wheel 到 dist/ 并导出 constraints.txt
mise run test                        # 逐包运行全部八个包的离线单测
mise run test-pkg openbb-akshare     # 运行单个包的离线单测
mise run lint                        # ruff 静态检查与格式检查
mise run check                       # uv lock --check + lint + 全部离线单测
mise run acceptance                  # 构建最新 wheel 并运行端到端验收（可用 OPENBB_ACCEPTANCE_OUT 指定输出目录）
```

也可不经 `mise` 直接调用 `uv`：

```bash
# 每包离线单测（模拟上游；沙箱禁网、禁 .env、禁出包目录写入）
for pkg in openbb-market-routers openbb-tdx openbb-tickflow openbb-akshare openbb-schwab openbb-convexvalue openbb-finnhub openbb-futunn; do
  (cd packages/$pkg && uv run pytest tests -q)
done

# 端到端验收：逐家单装 + 联装 + --provider 切换 + 单次/批量 + --server（POST）全链路
uv run python scripts/acceptance.py
```

端到端验收报告写入 `out/acceptance.json`；复现方式与一次通过记录见 `ACCEPTANCE.md`。

## 目录

```
├── mise.toml                    # 本地工具版本与安装/构建/测试/验收任务
├── pyproject.toml / uv.lock     # 独立 uv 工程与锁（workspace 成员 packages/*）
├── constraints.txt              # uv export 生成的安装约束（交付 wheel 时随发）
├── config.example.env           # 无密钥配置模板
├── ACCEPTANCE.md                # 验收复现说明与证据摘要
├── skills/market-sources/SKILL.md  # Agent Skill（OpenBB CLI 与 Python 库调用指南）
├── dist/                        # 构建产物（八只 wheel；git 忽略，需要交付时构建生成）
├── scripts/
│   ├── build_wheels.py          # 八只 wheel 构建（七家 provider + 共享路由基础包）
│   ├── acceptance.py            # 逐家单装 / 联装 / --provider 切换 / 批量 / --server 验收
│   ├── mock_upstream.py         # 七家上游的本地模拟（wire 记录）
│   ├── sitecustomize.py         # 验收沙箱（禁 .env、禁出网、~ 重定向）
│   └── akshare_probe_fixture.py # akshare SDK 脚本化替身
├── packages/openbb-market-routers/  # 共享路由基础包（equity/options/news 命名空间）
└── packages/openbb-*/           # 七个独立 provider 包（各自 pyproject + tests）
```
