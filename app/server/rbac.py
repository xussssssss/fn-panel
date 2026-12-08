"""3 角色 × 11 权限点三态矩阵，规则从 role_permission 表读取。

- granted = 2 -> partial（受限：可浏览不可写）
- granted = 1 -> allow
- granted = 0 -> deny

UI 矩阵与服务端校验读取同一份规则；`has_permission(..., write=True)` 时
partial 视为拒绝，从而把"可浏览不可写"落到服务端而不是只画在界面上。
"""
from __future__ import annotations

from typing import TypedDict

from .config import Settings
from .db import get_conn

ROLES = ("admin", "operator", "viewer")
ROLE_LABELS = {"admin": "管理员", "operator": "运维员", "viewer": "只读"}
LEVEL_LABELS = {"allow": "允许", "partial": "受限：可浏览不可写", "deny": "拒绝"}

ALLOW, PARTIAL, DENY = 2, 1, 0


class Permission(TypedDict):
    key: str
    name: str
    desc: str
    risk: str


# 与 UI 原型 PERMISSIONS 十一行逐格对应（规划 v0.4 §3.6）
PERMISSIONS: tuple[Permission, ...] = (
    {"key": "overview.read", "name": "查看资源概览 / 插件状态", "desc": "只读访问，不含任何写操作", "risk": "low"},
    {"key": "log.read", "name": "查看日志", "desc": "检索系统与服务日志", "risk": "low"},
    {"key": "service.control", "name": "服务启停", "desc": "systemctl 操作，写审计", "risk": "high"},
    {"key": "plugin.toggle", "name": "插件启用 / 停用", "desc": "切换已安装微应用状态", "risk": "mid"},
    {"key": "plugin.install_official", "name": "安装 / 卸载官方插件", "desc": "经能力确认后装卸官方 .fpk", "risk": "mid"},
    {"key": "plugin.install_thirdparty", "name": "安装第三方 / 开启自研插件包", "desc": "未验证来源与本机代码执行", "risk": "high"},
    {"key": "user.manage", "name": "用户角色分配与停用", "desc": "管理面板访问者权限", "risk": "high"},
    {"key": "audit.read", "name": "查看审计日志", "desc": "用户/系统账号类保留 180 天，其余 90 天", "risk": "low"},
    {"key": "settings.write", "name": "面板设置", "desc": "埋点开关、告警阈值等", "risk": "mid"},
    {"key": "file.manage", "name": "文件管理 / 备份操作", "desc": "浏览、上传下载、备份快照", "risk": "high"},
    {"key": "system.account", "name": "系统账号管理", "desc": "受控提权 + 白名单命令 + 180 天审计", "risk": "high"},
)

# 默认矩阵：数值为 granted（2 允许 / 1 受限 / 0 拒绝）
# admin 全开；operator 前 5 项 + 文件管理；viewer 前 2 项，文件管理受限。
DEFAULT_GRANTS: dict[str, tuple[int, ...]] = {
    "admin": (ALLOW,) * 11,
    "operator": (ALLOW, ALLOW, ALLOW, ALLOW, ALLOW, DENY, DENY, DENY, DENY, ALLOW, DENY),
    "viewer": (ALLOW, ALLOW, DENY, DENY, DENY, DENY, DENY, DENY, DENY, PARTIAL, DENY),
}

ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2}


def lower_role(*roles: str) -> str:
    """双轨身份冲突时取权限较低者；未知角色按 viewer 处理。"""
    valid = [r for r in roles if r in ROLE_RANK]
    if not valid:
        return "viewer"
    return min(valid, key=lambda r: ROLE_RANK[r])


def ensure_rules(settings: Settings) -> None:
    """幂等写入默认规则；已有配置不被覆盖（配置可恢复）。"""
    conn = get_conn(settings)
    for role, grants in DEFAULT_GRANTS.items():
        for perm, granted in zip(PERMISSIONS, grants):
            conn.execute(
                "INSERT OR IGNORE INTO role_permission(role, permission, granted) VALUES (?,?,?)",
                (role, perm["key"], granted),
            )
    conn.commit()


def _granted(settings: Settings, role: str, permission: str) -> int:
    row = get_conn(settings).execute(
        "SELECT granted FROM role_permission WHERE role=? AND permission=?",
        (role, permission),
    ).fetchone()
    return DENY if row is None else int(row["granted"])


def permission_level(settings: Settings, role: str, permission: str) -> str:
    value = _granted(settings, role, permission)
    return {ALLOW: "allow", PARTIAL: "partial", DENY: "deny"}.get(value, "deny")


def has_permission(settings: Settings, role: str, permission: str, *, write: bool = False) -> bool:
    """读操作 partial 放行；写操作 partial 拒绝。"""
    value = _granted(settings, role, permission)
    return value == ALLOW or (value == PARTIAL and not write)


def matrix(settings: Settings) -> dict:
    """返回 33 格矩阵；grants 保持 bool 供旧前端，levels 提供三态新前端。"""
    levels = {
        role: [permission_level(settings, role, p["key"]) for p in PERMISSIONS]
        for role in ROLES
    }
    grants = {
        role: [level != "deny" for level in values]
        for role, values in levels.items()
    }
    return {
        "permissions": [
            {"key": p["key"], "name": p["name"], "desc": p["desc"], "risk": p["risk"]}
            for p in PERMISSIONS
        ],
        "roles": [{"key": r, "label": ROLE_LABELS[r]} for r in ROLES],
        "grants": grants,
        "levels": levels,
        "total": len(PERMISSIONS) * len(ROLES),
        "allowed": sum(sum(v) for v in grants.values()),
    }
