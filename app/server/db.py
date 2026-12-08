"""SQLite WAL 存储：线程本地连接，写操作串行化，定期清理。

v0.4 增量迁移原则：只 ADD COLUMN / CREATE TABLE IF NOT EXISTS，
不删除、不改写既有列，保证旧版本安装可原地升级并随时回退代码。
"""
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
    local_username TEXT UNIQUE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'viewer',
    status TEXT NOT NULL DEFAULT 'active',
    auth_source TEXT NOT NULL DEFAULT 'gateway',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    assigned_by TEXT,
    assigned_at TEXT
);
CREATE TABLE IF NOT EXISTS local_credential (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    panel_user_id INTEGER NOT NULL,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    iterations INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT 'viewer',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(panel_user_id) REFERENCES panel_user(id)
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
    auth_source TEXT NOT NULL DEFAULT 'gateway',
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
    installed_at TEXT NOT NULL,
    -- v0.6 生命周期三维状态：installed / enabled / runtime（正交）
    installed INTEGER NOT NULL DEFAULT 1,
    runtime TEXT NOT NULL DEFAULT 'stopped',
    role TEXT NOT NULL DEFAULT 'feature',
    health TEXT NOT NULL DEFAULT 'ok',
    package_path TEXT NOT NULL DEFAULT '',
    signed INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS plugin_quarantine (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plugin_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    source TEXT NOT NULL,
    size_label TEXT NOT NULL DEFAULT '',
    ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS backup_task (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    source_path TEXT NOT NULL,
    target_path TEXT NOT NULL,
    strategy TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_result TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS proxy_site (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    host TEXT NOT NULL UNIQUE,
    backend TEXT NOT NULL,
    cert_status TEXT NOT NULL DEFAULT 'none',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS host_node (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    address TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'offline',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS license (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    code_hash TEXT NOT NULL DEFAULT '',
    plan TEXT NOT NULL DEFAULT '',
    activated_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT ''
);
INSERT OR IGNORE INTO license(id) VALUES (1);
"""

# 旧库升级所需列：表名 -> [(列名, 列定义)]
MIGRATIONS: dict[str, tuple[tuple[str, str], ...]] = {
    # SQLite 不允许 ALTER TABLE ADD COLUMN UNIQUE：先加普通列，再用唯一索引约束。
    "panel_user": (
        ("local_username", "TEXT"),
        ("auth_source", "TEXT NOT NULL DEFAULT 'gateway'"),
    ),
    "audit_log": (("auth_source", "TEXT NOT NULL DEFAULT 'gateway'"),),
    # v0.6：plugin_state 升级为三维状态；旧行按“已安装 + 之前的 enabled”迁移。
    "plugin_state": (
        ("installed", "INTEGER NOT NULL DEFAULT 1"),
        ("runtime", "TEXT NOT NULL DEFAULT 'stopped'"),
        ("role", "TEXT NOT NULL DEFAULT 'feature'"),
        ("health", "TEXT NOT NULL DEFAULT 'ok'"),
        ("package_path", "TEXT NOT NULL DEFAULT ''"),
        ("signed", "INTEGER NOT NULL DEFAULT 1"),
        ("updated_at", "TEXT NOT NULL DEFAULT ''"),
    ),
}

# 审计保留期分类：用户与系统账号类 180 天，其余 90 天（规划 §3.4）
LONG_RETENTION_ACTIONS = (
    "role_assigned", "user_deactivated", "user_activated", "user_first_seen",
    "auth_conflict", "system_account_", "local_account_",
)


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


def _migrate(settings: Settings) -> None:
    """幂等增量迁移：仅为缺失的表/列补结构，绝不覆盖既有数据。"""
    conn = get_conn(settings)
    for table, columns in MIGRATIONS.items():
        existing = {
            row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if not existing:  # 旧库还没有这张表，SCHEMA 会创建完整版本
            continue
        for name, definition in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    conn.commit()


def bootstrap(settings: Settings) -> None:
    conn = get_conn(settings)
    conn.executescript(SCHEMA)
    conn.commit()
    _migrate(settings)
    # SCHEMA 中 UNIQUE 约束仅对新库生效；旧库升级后由唯一索引补齐，
    # 已有重复数据时不让索引创建失败影响启动（保留数据，记录冲突由业务层处理）。
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_panel_user_local_username "
            "ON panel_user(local_username)"
        )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()


def purge_old(settings: Settings) -> None:
    """按分类保留期清理指标与审计，防止无限增长。"""
    with write_tx(settings) as conn:
        metric_cut = (datetime.now(timezone.utc) - timedelta(days=settings.metric_retention_days)).isoformat()
        short_cut = (datetime.now(timezone.utc) - timedelta(days=settings.audit_retention_days)).isoformat()
        long_cut = (datetime.now(timezone.utc) - timedelta(days=180)).isoformat()
        conn.execute("DELETE FROM metric_sample WHERE ts < ?", (metric_cut,))
        # 长保留动作：用前缀匹配覆盖 system_account_* 等动态动作名
        clauses = " OR ".join("action = ?" for _ in LONG_RETENTION_ACTIONS)
        params: list[str] = list(LONG_RETENTION_ACTIONS)
        long_clause = " OR ".join("action LIKE ?" for _ in LONG_RETENTION_ACTIONS)
        params.extend(f"{name}%" for name in LONG_RETENTION_ACTIONS)
        conn.execute(
            f"DELETE FROM audit_log WHERE ts < ? AND NOT ({clauses} OR {long_clause})",
            [short_cut, *params],
        )
        # 长保留动作超过 180 天同样清理（避免无限增长）
        conn.execute(
            f"DELETE FROM audit_log WHERE ts < ? AND ({clauses} OR {long_clause})",
            [long_cut, *params],
        )
