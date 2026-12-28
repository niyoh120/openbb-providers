#!/usr/local/bin/python3
"""容器入口脚本：抬高 RLIMIT_NOFILE 软限制后 exec 启动 openbb-api。

Docker/containerd 常给容器默认 nofile 软限制 1024，而 openbb-api（uvicorn 监听
socket + 出站 keep-alive 请求 socket）在几百个并发长连接下就会打满，listener 上的
socket.accept() 抛 `OSError: [Errno 24] Too many open files`（EMFILE）后 asyncio
的 level-triggered epoll 会空转刷屏。这里在 exec 前用纯 stdlib 把软限制抬高到
`OPENBB_NOFILE_LIMIT`（默认 65536，且不超过容器硬限制；设为 <=0 可跳过），
随后 `os.execvp` 让 openbb-api 原地成为 PID 1 并继承抬升后的限制。

只 import os / resource / sys：解释器一启动即执行、立即 exec，零第三方导入开销。
"""

import os
import resource
import sys

DEFAULT_NOFILE_LIMIT = 65536
DEFAULT_CMD = ["/app/.venv/bin/openbb-api"]


def _raise_nofile_limit() -> None:
    """把 RLIMIT_NOFILE 软限制抬到 OPENBB_NOFILE_LIMIT（受硬限制封顶，只升不降）。

    任何失败（受限运行时拒绝 setrlimit、非法环境变量值等）都降级为跳过并打印
    一行提示，绝不阻断容器启动。
    """
    raw = os.environ.get("OPENBB_NOFILE_LIMIT", "")
    try:
        target = int(raw) if raw else DEFAULT_NOFILE_LIMIT
    except ValueError:
        print(
            f"entrypoint: OPENBB_NOFILE_LIMIT={raw!r} 不是整数，跳过 nofile 调整",
            file=sys.stderr,
        )
        return
    if target <= 0:
        return
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    desired = target if hard == resource.RLIM_INFINITY else min(target, hard)
    if desired <= soft:
        return
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (desired, hard))
        print(f"entrypoint: RLIMIT_NOFILE soft {soft} -> {desired} (hard {hard})", file=sys.stderr)
    except (OSError, ValueError) as exc:
        print(f"entrypoint: 无法抬高 RLIMIT_NOFILE（保持 {soft}）: {exc}", file=sys.stderr)


def main() -> None:
    _raise_nofile_limit()
    argv = sys.argv[1:] or DEFAULT_CMD
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    main()
