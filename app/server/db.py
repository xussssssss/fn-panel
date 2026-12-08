"""SQLite WAL 存储：线程本地连接，写操作串行化，定期清理。"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from .config import Settings

_local = threading.local()
_write_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS panel_user (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fnos_userid TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'viewer',
    status TEXT NOT NULL DEFAULT 'active',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    assigned_by TEXT,
    assigned_at TEXT
);
CREATE TABLE IF NOT EXISTS role_permission (
    role TEXT NOT NULL,
    permission TEXT NOT NULL,
    granted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (role, permission)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    actor_name TEXT,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    result TEXT NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
CREATE TABLE IF NOT EXISTS metric_sample (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    cpu REAL, mem REAL, disk REAL, net_rx REAL, net_tx REAL
);
CREATE INDEX IF NOT EXISTS idx_metric_ts ON metric_sample(ts);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plugin_state (
    plugin_id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    installed_at TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_conn(settings: Settings) -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = connect(settings.db_path)
        _local.conn = conn
    return conn


def close_conn() -> None:
    conn = getattr(_local, "conn", None)
    if conn is not None:
        conn.close()
        _local.conn = None


@contextmanager
def write_tx(settings: Settings) -> Iterator[sqlite3.Connection]:
    """所有写操作走同一把锁，避免 WAL 锁竞争。"""
    with _write_lock:
        conn = get_conn(settings)
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def bootstrap(settings: Settings) -> None:
    conn = get_conn(settings)
    conn.executescript(SCHEMA)
    conn.commit()


def purge_old(settings: Settings) -> None:
    """按保留期清理指标与审计，防止无限增长。"""
    with write_tx(settings) as conn:
        metric_cut = (datetime.now(timezone.utc) - timedelta(days=settings.metric_retention_days)).isoformat()
        audit_cut = (datetime.now(timezone.utc) - timedelta(days=settings.audit_retention_days)).isoformat()
        conn.execute("DELETE FROM metric_sample WHERE ts < ?", (metric_cut,))
        conn.execute("DELETE FROM audit_log WHERE ts < ?", (audit_cut,))
