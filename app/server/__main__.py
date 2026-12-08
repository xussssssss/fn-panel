"""入口：python -m app.server [--port 8080] [--verify]"""
from __future__ import annotations

import argparse
import sys

from .config import Settings
from .server import serve


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="飞牛 NAS 运维面板后端")
    parser.add_argument("--port", type=int, default=None, help="TCP 端口（开发模式）")
    parser.add_argument("--host", default=None, help="监听地址")
    parser.add_argument("--socket", default=None, help="Unix Socket 路径（网关模式）")
    parser.add_argument("--data-dir", default=None, help="数据目录")
    parser.add_argument("--verify", action="store_true", help="运行内置自检并退出")
    args = parser.parse_args(argv)

    if args.verify:
        from .verify import run_verify
        return run_verify()

    cfg = Settings.from_env()
    # 命令行覆盖环境变量
    object.__setattr__(cfg, "socket_path", __import__("pathlib").Path(args.socket) if args.socket else cfg.socket_path)
    if args.port is not None:
        object.__setattr__(cfg, "port", args.port)
    if args.host is not None:
        object.__setattr__(cfg, "host", args.host)
    if args.data_dir is not None:
        from pathlib import Path
        p = Path(args.data_dir).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        object.__setattr__(cfg, "data_dir", p)

    serve(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
