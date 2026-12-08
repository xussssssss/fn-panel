"""pytest fixtures：临时数据目录与隔离的 Settings 实例。"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from app.server import db, rbac
from app.server.config import Settings


@pytest.fixture
def settings() -> Settings:
    with tempfile.TemporaryDirectory(prefix="fnpanel-test-") as tmp:
        cfg = Settings(
            data_dir=Path(tmp), socket_path=None, host="127.0.0.1", port=0,
            dev_mode=True, mock_data=True, metrics_interval=0.05,
            audit_retention_days=90, metric_retention_days=30,
            static_dir=Path(__file__).resolve().parents[1] / "app" / "www",
        )
        db.bootstrap(cfg)
        rbac.ensure_rules(cfg)
        yield cfg
        db.close_conn()
