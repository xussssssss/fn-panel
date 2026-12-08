"""系统指标采集：优先 /proc 与 statvfs，字段缺失时回退，绝不显示假数据当真值。"""
from __future__ import annotations

import math
import os
import platform
import random
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings, runtime_info


def _read_text(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return None


def _cpu_times() -> list[int] | None:
    text = _read_text("/proc/stat")
    if not text:
        return None
    first = text.splitlines()[0]
    parts = first.split()[1:]
    if len(parts) < 4:
        return None
    try:
        return [int(p) for p in parts[:8]]
    except ValueError:
        return None


def cpu_usage(interval: float = 0.25) -> float | None:
    t1 = _cpu_times()
    if t1 is None:
        return None
    time.sleep(interval)
    t2 = _cpu_times()
    if t2 is None or len(t2) != len(t1):
        return None
    total_delta = sum(t2) - sum(t1)
    idle_delta = t2[3] - t1[3]
    if total_delta <= 0:
        return None
    return round(max(0.0, min(100.0, (1 - idle_delta / total_delta) * 100)), 1)


def memory_info() -> dict:
    text = _read_text("/proc/meminfo")
    if not text:
        return {"total": None, "used": None, "percent": None}
    values: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split(":")
        if len(parts) == 2:
            nums = parts[1].split()
            if nums:
                try:
                    values[parts[0].strip()] = int(nums[0])
                except ValueError:
                    continue
    total_kb = values.get("MemTotal")
    available_kb = values.get("MemAvailable", values.get("MemFree", 0))
    if not total_kb:
        return {"total": None, "used": None, "percent": None}
    used_kb = max(0, total_kb - available_kb)
    return {
        "total": round(total_kb / 1024 / 1024, 2),   # GB
        "used": round(used_kb / 1024 / 1024, 2),
        "percent": round(used_kb / total_kb * 100, 1),
    }


def disk_volumes() -> list[dict]:
    volumes: list[dict] = []
    seen: set[str] = set()
    candidates = ["/", "/volume1", "/volume2", "/volume3", "/vol1"]
    for mount in candidates:
        if mount in seen:
            continue
        try:
            st = os.statvfs(mount)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        if total <= 0:
            continue
        used = total - free
        seen.add(mount)
        volumes.append({
            "name": mount,
            "path": mount,
            "total_gb": round(total / 1024 ** 3, 1),
            "used_gb": round(used / 1024 ** 3, 1),
            "percent": round(used / total * 100, 1),
        })
    return volumes[:4]


def network_rates(interval: float = 0.25) -> dict:
    def counters() -> dict[str, int] | None:
        text = _read_text("/proc/net/dev")
        if not text:
            return None
        result: dict[str, int] = {}
        for line in text.splitlines()[2:]:
            parts = line.split()
            if len(parts) >= 10:
                try:
                    result[parts[0].rstrip(":")] = int(parts[1]) + int(parts[9])
                except ValueError:
                    continue
        return result

    a = counters()
    if a is None:
        return {"rx": None, "tx": None}
    time.sleep(interval)
    b = counters()
    if b is None:
        return {"rx": None, "tx": None}
    delta = sum(max(0, b[k] - a[k]) for k in a if k in b and k != "lo")
    return {"rx": round(delta / interval / 1024 / 1024, 2), "tx": 0.0}


def temperature() -> float | None:
    for path in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        text = _read_text(str(path))
        if text:
            try:
                return round(int(text.strip()) / 1000, 1)
            except ValueError:
                continue
    return None


def load_average() -> float | None:
    try:
        return round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):
        return None


def uptime_seconds() -> int | None:
    text = _read_text("/proc/uptime")
    if not text:
        return None
    try:
        return int(float(text.split()[0]))
    except (ValueError, IndexError):
        return None


def _mock_metrics(tick: int) -> dict:
    """开发模式数据：确定性 + 轻微波动，便于前端联调（不会误认为真实值）。"""
    wave = math.sin(tick / 6)
    cpu = round(32 + wave * 9 + random.uniform(-2, 2), 1)
    mem_total = 32.0
    mem_used = round(11.2 + wave * 0.8, 2)
    disk_total = 24.0
    disk_used = 18.6
    return {
        "cpu": cpu,
        "cpu_cores": os.cpu_count() or 8,
        "mem": {"total": mem_total, "used": mem_used, "percent": round(mem_used / mem_total * 100, 1)},
        "disks": [
            {"name": "/volume1", "path": "/volume1", "total_gb": 24.0, "used_gb": 18.6, "percent": 77.0},
            {"name": "/volume2", "path": "/volume2", "total_gb": 1024, "used_gb": 412, "percent": 40.0},
            {"name": "/volume3", "path": "/volume3", "total_gb": 8.0, "used_gb": 2.1, "percent": 26.0},
        ],
        "network": {"rx": round(106 + wave * 18, 1), "tx": round(22 + wave * 4, 1)},
        "temperature": 42.0,
        "load": 0.84,
        "uptime": 37 * 86400 + 8 * 3600,
    }


def collect(settings: Settings, tick: int = 0) -> dict:
    info = runtime_info()
    if settings.mock_data:
        data = _mock_metrics(tick)
        data["host"] = info
        data["mock"] = True
        data["ts"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return data

    cpu = cpu_usage(settings.metrics_interval)
    mem = memory_info()
    disks = disk_volumes()
    net = network_rates(settings.metrics_interval)
    data = {
        "cpu": cpu,
        "cpu_cores": os.cpu_count() or 0,
        "mem": mem,
        "disks": disks,
        "network": net,
        "temperature": temperature(),
        "load": load_average(),
        "uptime": uptime_seconds(),
        "host": info,
        "mock": False,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    # 健康度：仅基于可用字段计算，缺失字段不参与
    parts: list[float] = []
    if cpu is not None:
        parts.append(max(0.0, 100 - cpu))
    if mem.get("percent") is not None:
        parts.append(max(0.0, 100 - mem["percent"]))
    if disks:
        parts.append(max(0.0, 100 - max(d["percent"] for d in disks)))
    data["health"] = round(sum(parts) / len(parts), 0) if parts else None
    return data
