"""采集层：字段兜底、mock 模式不造假、健康度只在有数据时计算。"""
from __future__ import annotations

from app.server import collectors
from app.server.config import Settings


def test_mock_metrics_complete(settings: Settings) -> None:
    data = collectors.collect(settings, 1)
    assert data["mock"] is True
    for key in ("cpu", "mem", "disks", "network", "temperature", "load", "uptime", "host", "ts"):
        assert key in data, f"缺少字段 {key}"
    assert data["mem"]["total"] > 0
    assert all(0 <= d["percent"] <= 100 for d in data["disks"])


def test_mem_info_nonnegative(settings: Settings) -> None:
    info = collectors.memory_info()
    if info["total"] is not None:
        assert info["used"] is not None and info["used"] >= 0
        assert 0 <= info["percent"] <= 100
