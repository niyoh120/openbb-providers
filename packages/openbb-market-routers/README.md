# openbb-market-routers

OpenBB V5 共享命令路由基础包：提供五个共有入口命令，绑定官方标准模型，
由已安装的 `openbb-<source>` 单源 provider 包通过注册表供数。

## 命令与模型绑定

| CLI 命令 | 模型键（官方标准模型） |
| --- | --- |
| `equity.quote` | `EquityQuote` |
| `equity.historical` | `EquityHistorical` |
| `options.chains` | `OptionsChains` |
| `news.company` | `CompanyNews` |
| `news.general` | `WorldNews` |

核心行为（由 openbb-core 的 registry + ProviderInterface 机制保证）：

- 命令只在至少一个支持该模型的 provider 包已安装时出现（未注册模型的路由
  在 core 装载时被静默跳过）；
- `--provider <source>`（小写来源名 akshare/tickflow/tdx/schwab/convexvalue/
  finnhub/futunn）从注册表里精确选择一家；
- 各 provider 对同一模型键注册 fetcher，共享同一套参数/返回注解（数据形状
  由官方标准模型合并，provider 独有列进 extra）；
- 新闻公共入口无 `--feed`：单源的 feed 语义属于各 provider 的参数层。

## 入口点与命令路径

包注册三个顶层 core-extension entry point：`equity` / `options` / `news`，
每个返回 `prefix=""` 的命名空间 Router。core 的 `RouterLoader` 把每个
core extension 挂在 `/<entry-point-name>`，因此命令路径恰为
`/equity/quote` 等，CLI 命令名恰为上表的五个裸短名（无包名前缀、
无重复命名空间段）。

## 安装

```bash
uv pip install --constraint constraints.txt openbb-cli==2.0.1 dist/openbb_market_routers-*.whl
# 加一家行情源（wheel 可独装，依赖里已含本基础包）：
uv pip install dist/openbb_akshare-*.whl
```

本包只依赖 `openbb-core`，不 import 任何 provider；单独安装时注册路由存在但
无 provider 可选，命令按注册表内容决定可见性。

## 与官方 openbb-news 的关系（同名入口覆盖机制，已实证）

官方 `openbb-news` 发行版注册同名 core-extension entry point `news`
（本段覆盖机制的验证对象：PyPI `openbb-news` **2.0.0**，PyPI 元数据
`Requires-Dist: openbb-core[pandas]>=2.0.0`；其解包源码含 `news.company`、
`news.world` 与 RSS 命令——这些命令清单只代表 2.0.0 这一版，不代表
所有 2.x）。core 的 ExtensionLoader 按名称装载 core extension，同名的
entry point 只有一个能占住 `news` 插槽：entry points 按 `(name, value)`
排序后逐个装载，后装载者覆盖先装载者。实测环境：clean venv + 非
editable wheel + `openbb-build`（2026-12-09），核对对象是安装后的
`reference.json` 路由表与 CLI：

- 只装本包：`news.company` / `news.general` 由本包提供；
- 只装官方 openbb-news 2.0.0：`news.company` / `news.world` 由官方提供，
  `news.general` 消失；
- 两者同装：官方 `openbb_news.router:router` 在排序中位于本包
  `openbb_market_routers:news_router` 之后，官方路由覆盖 `news` 插槽——
  `news.general` 消失，`news.company` 走官方路由。由于 ProviderInterface
  是全局单例，官方 `news.company` 依然能看到本项目 provider 并可用
  `--provider convexvalue` 等调用（已用 stub provider 实证调用成功）。

上述结论分两层：**同名入口覆盖机制**（ExtensionLoader/RouterLoader 按
entry-point 名装载、后到者覆盖）来自 openbb-core 2.0.1 源码阅读与安装后
行为验证，适用于任何注册同名 `news` 入口的发行版；**具体命令清单与覆盖
方向**（`news.world` 存在与否、官方排在本包之后）仅对实测的 2.0.0 成立，
其他 2.x 版本的命令集或排序可能不同。本项目的推荐安装形态（只装
openbb-cli + 本项目各 wheel，用户干净安装方式）下 `news` 插槽由本包
独占，`news.general` 可用；用户自行加装官方 openbb-news 时，哪个包占住
插槽取决于两个 wheel 的 value 排序，无法在安装前静态断言。本包复用官方
`CompanyNews`/`WorldNews` 标准模型本身，自建部分仅是路由条目（V5 官方
没有 news.general 命令名，news.general 由本包提供）。

同样的入口覆盖机制适用于 `equity`/`options` 插槽：官方 openbb-equity
注册 `equity`、openbb-derivatives 注册 `derivatives`（其 options 命令挂
在该命名空间下，与本项目 `options` 插槽分属不同名字，未实测同装行为）；
任何注册同名入口的发行版都按上述机制覆盖或被覆盖。

## 开发

```bash
uv sync --package openbb-market-routers
uv run --package openbb-market-routers pytest packages/openbb-market-routers/tests
```
