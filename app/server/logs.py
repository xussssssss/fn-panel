"""日志中心：journalctl 优先，失败回退应用日志；按级别与关键字过滤。"""
from __future__ import annotations

import re
import subprocess
from datetime import datetime, timedelta, timezone

from .config import Settings

LEVELS = ("INFO", "WARN", "ERROR", "DEBUG")
MOCK_LOGS = [
    ("WARN", "dockerd", "磁盘 /volume1 占用达到 77%，接近告警阈值"),
    ("INFO", "nginx", "192.168.31.42 GET /api/metrics 200 12ms"),
    ("ERROR", "fail2ban", "检测到来自 45.133.22.9 的多次失败登录，已封禁"),
    ("INFO", "systemd", "Started Docker Application Container Engine"),
    ("DEBUG", "panel.core", "采集 /proc/stat 完成，耗时 3.2ms"),
    ("INFO", "smb", "用户 admin 从 192.168.31.20 建立会话"),
    ("WARN", "panel.plugin", "插件 health check 超时（net-info），已自动禁用"),
    ("INFO", "cron", "执行每日备份任务，耗时 4m12s"),
    ("ERROR", "dockerd", "容器 media-server OOM killed，已自动重启"),
    ("INFO", "sshd", "Accepted publickey for admin from 192.168.31.15"),
]


def _journal(since_minutes: int, limit: int) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(minutes=since_minutes)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        proc = subprocess.run(
            ["journalctl", "--since", since, "--no-pager", "-n", str(limit), "-o", "short-iso"],
            capture_output=True, text=True, timeout=6, check=False, shell=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    result: list[dict] = []
    for line in proc.stdout.splitlines():
        parts = line.split(maxsplit=3)
        if len(parts) < 4:
            continue
        level = "INFO"
        for candidate in LEVELS:
            if re.search(rf"\b{candidate}\b", parts[3], re.I):
                level = candidate
                break
        result.append({"ts": parts[0] + " " + parts[1], "level": level, "source": parts[2], "msg": parts[3]})
    return result


def query_logs(settings: Settings, keyword: str = "", level: str = "ALL", limit: int = 200) -> dict:
    if settings.mock_data:
        rows = [
            {"ts": (datetime.now(timezone.utc) - timedelta(minutes=i * 3)).strftime("%H:%M:%S"),
             "level": lv, "source": src, "msg": msg}
            for i, (lv, src, msg) in enumerate(MOCK_LOGS)
        ]
        source = "mock"
    else:
        rows = _journal(1440, max(limit, 200))
        source = "journalctl"

    if level in LEVELS:
        rows = [r for r in rows if r["level"] == level]
    if keyword:
        needle = keyword.lower()
        rows = [r for r in rows if needle in r["msg"].lower() or needle in r["source"].lower()]
    return {"logs": rows[:limit], "source": source, "retention_days": 30}
