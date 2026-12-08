"""systemd 服务管理：subprocess 列表模式，禁止 shell 拼接；5s 超时以后端结果为准。"""
from __future__ import annotations

import re
import subprocess
from typing import Callable

from .audit import record
from .auth import AuthError, User
from .config import Settings

SERVICE_NAME = re.compile(r"^[A-Za-z0-9@._-]+\.service$")

DESCRIPTIONS = {
    "ssh.service": "OpenSSH 安全终端",
    "nginx.service": "Web 服务器 / 反向代理",
    "docker.service": "Docker 容器引擎",
    "smb.service": "Samba 文件共享",
    "cron.service": "定时任务调度",
    "fail2ban.service": "登录防护",
    "rsyncd.service": "远程同步服务",
    "plexmediaserver.service": "影音媒体服务",
}

MOCK_SERVICES = [
    {"name": name, "desc": desc, "active": i < 5 or name == "plexmediaserver.service", "enabled": i < 5}
    for i, (name, desc) in enumerate(DESCRIPTIONS.items())
]


def _run(args: list[str], timeout: float = 5.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, check=False, shell=False
        )
        return proc.returncode, proc.stdout.strip() or proc.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "操作超时，请到终端确认，以后端查询结果为准"
    except (OSError, ValueError) as exc:
        return 1, f"无法执行 systemctl：{exc}"


def list_services(settings: Settings) -> dict:
    if settings.mock_data:
        return {"services": MOCK_SERVICES, "source": "mock"}
    code, out = _run(["systemctl", "list-units", "--type=service", "--all", "--no-pager", "--plain"])
    if code != 0:
        return {"services": [], "source": "unavailable", "reason": out}
    services: list[dict] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4 or not parts[0].endswith(".service"):
            continue
        name = parts[0]
        services.append({
            "name": name,
            "desc": DESCRIPTIONS.get(name, parts[4] if len(parts) > 4 else ""),
            "active": parts[2] == "active",
            "enabled": parts[3] in {"enabled", "static", "indirect"},
        })
    return {"services": services[:60], "source": "systemctl"}


def service_action(settings: Settings, name: str, action: str, actor: User) -> dict:
    if not SERVICE_NAME.fullmatch(name):
        raise AuthError(400, "非法服务名")
    if action not in {"start", "stop", "restart"}:
        raise AuthError(400, "非法操作")

    if settings.mock_data:
        result = "success"
        message = f"{name} 已{ {'start': '启动', 'stop': '停止', 'restart': '重启'}[action] }"
    else:
        code, out = _run(["systemctl", action, name])
        # 以后端查询为准，不信任前端乐观状态
        qcode, qout = _run(["systemctl", "is-active", name])
        active = qcode == 0 and qout.strip() == "active"
        if action == "stop":
            result = "success" if not active else "pending"
        else:
            result = "success" if active else "pending"
        message = out or ("操作已提交，请稍后刷新确认" if result == "pending" else "操作完成")

    record(settings, actor.fnos_userid, "service.control", f"{name}:{action}", result, actor.display_name, message)
    return {"name": name, "action": action, "result": result, "message": message, "active": _mock_active(name, action) if settings.mock_data else None}


def _mock_active(name: str, action: str) -> bool:
    return action != "stop"
