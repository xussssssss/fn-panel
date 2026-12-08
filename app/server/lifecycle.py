"""v0.6 生命周期内核：微应用四动作与三维状态的唯一实现。

设计约束（规划 v0.6 §3.2.2 / §3.5）：
- CLI 与 Web API 都调用同一个 LifecycleManager，任何微应用不得自行改写
  plugin_state；三条入口共用同一套状态机、非法转换拒绝与审计格式。
- 三维状态正交：installed(installed/removed)、enabled(enabled/disabled)、
  runtime(running/stopped)。用户可见状态由三维组合推导，不单独存储。
- 幂等动作不写审计；写动作一律写 audit_log，CLI 标记 auth_source=cli。
- 进程拉起是可选能力：仅当包落盘且 manifest 声明合法 entry 时由
  ProcessController 以 shell=False 启动；否则视为外部托管，health=ok。

兼容性：Python 3.9+（dataclasses / typing 均为 3.9 语法）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from . import audit, db, plugins
from .auth import AuthError
from .config import Settings
from .db import utcnow, write_tx

# 非法状态转换按 409 处理；CLI 映射为退出码 3
CONFLICT = 409


@dataclass(frozen=True)
class Actor:
    """调用者标识：Web 传 auth.User 转换而来，CLI 传 cli:<用户>。"""

    id: str
    name: str = ""
    auth_source: str = "cli"

    @classmethod
    def from_user(cls, user: Any) -> "Actor":
        return cls(user.fnos_userid, user.display_name, user.auth_source)

    @classmethod
    def from_cli(cls, name: str | None = None) -> "Actor":
        who = name or os.environ.get("USER") or os.environ.get("USERNAME") or "unknown"
        return cls(f"cli:{who}", who, "cli")


class ProcessController(Protocol):
    """进程宿主协议：真实拉起与健康检查由它承担，内核只负责状态机。"""

    def start(self, app_id: str, package_dir: Path, entry: str) -> None: ...
    def stop(self, app_id: str) -> None: ...
    def health(self, app_id: str) -> str: ...


class NoopController:
    """外部托管模式：不拉起进程，不持有 PID，健康视为 ok。"""

    def start(self, app_id: str, package_dir: Path, entry: str) -> None:
        return None

    def stop(self, app_id: str) -> None:
        return None

    def health(self, app_id: str) -> str:
        return "ok"


class LocalProcessController:
    """本地进程宿主：以 sys.executable 启动包内 entry，禁止 shell 拼接。"""

    def __init__(self) -> None:
        self._procs: dict[str, subprocess.Popen[bytes]] = {}

    def start(self, app_id: str, package_dir: Path, entry: str) -> None:
        if app_id in self._procs and self._procs[app_id].poll() is None:
            return
        target = (package_dir / entry).resolve()
        if not target.is_relative_to(package_dir.resolve()) or not target.is_file():
            raise AuthError(400, "微应用 entry 不在包目录内或不存在")
        self._procs[app_id] = subprocess.Popen(
            [sys.executable, str(target)], cwd=str(package_dir),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False,
        )

    def stop(self, app_id: str) -> None:
        proc = self._procs.pop(app_id, None)
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    def health(self, app_id: str) -> str:
        proc = self._procs.get(app_id)
        if proc is None:
            return "ok"  # 外部托管
        return "ok" if proc.poll() is None else "failed"


def load_manifest(package: str, *, timeout: float = 8.0) -> dict[str, Any]:
    """从本地目录 / .json / .fpk(tar.gz) / http(s) URL 读取微应用 manifest。"""
    source = package.strip()
    if not source:
        raise AuthError(400, "缺少包路径")

    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=timeout) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise AuthError(400, "URL 未返回 manifest 对象")
        return data

    path = Path(source).expanduser()
    if not path.exists():
        raise AuthError(404, "包路径不存在")

    if path.is_dir():
        # 兼容两种包格式：新包 manifest.json；现有官方包 manifest_meta.json。
        manifest_file = path / "manifest.json"
        if not manifest_file.is_file():
            manifest_file = path / "manifest_meta.json"
        if not manifest_file.is_file():
            raise AuthError(400, "包目录缺少 manifest.json / manifest_meta.json")
        raw = manifest_file.read_text(encoding="utf-8")
    elif path.suffix.lower() in {".fpk", ".tgz", ".gz"}:
        import tarfile

        with tarfile.open(path, "r:*") as tar:
            member = next((m for m in tar.getmembers() if m.name.endswith("manifest.json")), None)
            if member is None:
                raise AuthError(400, "包内缺少 manifest.json")
            handle = tar.extractfile(member)
            if handle is None:
                raise AuthError(400, "包内 manifest.json 不可读")
            raw = handle.read().decode("utf-8")
    elif path.suffix.lower() == ".json":
        raw = path.read_text(encoding="utf-8")
    else:
        raise AuthError(400, "不支持的包类型")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AuthError(400, "manifest 不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise AuthError(400, "manifest 必须是对象")
    return data


class LifecycleManager:
    """四动作 + 三维状态的唯一实现，CLI 与 Web 共用。"""

    VALID_ROLES = ("shell", "store", "feature")

    def __init__(self, settings: Settings, controller: ProcessController | None = None) -> None:
        self.cfg = settings
        self.controller: ProcessController = controller or NoopController()

    # ---------- 读取 ----------
    def _row(self, app_id: str) -> Any:
        return db.get_conn(self.cfg).execute(
            "SELECT plugin_id, installed, enabled, runtime, role, health, "
            "package_path, signed, installed_at, updated_at "
            "FROM plugin_state WHERE plugin_id=?",
            (app_id,),
        ).fetchone()

    def state(self, app_id: str) -> dict[str, Any] | None:
        row = self._row(app_id)
        return None if row is None else self._present(row)

    @staticmethod
    def _present(row: Any) -> dict[str, Any]:
        installed = bool(row["installed"])
        enabled = bool(row["enabled"])
        runtime = row["runtime"]
        if not installed:
            visible = "removed"
        elif not enabled:
            visible = "disabled"
        elif runtime == "running":
            visible = "running"
        else:
            visible = "stopped"
        return {
            "id": row["plugin_id"],
            "installed": installed,
            "enabled": enabled,
            "runtime": runtime if installed and enabled else "stopped",
            "role": row["role"],
            "health": row["health"],
            "signed": bool(row["signed"]),
            "package_path": row["package_path"],
            "installed_at": row["installed_at"],
            "updated_at": row["updated_at"],
            "status": visible,
        }

    def list(self, *, include_removed: bool = False) -> list[dict[str, Any]]:
        rows = db.get_conn(self.cfg).execute(
            "SELECT plugin_id, installed, enabled, runtime, role, health, "
            "package_path, signed, installed_at, updated_at FROM plugin_state "
            + ("" if include_removed else "WHERE installed=1 ")
            + "ORDER BY plugin_id"
        ).fetchall()
        return [self._present(row) for row in rows]

    def status(self, app_id: str) -> dict[str, Any]:
        state = self.state(app_id)
        if state is None:
            raise AuthError(404, "微应用不存在")
        return state

    def find_by_role(self, role: str) -> dict[str, Any] | None:
        """按 manifest 声明的角色查找入口微应用；角色不由主程序硬编码。"""
        row = db.get_conn(self.cfg).execute(
            "SELECT plugin_id, installed, enabled, runtime, role, health, "
            "package_path, signed, installed_at, updated_at FROM plugin_state "
            "WHERE role=? AND installed=1 ORDER BY plugin_id LIMIT 1",
            (role,),
        ).fetchone()
        return None if row is None else self._present(row)

    # ---------- 审计 ----------
    def _audit(self, actor: Actor, action: str, app_id: str, result: str, detail: str = "") -> None:
        audit.record(
            self.cfg, actor.id, action, app_id, result, actor.name, detail,
            auth_source=actor.auth_source,
        )

    def _write(self, app_id: str, **fields: Any) -> None:
        allowed = {"installed", "enabled", "runtime", "role", "health",
                   "package_path", "signed", "updated_at"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"非法状态字段: {sorted(unknown)}")
        fields["updated_at"] = utcnow()
        assignments = ", ".join(f"{key}=?" for key in fields)
        with write_tx(self.cfg) as conn:
            conn.execute(
                f"UPDATE plugin_state SET {assignments} WHERE plugin_id=?",
                (*fields.values(), app_id),
            )

    # ---------- 四动作 ----------
    def add(self, app_id: str, package: str, *, actor: Actor,
            signature: str = "", capabilities: list[str] | None = None,
            role: str = "feature", confirmed: bool = False) -> dict[str, Any]:
        """添加：校验签名 → 能力确认 → 落库 → 拉起 → installed + running。"""
        if not app_id or not all(c.isalnum() or c in "-_." for c in app_id):
            raise AuthError(400, "微应用 id 只能包含字母数字与 -_. ")
        if self._row(app_id) is not None:
            raise AuthError(400, "微应用已存在；请先 delete 后再安装")
        if role not in self.VALID_ROLES:
            raise AuthError(400, f"未知微应用角色: {role}")

        manifest = load_manifest(package)
        declared = [str(c) for c in manifest.get("capabilities", [])]
        ok, reason = plugins.verify_signature(manifest, signature)
        if not ok:
            plugins.quarantine(self.cfg, app_id, reason, "local",
                               actor_id=actor.id, actor_name=actor.name)
            raise AuthError(403, f"{reason}：未签名包已进入隔离区，不可加载")
        if not confirmed and capabilities is not None and set(capabilities) != set(declared):
            raise AuthError(400, "能力确认不完整，请逐项确认 manifest 声明的能力")

        package_dir = Path(package).expanduser().resolve() if Path(package).exists() else Path()
        with write_tx(self.cfg) as conn:
            conn.execute(
                "INSERT INTO plugin_state(plugin_id, enabled, installed_at, installed, "
                "runtime, role, health, package_path, signed, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (app_id, 1, utcnow(), 1, "running", role, "ok",
                 str(package_dir), 1, utcnow()),
            )
        entry = str(manifest.get("entry", ""))
        if entry and package_dir.is_dir():
            try:
                self.controller.start(app_id, package_dir, entry)
            except (OSError, AuthError) as exc:
                self._write(app_id, runtime="stopped", health="failed")
                self._audit(actor, "microapp.add", app_id, "failed", str(exc))
                raise AuthError(500, f"微应用拉起失败：{exc}") from exc
        self._audit(actor, "microapp.add", app_id, "success", ",".join(sorted(declared)))
        return self.status(app_id)

    def start(self, app_id: str, *, actor: Actor) -> dict[str, Any]:
        row = self._row(app_id)
        if row is None or not row["installed"]:
            raise AuthError(CONFLICT, "请先安装微应用")
        if row["enabled"] and row["runtime"] == "running":
            return self._present(row)  # 幂等：不写审计
        entry, package_dir = self._entry_of(row)
        if entry and package_dir.is_dir():
            try:
                self.controller.start(app_id, package_dir, entry)
            except (OSError, AuthError) as exc:
                self._write(app_id, runtime=row["runtime"], health="failed")
                self._audit(actor, "microapp.start", app_id, "failed", str(exc))
                raise AuthError(500, f"启动失败已回退原状态：{exc}") from exc
        self._write(app_id, enabled=1, runtime="running", health="ok")
        self._audit(actor, "microapp.start", app_id, "success")
        return self.status(app_id)

    def stop(self, app_id: str, *, actor: Actor) -> dict[str, Any]:
        row = self._row(app_id)
        if row is None or not row["installed"]:
            raise AuthError(CONFLICT, "请先安装微应用")
        if not row["enabled"]:
            raise AuthError(CONFLICT, "微应用已关闭，请先启动")
        if row["runtime"] == "stopped":
            return self._present(row)  # 幂等：不写审计
        self.controller.stop(app_id)
        self._write(app_id, runtime="stopped")
        self._audit(actor, "microapp.stop", app_id, "success")
        return self.status(app_id)

    def disable(self, app_id: str, *, actor: Actor) -> dict[str, Any]:
        row = self._row(app_id)
        if row is None or not row["installed"]:
            raise AuthError(CONFLICT, "请先安装微应用")
        if not row["enabled"] and row["runtime"] == "stopped":
            return self._present(row)  # 幂等：不写审计
        self.controller.stop(app_id)
        self._write(app_id, enabled=0, runtime="stopped")
        self._audit(actor, "microapp.disable", app_id, "success")
        return self.status(app_id)

    def delete(self, app_id: str, *, actor: Actor, yes: bool = False) -> dict[str, Any]:
        row = self._row(app_id)
        if row is None or not row["installed"]:
            raise AuthError(CONFLICT, "请先安装微应用")
        if not yes:
            raise AuthError(400, "删除需显式确认：请加 --yes（数据目录会保留）")
        if row["runtime"] == "running":
            self.controller.stop(app_id)  # 删除运行中的应用先停止
        self._write(app_id, installed=0, enabled=0, runtime="stopped")
        self._audit(actor, "microapp.delete", app_id, "success", "数据目录保留")
        return self.status(app_id)

    # ---------- 异常兜底 ----------
    def reconcile(self, *, actor: Actor | None = None) -> list[str]:
        """修复非法组合并以安装态为准，写 state_inconsistent 审计。"""
        who = actor or Actor("system", "system", "cli")
        fixed: list[str] = []
        rows = db.get_conn(self.cfg).execute(
            "SELECT plugin_id, installed, enabled, runtime FROM plugin_state"
        ).fetchall()
        for row in rows:
            app_id = row["plugin_id"]
            if not row["installed"] and (row["enabled"] or row["runtime"] != "stopped"):
                self._write(app_id, enabled=0, runtime="stopped")
                fixed.append(app_id)
                self._audit(who, "state_inconsistent", app_id, "repaired", "removed 为准")
            elif row["installed"] and not row["enabled"] and row["runtime"] == "running":
                self.controller.stop(app_id)
                self._write(app_id, runtime="stopped")
                fixed.append(app_id)
                self._audit(who, "state_inconsistent", app_id, "repaired", "disabled 强制停止")
        return fixed

    def health_check(self, app_id: str, *, actor: Actor) -> dict[str, Any]:
        """健康检查失败自动 disable（不是 stop / delete），并写审计。"""
        row = self._row(app_id)
        if row is None or not row["installed"]:
            raise AuthError(404, "微应用不存在")
        state = self.controller.health(app_id)
        if state == "failed":
            self.controller.stop(app_id)
            self._write(app_id, enabled=0, runtime="stopped", health="failed")
            self._audit(actor, "microapp.auto_disabled", app_id, "success", "健康检查失败")
        else:
            self._write(app_id, health=state)
        return self.status(app_id)

    # ---------- 内部 ----------
    @staticmethod
    def _entry_of(row: Any) -> tuple[str, Path]:
        try:
            manifest = json.loads((Path(row["package_path"]) / "manifest.json").read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return "", Path()
        return str(manifest.get("entry", "")), Path(row["package_path"])
