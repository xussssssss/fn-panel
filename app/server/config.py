"""配置与路径解析：全部来自环境变量或默认值，禁止硬编码凭据。"""
from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "fnpanel"
PANEL_VERSION = "0.1.0-alpha"


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    socket_path: Path | None
    host: str
    port: int
    dev_mode: bool
    mock_data: bool
    metrics_interval: float
    audit_retention_days: int
    metric_retention_days: int
    static_dir: Path
    gateway_prefix: str = "/app/fnpanel"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "fnpanel.db"

    @classmethod
    def from_env(cls) -> "Settings":
        # 优先使用飞牛运行时注入的 TRIM_PKGVAR，回退到包内 data 目录
        raw_data = os.environ.get("FNPANEL_DATA_DIR") or os.environ.get("TRIM_PKGVAR")
        data_dir = Path(raw_data).expanduser() if raw_data else Path(__file__).resolve().parents[2] / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        raw_socket = os.environ.get("FNPANEL_SOCKET")
        socket_path = Path(raw_socket) if raw_socket else None

        # 开发环境：Windows 或显式开启 FNPANEL_DEV_MODE，使用 TCP + mock 数据
        is_windows = platform.system() == "Windows"
        dev_mode = _env_bool("FNPANEL_DEV_MODE", default=is_windows)
        mock_data = _env_bool("FNPANEL_MOCK_DATA", default=is_windows)
        host = os.environ.get("FNPANEL_HOST", "127.0.0.1")
        port = int(os.environ.get("FNPANEL_PORT", "8080"))

        return cls(
            data_dir=data_dir,
            socket_path=socket_path,
            host=host,
            port=port,
            dev_mode=dev_mode,
            mock_data=mock_data,
            metrics_interval=float(os.environ.get("FNPANEL_METRICS_INTERVAL", "1.0")),
            audit_retention_days=int(os.environ.get("FNPANEL_AUDIT_DAYS", "90")),
            metric_retention_days=int(os.environ.get("FNPANEL_METRIC_DAYS", "30")),
            static_dir=Path(__file__).resolve().parents[1] / "www",
            gateway_prefix=os.environ.get("FNPANEL_GATEWAY_PREFIX", "/app/fnpanel").rstrip("/"),
        )


def runtime_info() -> dict:
    """主机基础信息；容器视角下字段可能缺失，统一用兜底值。"""
    return {
        "hostname": os.uname().nodename if hasattr(os, "uname") else platform.node(),
        "fnos_version": os.environ.get("TRIM_SYS_VERSION", "开发环境"),
        "arch": os.environ.get("TRIM_SYS_ARCH", platform.machine()),
        "kernel": platform.release(),
        "panel_version": PANEL_VERSION,
        "python": sys.version.split()[0],
        "platform": platform.system(),
    }
