# 单源 OpenBB 扩展（九家）— 官方 V5 路由 + `--provider` 切换

面向官方 OpenBB Platform（`openbb-core` / `openbb-cli` **2.0.1**）的独立单源扩展集合。九个
workspace 成员、九只独立 wheel（九家数据源包，彼此零内部依赖，均可单独安装）。装上后自动
注册 provider（来源名小写：`akshare`、`tickflow`、`tdx`、`schwab`、`convexvalue`、
`finnhub`、`futunn`、`hithink`、`optionsflow`）。

命令直接走 OpenBB 官方 V5 路由包（`openbb-equity>=2.0.0`、`openbb-derivatives>=2.0.0`、
`openbb-news>=2.0.0`、`openbb-economy>=2.0.0`、`openbb-fixedincome>=2.0.0`、`openbb-etf>=2.0.0`、
`openbb-index>=2.0.0`）：覆盖股类/ETF/指数/期货报价与历史 K 线、标的检索、美股期权链与期权异常大单、
美股与 A 股基本面/财务报表/一致预期/持股 13F/内部人/政客交易/SEC 披露、财报与财经日历、
中国与美国宏观/美债/收益率曲线、ETF 与指数成分及多源新闻。每个 provider 包只声明自己所属
资产域的官方路由包依赖，因此单装任何一家都能直接获得对应共享命令（`--provider` 的可选值只
包含已安装的来源），且可与官方 V5 provider（如 `openbb-yfinance`、`openbb-sec`、
`openbb-oecd`、`openbb-fred` 等）及官方资产路由包无冲突共存。ConvexValue 另有独有命令
`convexvalue.{options,equity,ownership,fundamental,market}.*`；TDX 另有独有命令 `tdx.futures.*`；
HiThink 另有独有命令 `hithink.{meta,a_share,index,hk_share,fund,futures,options,news,dumps}.*`。
任何查询都用 `--provider <来源>` 点名数据源；同一命令换 `--provider` 即换上游。没有公共
分发器：官方 CLI + `openbb-build` 就是全部入口；需要对外提供 HTTP 接口时，用官方
`openbb-api` 把同一套命令量成 REST（见下文「REST API」）。

## 包一览

| 包（wheel 同名） | provider | 覆盖的共享命令 | 专属命令 | 配置 |
|---|---|---|---|---|
| `packages/openbb-tickflow` | `tickflow` | `equity.price.{quote,historical}`、`equity.search`、`index.{available,snapshots}`（共 5 条） | — | `TICKFLOW_API_KEY`，可选 `TICKFLOW_BASE_URL` |
| `packages/openbb-tdx` | `tdx` | `equity.price.{quote,historical}`、`equity.search`、`etf.historical`、`index.price.historical`、`derivatives.futures.historical`（共 6 条） | `tdx.futures.{quote,search}`（共 2 条） | `TDX_API_BASE_URL`，可选 `TDX_API_KEY` |
| `packages/openbb-akshare` | `akshare` | `equity.price.{quote,historical}`、`equity.search`、`derivatives.futures.historical`、`economy.{available_indicators,indicators,cpi,gdp.nominal}`（共 8 条） | — | 无凭据；`AKSHARE_ENABLED=0` 可关闭 |
| `packages/openbb-schwab` | `schwab` | `equity.price.quote`、`equity.price.historical`、`etf.historical`、`index.price.historical`、`derivatives.options.chains`（共 5 条） | — | `SCHWAB_API_BASE_URL`，可选 `SCHWAB_API_KEY` |
| `packages/openbb-convexvalue` | `convexvalue` | `derivatives.options.chains`、`news.{company,world}`、`equity.price.historical`、`equity.{fundamental.*,estimates.*,calendar.earnings,discovery.filings,ownership.*,search,screener}`、`economy.{calendar,risk_premium,indicators}`、`fixedincome.government.{treasury_rates,yield_curve}`、`etf.*`（含历史净值）、`index.{price.historical,constituents,available,snapshots,search}` | `convexvalue.options.{historical,open_close,screen,query}`、`convexvalue.equity.lookup`、`convexvalue.fundamental.{dcf,custom_dcf,owner_earnings,enterprise_values,financial_scores}`、`convexvalue.ownership.{filings,beneficial_ownership,holder_performance,holder_industry_breakdown,industry_summary,fund_holders,fund_holders_search}`、`convexvalue.market.{hours,holidays}` | `CONVEXVALUE_API_KEY`，可选 `CONVEXVALUE_API_BASE_URL` |
| `packages/openbb-finnhub` | `finnhub` | `news.company`、`news.world`（共 2 条） | — | `FINNHUB_API_KEY`，可选 `FINNHUB_API_BASE_URL` |
| `packages/openbb-futunn` | `futunn` | `news.company`、`news.world`、`equity.calendar.earnings`、`economy.calendar`（共 4 条） | — | 无凭据 |
| `packages/openbb-hithink` | `hithink` | `equity.{price,search,fundamental,calendar.ipo}`、`index.*`、`etf.*`、`derivatives.futures.*`、`news.{company,world}`（共 26 条） | `hithink.{meta,a_share,index,hk_share,fund,futures,options,news,dumps}.*`（共 89 条） | `HITHINK_API_KEY`（兼容 `HITHINK_FINANCE_API_KEY`），可选 `HITHINK_BASE_URL` |
| `packages/openbb-optionsflow` | `optionsflow` | `derivatives.options.unusual`（共 1 条） | — | `OPTIONSFLOW_DATABASE_URL` |

各包只声明自己用到的直接依赖（含对应官方 V5 路由包）。装 wheel 即得命令，无需本仓库源码、`PYTHONPATH` 或临时目录。

根元包（`uv tool install .` / `uv sync --all-packages`）同时集成全部官方 V5 资产路由与技术指标包（`openbb-economy`、`openbb-fixedincome`、`openbb-etf`、`openbb-index`、`openbb-technical`）及官方免费 V5 数据源（`openbb-yfinance`、`openbb-sec`、`openbb-oecd`、`openbb-fred`、`openbb-federal-reserve`、`openbb-imf`、`openbb-nasdaq`、`openbb-cboe`），安装完整根项目并执行 `openbb-build` 后即可在同一 CLI 中查询基本面、SEC/13F、宏观、美债、ETF、指数与技术指标；9 个自建子包各自单装时保持轻量独立。

## 使用

从 GitHub 直接安装（单包无内部依赖，`uv` 与标准 `pip` 均可直接按子目录安装）：

```bash
# 1. 全局安装全部九家数据源 + openbb / openbb-build CLI：
uv tool install git+https://github.com/niyoh120/openbb-providers
# 可选锁定三方依赖版本：
# uv tool install git+https://github.com/niyoh120/openbb-providers \
#   --constraints https://raw.githubusercontent.com/niyoh120/openbb-providers/main/constraints.txt
openbb-build                # 装完或重装后执行一次，生成命令注册表

# 2. 在外部 Python 项目中按需只装单个或多个数据源（自动解析官方 V5 路由包）：
uv pip install openbb-cli==2.0.1 \
  "git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-tdx"
# 或在 uv 项目中：
# uv add "git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-tdx"
openbb-build
```

本地全局安装测试（推荐通过 `mise` 或直接用 `uv tool`，自动暴露 `openbb`、`openbb-build` 与 `openbb-api`）：

```bash
mise run tool-install       # 等价于下面两条 uv tool + openbb-build 命令，重装也用同一条
# 或直接执行：
uv tool install --reinstall . --constraints constraints.txt
openbb-build                # 装完或重装后执行一次，生成命令注册表
openbb equity.price.quote --provider tdx --symbol 600519.XSHG
```

### REST API

根元包同时转发官方 `openbb-api` 入口，把已安装的全部命令（含 tdx / convexvalue / hithink 的专属命令）
以 REST 形式对外提供；启动时直接加载全部扩展路由，无需先跑 `openbb-build`：

```bash
openbb-api --host 127.0.0.1 --port 6900        # 默认即 127.0.0.1:6900，可用 OPENBB_API_HOST / OPENBB_API_PORT 覆盖
curl "http://127.0.0.1:6900/api/v1/equity/price/quote?provider=tdx&symbol=600519.XSHG"
# 接口文档：http://127.0.0.1:6900/docs
```

注意：`openbb-api` 自身不带鉴权，且会用进程环境变量里的上游凭据（见 `config.example.env`）取数，
因此默认只监听本机地址；要对外开放时请放在带鉴权的反向代理后面，或只监听内网地址。

#### Docker 部署（预编译 GHCR 镜像）

预编译镜像发布在 GHCR（`main` 分支 push 时由 `.github/workflows/docker-publish.yml` 自动构建，
tag 含 `latest` 与 git 短 sha）:

```bash
docker run -d --name openbb-api -p 127.0.0.1:6900:6900 \
  --add-host host.docker.internal:host-gateway \
  -e TDX_API_BASE_URL=http://host.docker.internal:8011 \
  -e SCHWAB_API_BASE_URL=http://host.docker.internal:8010 \
  -e TICKFLOW_API_KEY -e CONVEXVALUE_API_KEY -e FINNHUB_API_KEY \
  -e HITHINK_API_KEY -e OPTIONSFLOW_DATABASE_URL -e FRED_API_KEY \
  -v openbb-api-data:/home/openbb/OpenBBUserData \
  ghcr.io/niyoh120/openbb-api:latest
# 完整透传变量清单见 compose.example.yml 的 environment 列表与 config.example.env（含 HITHINK_FINANCE_API_KEY 兼容别名）
```

要点：

- 镜像基于 `python:3.13-slim`，构建期已运行 `openbb-build` 预生成静态路由并以非 root 用户
  `openbb`（UID 10001）运行；`/app/.venv` 对进程只读，可写目录收敛在 `/home/openbb/OpenBBUserData`
  （日志 / 缓存 / `workspace_apps.json`）。上面的 `-v openbb-api-data:...` 是命名卷：Docker 首次挂载
  时自动按镜像内目录属主（UID 10001）初始化，开箱即用。改用宿主机 bind mount（`./openbb-api-data`）
  时须先把目录属主设为 UID 10001（`chown 10001:10001`），否则 `/apps.json` 会因无写权限报 500。
- 服务容器内监听 `0.0.0.0:6900`（`OPENBB_API_HOST` / `OPENBB_API_PORT`），对外暴露面由
  `127.0.0.1:6900:6900` 端口映射限制；健康检查探测 `/`（模块导入与路由加载约需 15–45s）。
- 镜像入口脚本会自动抬高进程的 nofile 软限制到 `65536`（不超过容器硬限制，可用
  `OPENBB_NOFILE_LIMIT` 环境变量覆盖，设为 `0` 跳过），并通过 `/app/openbb.toml` 给
  Uvicorn 配 `limit_concurrency = 1024` 背压：并发达到上限时对超额请求回 503，避免
  keep-alive 长连接打满文件描述符后触发 `OSError: [Errno 24] Too many open files`。
  用 Compose 部署时 `compose.example.yml` 已同步配 `ulimits.nofile`（软/硬均 65536），
  兜底容器守护进程把硬限制压到 1024 的主机。
- 用 Compose 部署时复制 `compose.example.yml` 为 `compose.yml` 并配合同目录 `.env`：其中
  environment 必须用裸传列表语法（`- VAR_NAME`，不带 `=`），切勿写 `VAR: ${VAR:-}`——后者会在
  未设置时向容器注入空串，遮蔽 `~/.openbb_platform/.env` 的同名键（`load_dotenv` 不覆盖已有变量），
  并让空串被误判为已配置（如 `HITHINK_FINANCE_API_KEY`）。
- 跨容器访问宿主机上的 `tdx-api` / `schwab-api` / PostgreSQL 时用
  `http://host.docker.internal:8011`（Compose 已配 `host.docker.internal:host-gateway`）；
  也可把三者放进同一 Docker 网络后改用服务名 `http://tdx-api:8011`。HTTP 基址主机名不能含
  下划线（`openbb-tdx` / `openbb-schwab` 走 IDNA 校验），带连字符的服务名（`tdx-api`、
  `schwab-api`）可以正常通过；`OPTIONSFLOW_DATABASE_URL` 指向宿主机 PostgreSQL 时同样用
  `host.docker.internal`。本机直跑时则保持 `http://127.0.0.1:8011` 不变。
- 本地构建 / 推送镜像：`mise run docker-build`、`mise run docker-push`（`IMAGE_REPO` 可覆盖
  仓库前缀，默认 `ghcr.io/niyoh120`）。
- 再次提醒：镜像无内置鉴权，回环绑定 + 反向代理认证是对外暴露的前置条件。

卸载：`mise run tool-uninstall`（或 `uv tool uninstall openbb-providers`）；查看全部本地任务：`mise tasks ls`。
若只需按 wheel 安装部分数据源（以 `akshare` 为例）：

```bash
uv tool install openbb-cli==2.0.1 \
  --constraints constraints.txt \
  --with-executables-from openbb-core \
  --with dist/openbb_akshare-0.1.0-py3-none-any.whl
openbb-build
```

在仓库内用 workspace 环境运行：

```bash
uv sync --all-packages      # 同步 workspace 与锁定的依赖
uv run openbb-build         # 注册已安装的扩展（装/升级 wheel 之后执行一次）
uv run openbb equity.price.quote --provider tdx --symbol 600519.XSHG
```

换一家查同一命令，只改 `--provider`：

```bash
uv run openbb equity.price.quote --provider tickflow --symbol 600519.SH
uv run openbb news.world --provider finnhub
```

批量与 server 模式里，`provider` 写在 params 里（例如 batch NDJSON 一行
`{"id":"q","command":"equity.price.quote","params":{"provider":"tdx","symbol":"600519.XSHG"}}`）。

配置模板见 `config.example.env`（只含占位符）。凭据加载对齐 OpenBB 官方机制（`openbb-core 2.0.1` 优先级从高到低）：
- `~/.openbb_platform/user_settings.json` 的 `"credentials"` 非空字段（键名小写，与下表对应，如 `"finnhub_api_key"`、`"tdx_api_base_url"`、`"convexvalue_api_key"`）；
- 进程环境变量（当 `user_settings.json` 未设置或为空时生效，且优先于 `~/.openbb_platform/.env`）；
- `~/.openbb_platform/.env`（可将 `config.example.env` 复制到该路径填值，OpenBB 启动时自动加载）。
不会读取当前工作目录的 `./.env`。Python 要求 `>=3.11.5`（akshare 1.20.x 的下限）。

## 依赖锁与约束

`pyproject.toml` + `uv.lock` 是本仓库自己的 uv 工程（成员 `packages/*`），根项目统一声明
`openbb-cli==2.0.1` 与全部九家扩展；`uv sync --all-packages` 后 `uv run openbb-build` 即可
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
| HiThink | `HITHINK_API_KEY`（兼容 `HITHINK_FINANCE_API_KEY`） | `HITHINK_BASE_URL`（默认 `https://fuyao.aicubes.cn`） |
| OptionsFlow | `OPTIONSFLOW_DATABASE_URL` | — |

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
- 默认回看窗口与盘中未收盘告警（`akshare` / `tdx` / `tickflow` / `schwab`）：
  - 省略 `start_date` 时，在 `transform_query` 按 `interval` 从基准日（显式 `end_date` 或交易所当地今天）自动向前推算默认 `start_date`：`1m` 5 天、`5m` 10 天、`10m`/`15m` 15 天、`30m` 30 天、`60m` 60 天、`1d` **90 天**、`1w` 365 天、`1M` 1095 天；显式传 `start_date` 时完整按指定区间查询，不做截断。
  - 当对应市场处于常规交易时段且最新一根 K 线日期等于交易所当地今天时，通过 OpenBB 官方 `warnings.warn(..., OpenBBWarning)` 写入 `OBBject.warnings`（提示最后一根 K 线可能为盘中未收盘快照）。
- TDX 的 K 线按日期窗口模式一次请求：带 `start_date` 时发 `start`（可选 `end`），只给
  `end_date` 时仅发 `end`，都不给时发 `end=<交易所当地今天>`；窗口永不携带 `offset`/`limit`，
  meta 的 `complete/count/limit/truncated` 严格校验（bool 与浮点都被拒）；窗口超过服务端
  20000 根上限时返回最新窗口内的行并发官方 `OpenBBWarning`（`meta.truncated=max_window_bars`，
  请求范围最老的 bar 缺失）；窗口答案按时间升序去重后返回。
- AKShare 的 A 股市场由东方财富按代码前缀推导（`6` 开头沪市，其余深市），与后缀冲突的
  写法（如 `000001.SH`）在请求前拒绝，避免静默返回深市同名标的；空 K 线窗口返回 `[]`，
  行情快照请求失败（429/HTTP 错误）直接报错，只有代码不在快照表中时才回退到单票接口。

## 符号与粒度

- 沪深 `600519.XSHG` / `000001.XSHE`（`SH/SS/XSHG`、`SZ/XSHE` 后缀等价）；港股
  `00700.HK`（前导零保留）；美股 `AAPL`。示例一律用带市场后缀的完整写法。
- TickFlow 上游符号会转换（`600519.XSHG -> 600519.SH`、`AAPL -> AAPL.US`），K 线仅 `1d`，
  传 `5m` 等在参数校验层直接报错。
- TDX 覆盖股类（沪深 A 股、港股含 GEM、美股）、ETF（`etf.historical`）、指数（`index.price.historical`，含 SPX/DJI/IXIC/NDX/HSI/HSCEI/HSTECH）与国内外期货/SGE（`derivatives.futures.historical` 及 `tdx.futures.{quote,search}`）；
  带点美股代码（`BRK.B`）在请求前拒绝并提示改用无点写法。
- AKShare 走 1.20.x 的 `*_em` 接口套件（`stock_zh_a_spot_em`、`stock_zh_a_hist_em`、
  `stock_hk_spot_em`、`stock_hk_hist_em` 等）。
- Schwab 日线按 America/New_York 日期，分钟线为纽约本地时间；`--extended true` 含盘前盘后。
- 新闻日期一律 UTC 自然日闭区间。

## 结果与错误语义（九家一致）

- 每条记录带 `source`（来源小写名）；`result.provider` 为本次 `--provider` 的值。
- 上游"请求成功但无数据" → 空结果 `[]`、`ok=true`；Finnhub/Futunn 新闻的
  `extra.results_metadata` 给出 `page` 等结果计数。
- 上游 HTTP 错误、非法响应、无凭据 → `ok=false` 加脱敏错误（去 URL query、掩码密钥、
  不暴露异常链）；429/401/402 让该源在本次命令内停止，不换源。
- ConvexValue 独有命令的行级 `source` 固定为 `convexvalue`；`convexvalue.options.screen`/
  `convexvalue.options.query` 均为 POST 路由（签名不含 `provider`），保留服务端原始列，顶层 `provider="convexvalue"` 标识来源。
- ConvexValue 新闻分页（`news.{company,world} --provider convexvalue`）：官方 openbb_fmp 模式——`page` 0..100、`limit` 1..250
  （默认 100）原样透传，每次调用恰好 1 次上游请求，metadata 为
  `{feed, page, limit, returned}`；翻页靠增大 `--page` 重发命令。

## 测试与验收

仓库根目录提供 `mise.toml`（固定 Python 与 `uv`，不包含 `.env` 自动加载），常用开发与验证命令：

```bash
mise tasks ls                        # 查看全部任务
mise run build                       # 构建九只 wheel 到 dist/ 并导出 constraints.txt
mise run test                        # 逐包运行全部九个包的离线单测
mise run test-pkg openbb-akshare     # 运行单个包的离线单测
mise run lint                        # ruff 静态检查与格式检查
mise run check                       # uv lock --check + lint + 全部离线单测
mise run acceptance                  # 构建最新 wheel 并运行端到端验收（可用 OPENBB_ACCEPTANCE_OUT 指定输出目录）
mise run docker-build                # 构建预编译 openbb-api Docker 镜像（IMAGE_REPO 可覆盖前缀）
```

也可不经 `mise` 直接调用 `uv`：

```bash
# 每包离线单测（模拟上游；沙箱禁网、禁 .env、禁出包目录写入）
for pkg in openbb-tdx openbb-tickflow openbb-akshare openbb-schwab openbb-convexvalue openbb-finnhub openbb-futunn openbb-hithink openbb-optionsflow; do
  (cd packages/$pkg && uv run pytest tests -q)
done

# 端到端验收：逐家单装 + 联装 + --provider 切换 + 单次/批量 + --server（POST）全链路
uv run python scripts/acceptance.py
```

端到端验收报告写入 `out/acceptance.json`；复现方式与一次通过记录见 `ACCEPTANCE.md`。

## 目录

```
├── mise.toml                    # 本地工具版本与安装/构建/测试/验收/Docker 任务
├── Dockerfile                   # 预编译 openbb-api 镜像（python:3.13-slim，非 root）
├── docker/
│   ├── entrypoint.py            # 容器入口：exec 前抬高 RLIMIT_NOFILE 软限制（默认 65536）
│   └── openbb.toml              # 容器内置 [launcher] 配置（Uvicorn limit_concurrency 背压）
├── compose.example.yml          # Docker Compose 部署示例（复制为 compose.yml 使用）
├── .github/workflows/           # CI（docker-publish.yml：push main 构建 GHCR 镜像）
├── pyproject.toml / uv.lock     # 独立 uv 工程与锁（workspace 成员 packages/*）
├── constraints.txt              # uv export 生成的安装约束（交付 wheel 时随发）
├── config.example.env           # 无密钥配置模板
├── ACCEPTANCE.md                # 验收复现说明与证据摘要
├── skills/market-sources/       # Agent Skill（OpenBB CLI 与 Python 库调用指南）
│   ├── SKILL.md                  # 薄入口：选源优先级/回退总表、通用骨架与核心避坑、按需读取索引
│   └── references/               # 6 个按域参考模块（行情K线、美股基本面宏观、美股期权、同花顺、新闻日历、安装凭据）
├── dist/                        # 构建产物（九只 wheel；git 忽略，需要交付时构建生成）
├── scripts/
│   ├── build_wheels.py          # 九只 wheel 构建（九家独立 provider，依赖官方 V5 路由包）
│   ├── acceptance.py            # 逐家单装 / 联装 / --provider 切换 / 批量 / --server 验收
│   ├── mock_upstream.py         # 各家上游的本地模拟（wire 记录）
│   ├── sitecustomize.py         # 验收沙箱（禁 .env、禁出网、~ 重定向）
│   ├── akshare_probe_fixture.py # akshare SDK 脚本化替身
│   └── optionsflow_probe_fixture.py # optionsflow PostgreSQL 离线替身
└── packages/openbb-*/           # 九个独立 provider 包（各自 pyproject + tests）
```
