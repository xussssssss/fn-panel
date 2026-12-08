"""WOL 网络唤醒微应用后端：独立进程，HTTP/JSON 契约，wol.send 能力授权。

真实模式通过 UDP 广播发送魔术包（标准 WOL 协议），MAC 严格校验格式。
"""
from __future__ import annotations

import json
import os
import re
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

CONTRACT_VERSION = 1
CAPABILITIES = ("network.read", "wol.send")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")

MOCK_DEVICES = [
    {"mac": "A4:BB:6D:11:22:33", "name": "客厅 NAS", "ip": "192.168.31.129", "online": True},
    {"mac": "B8:27:EB:44:55:66", "name": "书房树莓派", "ip": "192.168.31.42", "online": False},
    {"mac": "00:1A:2B:3C:4D:5E", "name": "工作电脑", "ip": "—", "online": False},
]


def list_devices(mock: bool) -> dict:
    return {"devices": MOCK_DEVICES, "source": "mock" if mock else "config"}


def wake(mac: str, mock: bool) -> dict:
    if not MAC_RE.match(mac):
        return {"ok": False, "error": "MAC 地址格式非法"}
    if mock:
        return {"ok": True, "mac": mac, "source": "mock", "note": "演示模式，未发送真实魔术包"}
    # 标准 WOL 魔术包：6 字节 0xFF + MAC 重复 16 次
    try:
        payload = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.sendto(payload, ("255.255.255.255", 9))
        return {"ok": True, "mac": mac, "source": "broadcast"}
    except OSError as exc:
        return {"ok": False, "error": f"发送失败: {exc}"}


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
        elif path == "/devices":
            self._send(200, list_devices(self.mock))
        elif path == "/health":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        parts = urlsplit(self.path).path.strip("/").split("/")
        # /devices/{mac}/wake
        if len(parts) == 3 and parts[0] == "devices" and parts[2] == "wake":
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > 0:
                self.rfile.read(length)
            self._send(200, wake(parts[1], self.mock))
        else:
            self._send(404, {"error": "not found"})


def main() -> None:
    port = int(os.environ.get("FNPANEL_WOL_PORT", "5803"))
    mock = os.environ.get("FNPANEL_WOL_MOCK", "true").lower() == "true"
    Handler.mock = mock
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print(f"WOL 微应用监听 127.0.0.1:{port} (mock={mock}, contract=v{CONTRACT_VERSION})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
