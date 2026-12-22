# 安装与凭据配置（install & auth）

准备 `uv` 和 Python 3.11.5 或更高版本。只需配置要用的数据源；增删数据源包后必须重新执行一次 `openbb-build`。

## 1. 三种安装方式

**方式 A：全局 CLI 工具（命令行调用）** —— 从 GitHub 安装，或在仓库根目录执行 `mise run tool-install` / `uv tool install .`（均暴露 `openbb` 与 `openbb-build`）：

```bash
# 从 GitHub 直接全局安装（推荐）：
uv tool install git+https://github.com/niyoh120/openbb-providers
openbb-build

# 或在本地仓库根目录安装：
uv tool install --reinstall . --constraints constraints.txt
openbb-build
```

> [!IMPORTANT]
> `uv tool` 把包装在独立工具虚拟环境 `$(uv tool dir)/openbb-providers/` 里，终端 `openbb` 只是指向它的软链接。裸 `python`、当前激活的 `VIRTUAL_ENV`、其它项目的 `.venv`，以及 IDE/Jupyter kernel，都**看不到**这些包。在这些环境里执行 `from openbb import obb` 会出现三种症状：报 `ModuleNotFoundError`；`obb` 缺路由（`'App' object has no attribute 'derivatives'`）；加载到另一套 OpenBB，provider 列表与 CLI 不同（例如 `derivatives.options.chains` 只认 `intrinio`/`yfinance`）。
>
> 先自检当前解释器：
>
> ```bash
> python -c "import openbb, inspect; from openbb import obb; print(openbb.__file__); print(inspect.signature(obb.derivatives.options.chains).parameters['provider'])"
> ```
>
> 输出应满足两点：`openbb.__file__` 位于 `$(uv tool dir)/openbb-providers/` 或本仓库 `.venv` 下；`provider` 的 `Literal` 与 `openbb derivatives.options.chains --provider x --symbol AAPL` 报错里列出的取值一致。不一致时按场景处理：
>
> - 临时脚本：直接用工具解释器运行，即 `"$(uv tool dir)/openbb-providers/bin/python" script.py`。不要往工具环境里 `pip install` 其它依赖，下次 `uv tool install --reinstall` 会把它们清掉。
> - 项目集成：按方式 B / C 把包装进目标项目的虚拟环境，然后在**该环境**里执行 `openbb-build`。

**方式 B：仓库内 workspace 环境（CLI + Python 库）**

```bash
uv sync --all-packages
uv run openbb-build
```

**方式 C：仓库外项目安装（GitHub 子目录或本地 wheel，CLI + Python 库）** —— 按需安装单个或多个数据源（自动解析对应官方 V5 路由包，`uv` 与 `pip` 均支持）：

```bash
uv pip install openbb-cli==2.0.1 \
  "git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-tdx"
# 或在 uv 工程中：uv add "git+https://github.com/niyoh120/openbb-providers#subdirectory=packages/openbb-tdx"
openbb-build
```

或在包含本地 `dist/`（九只 provider wheel）和 `constraints.txt` 的目录里：

```bash
uv venv .venv
source .venv/bin/activate
uv pip install --constraint constraints.txt openbb-cli==2.0.1 dist/openbb_*.whl
openbb-build
```

若外部项目只需要 Python 库而不需要 `openbb` 命令行，可只装 `openbb-core==2.0.1` 及所需数据源 wheel（依赖自动拉入官方 V5 路由包），但**同样必须在该虚拟环境执行一次 `openbb-build`** 以生成静态 `openbb.package` 模块（增删数据源包后需重新执行）。

## 2. 凭据配置与优先级

凭据加载对齐 OpenBB 官方机制（`openbb-core 2.0.1`），优先级从高到低：

1. `~/.openbb_platform/user_settings.json` 中 `"credentials"` 的非空字段（键名小写，如 `convexvalue_api_key`、`tdx_api_base_url`）
2. 进程环境变量（键名大写，如 `CONVEXVALUE_API_KEY`、`TDX_API_BASE_URL`）
3. `~/.openbb_platform/.env`（注意：**不会**读取当前工作目录的 `./.env`）

作为 Python 库调用时，还可在进程内通过 `obb.user.credentials.<小写键名>` 运行时设置（无需写入环境变量或文件）：

```python
from openbb import obb

obb.user.credentials.tdx_api_base_url = "http://127.0.0.1:8000"
obb.user.credentials.convexvalue_api_key = "your-key"
```

### 9 家 provider 凭据速查

| 来源 | 凭据 |
| --- | --- |
| `akshare` | 默认启用，免密钥；`AKSHARE_ENABLED=0` 可关闭 |
| `tickflow` | 必填 `TICKFLOW_API_KEY`，可选 `TICKFLOW_BASE_URL` |
| `tdx` | `TDX_API_BASE_URL` 指向运行中的 tdx-api 服务，可选 `TDX_API_KEY` |
| `schwab` | `SCHWAB_API_BASE_URL` 指向已授权的 schwab-api 服务，可选 `SCHWAB_API_KEY` |
| `convexvalue` | 必填 `CONVEXVALUE_API_KEY`，可选 `CONVEXVALUE_API_BASE_URL` |
| `finnhub` | 必填 `FINNHUB_API_KEY`，可选 `FINNHUB_API_BASE_URL` |
| `futunn` | 公开接口，免密钥 |
| `hithink` | 必填 `HITHINK_API_KEY`（兼容 `HITHINK_FINANCE_API_KEY`），可选 `HITHINK_BASE_URL` |
| `optionsflow` | 必填 `OPTIONSFLOW_DATABASE_URL`（支持 `postgresql://` / `postgres://` / `postgresql+asyncpg://`） |

## 3. Python 多源回退 / 对照模板

参数校验失败（如 `symbol` 传成整数 `600519`、Schwab 漏传 `dte`/`strike_count`、传入未安装的 `provider`）、凭据缺失或上游请求失败，在 Python SDK 统一抛 `OpenBBError`。多源回退用逐家 `try ... except`，失败记录原因后按顺位继续：

```python
from openbb import obb
from openbb_core.app.model.abstract.error import OpenBBError

results_by_source = {}
for provider in ("akshare", "tdx"):
    try:
        res = obb.equity.price.quote(symbol="600519.SH", provider=provider)
        results_by_source[provider] = {
            "ok": True,
            "rows": [row.model_dump() for row in res.results],
            "metadata": res.extra.get("results_metadata", {}),
        }
    except OpenBBError as exc:
        results_by_source[provider] = {"ok": False, "error": str(exc)}
```

空结果语义：上游正常返回空数据不抛异常，`res.results == []`（期权链为 `contract_count == 0`）；`None` 表示缺值，`0`/`0.0` 表示真实零值。多源对照/新闻任务按来源分别呈现结果与状态。
