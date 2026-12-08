"""审计日志：所有写操作必须落库，保留 90 天（用户/系统账号类 180 天）。"""
from __future__ import annotations

from .config import Settings
from .db import get_conn, utcnow, write_tx


def record(
    settings: Settings,
    actor_id: str,
    action: str,
    target: str,
    result: str,
    actor_name: str = "",
    detail: str = "",
    auth_source: str = "gateway",
) -> None:
    with write_tx(settings) as conn:
        conn.execute(
            "INSERT INTO audit_log(ts, actor_id, actor_name, auth_source, action, target, result, detail) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (utcnow(), actor_id, actor_name, auth_source, action, target, result, detail),
        )


def query(settings: Settings, limit: int = 100) -> list[dict]:
    rows = get_conn(settings).execute(
        "SELECT ts, actor_id, actor_name, auth_source, action, target, result, detail "
        "FROM audit_log ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
