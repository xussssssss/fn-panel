"""备份 / 快照：白名单命令 + 参数列表调用（禁止 shell=True）+ 全量审计。

退出码非 0 保留日志并告警；btrfs 快照需卷确实为 btrfs，否则明确拒绝。
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .auth import AuthError, User
from .config import Settings
from .db import get_conn, utcnow, write_tx

ALLOWED_BIN = {"rsync": "rsync", "tar": "tar", "btrfs": "btrfs"}
STRATEGY_BIN = {"daily": "rsync", "weekly": "tar", "snapshot": "btrfs"}


def _audit(settings: Settings, user: User, action: str, target: str, result: str, detail: str = "") -> None:
    from .audit import record
    record(settings, user.fnos_userid, action, target, result,
           user.display_name, detail, auth_source=user.auth_source)


def list_tasks(settings: Settings) -> dict:
    rows = get_conn(settings).execute(
        "SELECT id, name, source_path, target_path, strategy, enabled, last_result, created_at "
        "FROM backup_task ORDER BY id"
    ).fetchall()
    return {"tasks": [dict(r) for r in rows]}


def create_task(settings: Settings, body: dict, user: User) -> dict:
    name = str(body.get("name", "")).strip()
    source = str(body.get("source_path", "")).strip()
    target = str(body.get("target_path", "")).strip()
    strategy = str(body.get("strategy", "daily")).strip()
    if not name or not source or not target:
        raise AuthError(400, "名称、源路径与目标路径必填")
    if strategy not in STRATEGY_BIN:
        raise AuthError(400, "非法备份策略，仅支持 daily / weekly / snapshot")
    # 路径必须落在文件管理允许的根目录内，复用其穿越校验
    from .files import resolve_path
    source_path, target_path = resolve_path(settings, source), resolve_path(settings, target)
    with write_tx(settings) as conn:
        cur = conn.execute(
            "INSERT INTO backup_task(name, source_path, target_path, strategy, enabled, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (name, str(source_path), str(target_path), strategy, 1, utcnow()),
        )
        task_id = int(cur.lastrowid)
    _audit(settings, user, "backup.created", name, "success", strategy)
    return {"id": task_id, "name": name, "strategy": strategy, "status": "created"}


def toggle_task(settings: Settings, task_id: int, enabled: bool, user: User) -> dict:
    with write_tx(settings) as conn:
        row = conn.execute("SELECT name FROM backup_task WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise AuthError(404, "备份任务不存在")
        conn.execute("UPDATE backup_task SET enabled=? WHERE id=?", (int(enabled), task_id))
    _audit(settings, user, "backup.toggled", row["name"], "success", str(enabled))
    return {"id": task_id, "enabled": enabled}


def _is_btrfs(path: str) -> bool:
    try:
        mounts = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(" btrfs " in line and path in line for line in mounts.splitlines())


def run_task(settings: Settings, task_id: int, user: User) -> dict:
    row = get_conn(settings).execute(
        "SELECT * FROM backup_task WHERE id=?", (task_id,)
    ).fetchone()
    if row is None:
        raise AuthError(404, "备份任务不存在")
    if not row["enabled"]:
        raise AuthError(409, "备份任务已停用")

    strategy = row["strategy"]
    binary = os.environ.get(f"FNPANEL_BIN_{STRATEGY_BIN[strategy].upper()}", ALLOWED_BIN[STRATEGY_BIN[strategy]])
    if binary not in ALLOWED_BIN.values():
        raise AuthError(403, "备份命令不在白名单内")

    if strategy == "snapshot" and not _is_btrfs(row["source_path"]):
        _audit(settings, user, "backup.failed", row["name"], "failed", "source not btrfs")
        raise AuthError(409, "快照依赖 btrfs；当前源路径不是 btrfs 卷")

    if strategy == "daily":
        argv = [binary, "-a", row["source_path"] + "/", row["target_path"] + "/"]
    elif strategy == "weekly":
        argv = [binary, "-czf", str(Path(row["target_path"]) / f"{row['name']}.tar.gz"),
                "-C", str(Path(row["source_path"]).parent), Path(row["source_path"]).name]
    else:
        argv = [binary, "subvolume", "snapshot", "-r", row["source_path"], row["target_path"]]

    result = "success"
    detail = ""
    try:
        proc = subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=600, check=False)
        detail = (proc.stdout + proc.stderr)[-1000:]
        if proc.returncode != 0:
            result = "failed"
    except (OSError, subprocess.TimeoutExpired) as exc:
        result = "failed"
        detail = str(exc)[:1000]

    with write_tx(settings) as conn:
        conn.execute(
            "UPDATE backup_task SET last_result=? WHERE id=?",
            (f"{result} · {utcnow()}", task_id),
        )
    _audit(settings, user, "backup.completed", row["name"], result, detail)
    return {"id": task_id, "result": result, "detail": detail, "exit_ok": result == "success"}
