# syntax=docker/dockerfile:1
# 预编译 openbb-api 镜像：builder 阶段用 uv 按锁装依赖、预生成 openbb/package 静态
# 路由并编译字节码；runtime 阶段只携带 root 只读的 /app/.venv，可写面收敛到 /home/openbb。

FROM python:3.13-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

WORKDIR /app

# 第一层：只拷贝锁与各成员 pyproject.toml，最大化依赖层缓存。
# 标准 COPY 语法不会展开通配符目录结构，这里逐包显式声明以保留 packages/<pkg>/ 层级。
COPY pyproject.toml uv.lock ./
COPY packages/openbb-akshare/pyproject.toml packages/openbb-akshare/pyproject.toml
COPY packages/openbb-convexvalue/pyproject.toml packages/openbb-convexvalue/pyproject.toml
COPY packages/openbb-finnhub/pyproject.toml packages/openbb-finnhub/pyproject.toml
COPY packages/openbb-futunn/pyproject.toml packages/openbb-futunn/pyproject.toml
COPY packages/openbb-hithink/pyproject.toml packages/openbb-hithink/pyproject.toml
COPY packages/openbb-optionsflow/pyproject.toml packages/openbb-optionsflow/pyproject.toml
COPY packages/openbb-schwab/pyproject.toml packages/openbb-schwab/pyproject.toml
COPY packages/openbb-tdx/pyproject.toml packages/openbb-tdx/pyproject.toml
COPY packages/openbb-tickflow/pyproject.toml packages/openbb-tickflow/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --all-packages --no-install-workspace

# 第二层：拷入成员源码，用 --no-editable 把九只 provider 直接装进 site-packages（无 .pth）。
COPY packages ./packages
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --all-packages --no-editable

# 预生成 openbb/package 静态路由与 reference.json，并预编译字节码；
# 运行期 OPENBB_AUTO_BUILD=false + PYTHONDONTWRITEBYTECODE=1 下 site-packages 保持零写入。
RUN /app/.venv/bin/openbb-build \
    && /app/.venv/bin/python -m compileall -q /app/.venv/lib


FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OPENBB_AUTO_BUILD=false \
    OPENBB_API_HOST=0.0.0.0 \
    OPENBB_API_PORT=6900 \
    HOME=/home/openbb \
    PATH="/app/.venv/bin:$PATH"

# 非 root 运行：/app/.venv 保持 root 只读，openbb 用户只写 /home/openbb 下目录。
RUN groupadd --gid 10001 openbb \
    && useradd --uid 10001 --gid 10001 --create-home --home-dir /home/openbb --shell /usr/sbin/nologin openbb \
    && mkdir -p /home/openbb/.openbb_platform /home/openbb/OpenBBUserData \
    && chown -R openbb:openbb /home/openbb

COPY --from=builder --chown=root:root /app/.venv /app/.venv

# 入口脚本：exec 前抬高 RLIMIT_NOFILE 软限制（默认 1024 会在并发 keep-alive 连接下
# 触发 EMFILE）；TOML 经 --chown 同步交给 openbb 用户。openbb-api 启动时从 CWD
# 向上发现 /app/openbb.toml，其 [launcher] 表为 CLI 旗标提供回退默认值（含
# uvicorn limit_concurrency 背压；原生 int，避免 CLI 数值旗标以字符串传入）。
COPY --chmod=0755 docker/entrypoint.py /usr/local/bin/docker-entrypoint.py
COPY --chmod=0644 --chown=root:openbb docker/openbb.toml /app/openbb.toml

USER openbb

EXPOSE 6900

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"OPENBB_API_PORT\", \"6900\")}/', timeout=3)" || exit 1

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.py"]
CMD ["/app/.venv/bin/openbb-api"]
