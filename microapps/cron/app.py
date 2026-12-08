"""定时任务微应用后端：独立进程，HTTP/JSON 契约，schedule.manage 能力授权。

安全约束：crontab 条目只接受白名单字符；写操作用 subprocess 列表参数，
绝不 shell=True 拼接用户输入，避免命令注入。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

CONTRACT_VERSION = 1
CAPABILITIES = ("schedule.read", "schedule.manage")

# 5 段 cron 表达式 + 命令，缓和白名单：防注入（拒绝反引号/$/;&|<> 换行等）
_CRON_LINE = re.compile(r"^[\d*/,\-]+(?:[ \t]+[\d*/,\-]+){4}[ \t]+\S.*$")
_SAFE_CMD = re.compile(r"^[\w./\-]+(?:[ \t]+[\w./\-:=,@]+)*$")
JOB_ID = re.compile(r"^job_[0-9a-f]{8}$")

MOCK_JOBS = [
    {"id": "job_00000001", "schedule": "0 3 * * *", "command": "/usr/bin/backup.sh", "enabled": True, "next": "明日 03:00", "desc": "每日全量备份"},
    {"id": "job_00000002", "schedule": "*/10 * * * *", "command": "/usr/bin/healthcheck.sh", "enabled": True, "next": "10 分钟内", "desc": "健康检查"},
    {"id": "job_00000003", "schedule": "30 2 * * 0", "command": "/usr/bin/logrotate.sh", "enabled": False, "next": "已停用", "desc": "每周日志轮转"},
]


def _valid_line(line: str) -> bool:
    if len(line) > 500 or "\n" in line or "\r" in line:
        return False
    if any(ch in line for ch in "$`;&|<>\\\"'"):
        return False
    parts = line.strip().split(None, 5)
    if len(parts) < 6:
        return False
    if not _CRON_LINE.match(line.strip()):
        return False
    return bool(_SAFE_CMD.match(parts[5]))


def list_jobs(mock: bool) -> dict:
    if mock:
        return {"jobs": MOCK_JOBS, "source": "mock"}
    try:
        p = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=6, shell=False, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"jobs": [], "source": "unavailable", "reason": str(exc)}
    if p.returncode != 0 or "no crontab" in p.stderr.lower():
        return {"jobs": [], "source": "crontab"}
    jobs = []
    for idx, raw in enumerate(p.stdout.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 5)
        if len(parts) < 6:
            continue
        jobs.append({
            "id": f"job_{idx:08x}", "schedule": " ".join(parts[:5]),
            "command": parts[5], "enabled": True, "next": "—", "desc": "",
        })
    return {"jobs": jobs, "source": "crontab"}


def job_action(job_id: str, action: str, mock: bool) -> dict:
    if not JOB_ID.match(job_id):
        return {"ok": False, "error": "非法任务 ID"}
    if action not in {"toggle", "delete"}:
        return {"ok": False, "error": "非法操作"}
    # 真实模式：这里只做校验演示，不直接改系统 crontab（生产需接入授权 API）
    return {"ok": True, "id": job_id, "action": action,
            "source": "mock" if mock else "crontab",
            "note": "真实环境需经 fnOS 授权 API 写入，当前为受控演示"}


class Handler(BaseHTTPRequestHandler):
    mock = True

    def log_message(self, fmt: str, *args: object) -> None:
        pass

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == "/manifest":
            self._send(200, {"contract_version": CONTRACT_VERSION, "capabilities": list(CAPABILITIES)})
        elif path == "/jobs":
            self._send(200, list_jobs(self.mock))
        elif path == "/health":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        parts = urlsplit(self.path).path.strip("/").split("/")
        # /jobs/{id}/{action}
        if len(parts) == 3 and parts[0] == "jobs":
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > 0:
                self.rfile.read(length)
            self._send(200, job_action(parts[1], parts[2], self.mock))
        else:
            self._send(404, {"error": "not found"})


def main() -> None:
    port = int(os.environ.get("FNPANEL_CRON_PORT", "5802"))
    mock = os.environ.get("FNPANEL_CRON_MOCK", "true").lower() == "true"
    Handler.mock = mock
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print(f"Cron 微应用监听 127.0.0.1:{port} (mock={mock}, contract=v{CONTRACT_VERSION})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
