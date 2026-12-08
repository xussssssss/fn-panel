"""Docker 示范微应用后端：独立进程，HTTP/JSON 契约，经 docker.manage 能力授权。"""
from __future__ import annotations

import json
import os
import platform
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

CONTRACT_VERSION = 1
CAPABILITIES = ("metrics.read", "docker.manage")

MOCK_CONTAINERS = [
    {"name": "nginx-proxy", "image": "nginx:alpine", "status": "running", "ports": "80→80, 443→443", "cpu": "1.2%", "mem": "86 MB"},
    {"name": "media-server", "image": "jellyfin/jellyfin", "status": "running", "ports": "8096→8096", "cpu": "6.8%", "mem": "1.2 GB"},
    {"name": "mysql-db", "image": "mysql:8.0", "status": "running", "ports": "3306→3306", "cpu": "2.1%", "mem": "640 MB"},
    {"name": "redis-cache", "image": "redis:7-alpine", "status": "running", "ports": "6379→6379", "cpu": "0.4%", "mem": "48 MB"},
    {"name": "portainer", "image": "portainer/portainer", "status": "running", "ports": "9000→9000", "cpu": "0.9%", "mem": "120 MB"},
    {"name": "backup-tool", "image": "restic/restic", "status": "stopped", "ports": "—", "cpu": "0%", "mem": "0 MB"},
]


def _docker(args: list[str], timeout: float = 6.0) -> tuple[int, str]:
    try:
        p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, shell=False, check=False)
        return p.returncode, p.stdout.strip() or p.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def list_containers(mock: bool) -> dict:
    if mock:
        return {"containers": MOCK_CONTAINERS, "source": "mock"}
    code, out = _docker(["ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}"])
    if code != 0:
        return {"containers": [], "source": "unavailable", "reason": out}
    containers = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        containers.append({
            "name": parts[0], "image": parts[1],
            "status": "running" if parts[2].startswith("Up") else "stopped",
            "ports": parts[3] if len(parts) > 3 else "—",
            "cpu": "—", "mem": "—",
        })
    return {"containers": containers, "source": "docker"}


def container_action(name: str, action: str, mock: bool) -> dict:
    if not name or not all(c.isalnum() or c in "-_" for c in name):
        return {"ok": False, "error": "非法容器名"}
    if action not in {"start", "stop", "restart"}:
        return {"ok": False, "error": "非法操作"}
    if not mock:
        code, out = _docker([action, name])
        if code != 0:
            return {"ok": False, "error": out}
    return {"ok": True, "name": name, "action": action, "source": "mock" if mock else "docker"}


class Handler(BaseHTTPRequestHandler):
    mock = True

    def log_message(self, fmt: str, *args: object) -> None:
        pass

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == "/manifest":
            self._send(200, {"contract_version": CONTRACT_VERSION, "capabilities": list(CAPABILITIES)})
        elif path == "/containers":
            self._send(200, list_containers(self.mock))
        elif path == "/health":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        parts = path.strip("/").split("/")
        # /containers/{name}/{action}
        if len(parts) == 3 and parts[0] == "containers":
            self._send(200, container_action(parts[1], parts[2], self.mock))
        else:
            self._send(404, {"error": "not found"})


def main() -> None:
    port = int(os.environ.get("FNPANEL_DOCKER_PORT", "5801"))
    mock = os.environ.get("FNPANEL_DOCKER_MOCK", "true").lower() == "true"
    Handler.mock = mock
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print(f"Docker 微应用监听 127.0.0.1:{port} (mock={mock}, contract=v{CONTRACT_VERSION})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
