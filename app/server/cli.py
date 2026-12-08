"""CLI 子命令：fnpanel microapp（v0.6 主管理入口，直接调用 LifecycleManager）。

- 与 Web 共用同一套状态机与审计，CLI 审计标记 auth_source=cli。
- 稳定输出：--json 给出机器可读字段；人读输出表格。
- 退出码：0 成功 / 1 业务失败 / 2 参数错误 / 3 状态冲突。
- delete 强制 --yes，不做交互式追问（脚本安全）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Sequence

from .auth import AuthError
from .config import Settings
from .db import bootstrap, close_conn
from .lifecycle import Actor, LifecycleManager


def _parse(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="fnpanel", description="飞牛 NAS 运维面板内核 CLI")
    sub = parser.add_subparsers(dest="group", required=True)
    micro = sub.add_parser("microapp", help="微应用生命周期管理")
    actions = micro.add_subparsers(dest="action", required=True)

    add = actions.add_parser("add", help="添加微应用（校验签名 → 能力确认 → 落库 → 拉起）")
    add.add_argument("package", help="包路径 / URL / .fpk")
    add.add_argument("--id", required=True, help="微应用 id")
    add.add_argument("--role", default="feature", choices=("shell", "store", "feature"))
    add.add_argument("--signature", default="", help="包签名（HMAC-SHA256）")
    add.add_argument("--capabilities", default="", help="已确认能力，逗号分隔")
    add.add_argument("--yes", action="store_true", help="明示确认（非删除动作可选）")

    for action in ("start", "stop", "disable", "delete"):
        p = actions.add_parser(action, help=f"{action} 微应用")
        p.add_argument("id", help="微应用 id")
        if action == "delete":
            p.add_argument("--yes", action="store_true", help="必须显式确认，否则拒绝")

    listing = actions.add_parser("list", help="列出微应用（默认不含已删除）")
    listing.add_argument("--all", action="store_true", help="包含已删除项")

    status = actions.add_parser("status", help="查看单应用三维状态与健康检查")
    status.add_argument("id", help="微应用 id")
    status.add_argument("--check", action="store_true", help="执行健康检查（失败自动关闭）")

    for p in (add, *[actions.choices[a] for a in ("start", "stop", "disable", "delete")],
              listing, status):
        p.add_argument("--json", action="store_true", help="机器可读输出")
    return parser.parse_args(argv)


def _columns(rows: list[dict[str, Any]], keys: Sequence[str]) -> str:
    widths = {k: max(len(k), *(len(str(r.get(k, ""))) for r in rows)) for k in keys}
    head = "  ".join(k.ljust(widths[k]) for k in keys)
    line = "  ".join("-" * widths[k] for k in keys)
    body = ["  ".join(str(r.get(k, "")).ljust(widths[k]) for k in keys) for r in rows]
    return "\n".join([head, line, *body])


def _emit(data: Any, as_json: bool, keys: Sequence[str]) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, sort_keys=True))
        return
    rows = data if isinstance(data, list) else [data]
    print(_columns(rows, keys))


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _parse(argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0  # argparse 参数错误 -> 2

    cfg = Settings.from_env()
    bootstrap(cfg)
    manager = LifecycleManager(cfg)
    actor = Actor.from_cli()
    try:
        action = args.action
        if action == "add":
            caps = [c.strip() for c in args.capabilities.split(",") if c.strip()]
            result = manager.add(
                args.id, args.package, actor=actor, signature=args.signature,
                capabilities=caps or None, role=args.role, confirmed=bool(args.yes or caps),
            )
            _emit(result, args.json, ("id", "status", "role", "signed", "health"))
        elif action in ("start", "stop", "disable", "delete"):
            kwargs = {"actor": actor}
            if action == "delete":
                kwargs["yes"] = args.yes
            result = getattr(manager, action)(args.id, **kwargs)
            _emit(result, args.json, ("id", "installed", "enabled", "runtime", "status"))
        elif action == "list":
            rows = manager.list(include_removed=args.all)
            _emit(rows, args.json, ("id", "role", "status", "health", "signed"))
        elif action == "status":
            result = manager.status(args.id)
            if args.check:
                result = manager.health_check(args.id, actor=actor)
            _emit(result, args.json, ("id", "installed", "enabled", "runtime", "health", "signed"))
        else:  # pragma: no cover - argparse 已限制
            raise AuthError(400, "未知子命令")
        return 0
    except AuthError as exc:
        print(json.dumps({"error": exc.message, "code": exc.status}, ensure_ascii=False), file=sys.stderr)
        return 3 if exc.status == 409 else 1
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc), "code": 1}, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        close_conn()


if __name__ == "__main__":
    sys.exit(main())
