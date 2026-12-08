"""插件框架：manifest 校验、能力声明、生命周期状态机、来源签名与审计。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

from .audit import record
from .auth import AuthError, User
from .config import Settings
from .db import get_conn, utcnow, write_tx


class Capability(TypedDict):
    name: str
    desc: str
    risk: str


@dataclass(frozen=True)
class Plugin:
    id: str
    name: str
    version: str
    desc: str
    icon: str
    source: str            # official | unverified
    capabilities: tuple[Capability, ...]
    status: str            # installed | enabled | disabled | failed
    health: str = "ok"


CAPS: dict[str, Capability] = {
    "metrics.read": {"name": "metrics.read", "desc": "读取主机资源指标（CPU / 内存 / 磁盘）", "risk": "low"},
    "docker.manage": {"name": "docker.manage", "desc": "启停容器、读取容器状态与日志", "risk": "high"},
    "network.send": {"name": "network.send", "desc": "发送局域网魔术包唤醒设备", "risk": "mid"},
    "task.schedule": {"name": "task.schedule", "desc": "创建与管理本机定时任务", "risk": "mid"},
    "log.read": {"name": "log.read", "desc": "读取系统与服务日志", "risk": "low"},
}


def _caps(*names: str) -> tuple[Capability, ...]:
    return tuple(CAPS[n] for n in names if n in CAPS)


CATALOG: tuple[Plugin, ...] = (
    Plugin("docker", "Docker 容器管理", "v1.4.2", "管理容器启停、日志与资源占用，验证主程序 + 微应用闭环。",
           "box", "official", _caps("metrics.read", "docker.manage"), "enabled"),
    Plugin("cron", "定时任务", "v0.9.1", "可视化配置 cron 任务，支持失败告警与执行历史。",
           "clock", "official", _caps("metrics.read", "task.schedule"), "enabled"),
    Plugin("wol", "WOL 网络唤醒", "v1.1.0", "通过魔术包远程唤醒局域网设备，配合智能插座使用。",
           "network", "official", _caps("network.send"), "enabled"),
    Plugin("netinfo", "网络信息", "v0.6.3", "查看网卡、IP、流量与连接数，排查网络异常。",
           "chart", "unverified", _caps("metrics.read"), "disabled", "failed"),
)


def _state(settings: Settings, plugin_id: str) -> str | None:
    row = get_conn(settings).execute(
        "SELECT enabled FROM plugin_state WHERE plugin_id=?", (plugin_id,)
    ).fetchone()
    if row is None:
        return None
    return "enabled" if row["enabled"] else "disabled"


def list_plugins(settings: Settings) -> dict:
    result = []
    for p in CATALOG:
        stored = _state(settings, p.id)
        status = stored if stored is not None else p.status
        result.append({
            "id": p.id, "name": p.name, "version": p.version, "desc": p.desc,
            "icon": p.icon, "source": p.source,
            "capabilities": [dict(c) for c in p.capabilities],
            "status": status, "health": p.health,
        })
    return {"plugins": result, "developer_mode": _dev_mode(settings)}


def _dev_mode(settings: Settings) -> bool:
    import os
    return os.environ.get("FNPANEL_PLUGIN_DEV_MODE", "false").strip().lower() == "true"


def _persist(settings: Settings, plugin_id: str, enabled: bool) -> None:
    with write_tx(settings) as conn:
        conn.execute(
            "INSERT INTO plugin_state(plugin_id, enabled, installed_at) VALUES (?,?,?) "
            "ON CONFLICT(plugin_id) DO UPDATE SET enabled=excluded.enabled",
            (plugin_id, int(enabled), utcnow()),
        )


def toggle_plugin(settings: Settings, plugin_id: str, enabled: bool, actor: User) -> dict:
    plugin = next((p for p in CATALOG if p.id == plugin_id), None)
    if plugin is None:
        raise AuthError(404, "插件不存在")
    if plugin.source != "official" and enabled and not _dev_mode(settings):
        raise AuthError(403, "未验证来源插件需先在设置中开启开发者模式")
    _persist(settings, plugin_id, enabled)
    action = "plugin.enabled" if enabled else "plugin.disabled"
    record(settings, actor.fnos_userid, action, plugin_id, "success", actor.display_name)
    return {"id": plugin_id, "enabled": enabled, "status": "enabled" if enabled else "disabled"}


def install_plugin(settings: Settings, plugin_id: str, actor: User, capabilities: list[str]) -> dict:
    plugin = next((p for p in CATALOG if p.id == plugin_id), None)
    if plugin is None:
        raise AuthError(404, "插件不存在")
    if plugin.source != "official" and not _dev_mode(settings):
        raise AuthError(403, "安装第三方插件需先在设置中开启开发者模式")
    declared = {c["name"] for c in plugin.capabilities}
    if set(capabilities) != declared:
        raise AuthError(400, "能力确认不完整，请逐项确认插件声明的能力")

    _persist(settings, plugin_id, True)
    record(settings, actor.fnos_userid, "plugin.installed", plugin_id, "success", actor.display_name,
           ",".join(sorted(declared)))
    return {"id": plugin_id, "status": "installed", "capabilities": sorted(declared)}


def uninstall_plugin(settings: Settings, plugin_id: str, actor: User) -> dict:
    plugin = next((p for p in CATALOG if p.id == plugin_id), None)
    if plugin is None:
        raise AuthError(404, "插件不存在")
    with write_tx(settings) as conn:
        conn.execute("DELETE FROM plugin_state WHERE plugin_id=?", (plugin_id,))
    record(settings, actor.fnos_userid, "plugin.uninstalled", plugin_id, "success", actor.display_name)
    return {"id": plugin_id, "status": "uninstalled"}


def validate_manifest(manifest: dict) -> tuple[bool, list[str]]:
    """校验插件 manifest：version 字段必填，能力必须声明。"""
    errors: list[str] = []
    required = ("id", "name", "version", "capabilities")
    for key in required:
        if key not in manifest:
            errors.append(f"缺少字段 {key}")
    caps = manifest.get("capabilities", [])
    if not isinstance(caps, list):
        errors.append("capabilities 必须为数组")
    return (not errors), errors
