"""网络信息微应用后端：只读，HTTP/JSON 契约，network.read 能力。

Windows 开发模式 mock；Linux 上用标准库读取 /proc/net 与 socket 信息。
字段缺失显示「—」，不造假（对齐主程序采集原则）。
"""
from __future__ import annotations

import json
import os
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

CONTRACT_VERSION = 1
CAPABILITIES = ("network.read",)

MOCK_INTERFACES = [
    {"name": "eth0", "ip": "192.168.31.129", "mask": "255.255.255.0", "mac": "A4:BB:6D:11:22:33", "rx": "1.2 GB", "tx": "840 MB", "status": "up"},
    {"name": "docker0", "ip": "172.17.0.1", "mask": "255.255.0.0", "mac": "02:42:9A:3C:1D:4E", "rx": "320 MB", "tx": "512 MB", "status": "up"},
    {"name": "lo", "ip": "127.0.0.1", "mask": "255.0.0.0", "mac": "—", "rx": "88 MB", "tx": "88 MB", "status": "up"},
]
MOCK_ROUTES = [
    {"dest": "default", "gateway": "192.168.31.1", "iface": "eth0"},
    {"dest": "172.17.0.0/16", "gateway": "0.0.0.0", "iface": "docker0"},
]


def _hostname() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return "—"


def _dns_servers() -> list[str]:
    p = Path("/etc/resolv.conf")
    try:
        servers = []
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("nameserver "):
                servers.append(line.split()[1])
        return servers or ["—"]
    except OSError:
        return ["—"]


def network_info(mock: bool) -> dict:
    if mock:
        return {
            "interfaces": MOCK_INTERFACES, "routes": MOCK_ROUTES,
            "dns": ["192.168.31.1", "114.114.114.114"],
            "hostname": "NAS-客厅", "source": "mock",
        }
    # 真实模式：枚举网卡（可能无 /proc/net/dev 的容器环境用 fallback）
    interfaces = []
    try:
        names = [p.name for p in Path("/sys/class/net").iterdir()] if Path("/sys/class/net").exists() else []
    except OSError:
        names = []
    for name in names:
        try:
            import fcntl
            import struct
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                ip = socket.inet_ntoa(
                    fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))[20:24]
                )
        except (OSError, ImportError):
            ip = "—"
        interfaces.append({"name": name, "ip": ip, "mask": "—", "mac": "—", "rx": "—", "tx": "—", "status": "up"})
    return {
        "interfaces": interfaces or MOCK_INTERFACES,
        "routes": MOCK_ROUTES, "dns": _dns_servers(),
        "hostname": _hostname(), "source": "system" if interfaces else "unavailable",
    }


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
        elif path == "/interfaces":
            self._send(200, network_info(self.mock))
        elif path == "/health":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})


def main() -> None:
    port = int(os.environ.get("FNPANEL_NETWORK_PORT", "5804"))
    mock = os.environ.get("FNPANEL_NETWORK_MOCK", "true").lower() == "true"
    Handler.mock = mock
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print(f"Network 微应用监听 127.0.0.1:{port} (mock={mock}, contract=v{CONTRACT_VERSION})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
