"""3 角色 × 9 权限点矩阵，规则从 role_permission 表读取，UI 与服务端同源。"""
from __future__ import annotations

from typing import TypedDict

from .config import Settings
from .db import get_conn

ROLES = ("admin", "operator", "viewer")
ROLE_LABELS = {"admin": "管理员", "operator": "运维员", "viewer": "只读"}


class Permission(TypedDict):
    key: str
    name: str
    desc: str
    risk: str


# 与 UI 原型 PERMISSIONS 九行逐格对应（规划 §3.6）
PERMISSIONS: tuple[Permission, ...] = (
    {"key": "overview.read", "name": "查看资源概览 / 插件状态", "desc": "只读访问，不含任何写操作", "risk": "low"},
    {"key": "log.read", "name": "查看日志", "desc": "检索系统与服务日志", "risk": "low"},
    {"key": "service.control", "name": "服务启停", "desc": "systemctl 操作，写审计", "risk": "high"},
    {"key": "plugin.toggle", "name": "插件启用 / 停用", "desc": "切换已安装微应用状态", "risk": "mid"},
    {"key": "plugin.install_official", "name": "安装 / 卸载官方插件", "desc": "经能力确认后装卸官方 .fpk", "risk": "mid"},
    {"key": "plugin.install_thirdparty", "name": "安装第三方 / 开启自研插件包", "desc": "未验证来源与本机代码执行", "risk": "high"},
    {"key": "user.manage", "name": "用户角色分配与停用", "desc": "管理面板访问者权限", "risk": "high"},
    {"key": "audit.read", "name": "查看审计日志", "desc": "访问 90 天操作记录", "risk": "low"},
    {"key": "settings.write", "name": "面板设置", "desc": "埋点开关、告警阈值等", "risk": "mid"},
)

# 默认矩阵：admin 全开；operator 前 5 项；viewer 前 2 项
DEFAULT_GRANTS: dict[str, tuple[bool, ...]] = {
    "admin": (True,) * 9,
    "operator": (True, True, True, True, True, False, False, False, False),
    "viewer": (True, True, False, False, False, False, False, False, False),
}


def ensure_rules(settings: Settings) -> None:
    """幂等写入默认规则；已有配置不被覆盖（配置可恢复）。"""
    conn = get_conn(settings)
    for role, grants in DEFAULT_GRANTS.items():
        for perm, granted in zip(PERMISSIONS, grants):
            conn.execute(
                "INSERT OR IGNORE INTO role_permission(role, permission, granted) VALUES (?,?,?)",
                (role, perm["key"], int(granted)),
            )
    conn.commit()


def has_permission(settings: Settings, role: str, permission: str) -> bool:
    row = get_conn(settings).execute(
        "SELECT granted FROM role_permission WHERE role=? AND permission=?",
        (role, permission),
    ).fetchone()
    if row is None:
        return False
    return bool(row["granted"])


def matrix(settings: Settings) -> dict:
    """返回 27 格矩阵，供前端渲染——与服务端校验共用同一份规则。"""
    grants = {
        role: [has_permission(settings, role, p["key"]) for p in PERMISSIONS]
        for role in ROLES
    }
    return {
        "permissions": [
            {"key": p["key"], "name": p["name"], "desc": p["desc"], "risk": p["risk"]}
            for p in PERMISSIONS
        ],
        "roles": [{"key": r, "label": ROLE_LABELS[r]} for r in ROLES],
        "grants": grants,
        "total": len(PERMISSIONS) * len(ROLES),
        "allowed": sum(sum(v) for v in grants.values()),
    }
