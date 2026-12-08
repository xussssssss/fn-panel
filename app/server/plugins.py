"""插件框架：manifest 校验、强制签名、隔离区、能力声明与生命周期审计。

v0.4 变更：自研 .fplugin 默认开启，但**强制签名**；未签名或签名不合法
一律进隔离区、不落盘、不可加载，并写 plugin_quarantined 审计。
不宣称"安全沙箱"——标准库无法提供进程级隔离。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from typing import Any, TypedDict

from .audit import record
from .auth import AuthError, User
from .config import Settings
from .db import get_conn, utcnow, write_tx

SIGNING_KEY_ENV = "FNPANEL_PLUGIN_SIGNING_KEY"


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
    signed: bool = True


CAPS: dict[str, Capability] = {
    "metrics.read": {"name": "metrics.read", "desc": "读取主机资源指标（CPU / 内存 / 磁盘）", "risk": "low"},
    "docker.manage": {"name": "docker.manage", "desc": "启停容器、读取容器状态与日志", "risk": "high"},
    "network.send": {"name": "network.send", "desc": "发送局域网魔术包唤醒设备", "risk": "mid"},
    "task.schedule": {"name": "task.schedule", "desc": "创建与管理本机定时任务", "risk": "mid"},
    "log.read": {"name": "log.read", "desc": "读取系统与服务日志", "risk": "low"},
    "file.read": {"name": "file.read", "desc": "读取指定目录文件", "risk": "high"},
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
           "chart", "unverified", _caps("metrics.read"), "disabled", "failed", False),
)


def _state(settings: Settings, plugin_id: str) -> str | None:
    row = get_conn(settings).execute(
        "SELECT enabled FROM plugin_state WHERE plugin_id=?", (plugin_id,)
    ).fetchone()
    if row is None:
        return None
    return "enabled" if row["enabled"] else "disabled"


def _signature_payload(manifest: dict[str, Any]) -> bytes:
    """签名覆盖身份、版本与能力，防止篡改能力声明。"""
    core = {
        "id": str(manifest.get("id", "")),
        "version": str(manifest.get("version", "")),
        "capabilities": sorted(str(c) for c in manifest.get("capabilities", [])),
    }
    return json.dumps(core, separators=(",", ":"), sort_keys=True).encode("utf-8")


def verify_signature(manifest: dict[str, Any], signature: str) -> tuple[bool, str]:
    """返回 (是否通过, 原因码)：OK / SIGNATURE_MISSING / SIGNATURE_INVALID。"""
    if not signature or not isinstance(signature, str):
        return False, "SIGNATURE_MISSING"
    key = os.environ.get(SIGNING_KEY_ENV, "")
    if not key:
        return False, "SIGNATURE_INVALID"
    expected = hmac.new(key.encode("utf-8"), _signature_payload(manifest), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.strip().lower()):
        return False, "SIGNATURE_INVALID"
    return True, "OK"


def quarantine(
    settings: Settings,
    plugin_id: str,
    reason: str,
    source: str,
    size: str = "",
    actor_id: str = "system",
    actor_name: str = "system",
) -> dict:
    """未签名包只登记隔离区，不落盘、不加载。"""
    now = utcnow()
    with write_tx(settings) as conn:
        conn.execute(
            "INSERT INTO plugin_quarantine(plugin_id, reason, source, size_label, ts) VALUES (?,?,?,?,?)",
            (plugin_id, reason, source, size, now),
        )
    record(
        settings, actor_id, "plugin_quarantined", plugin_id, "blocked",
        actor_name, reason,
    )
    return {"id": plugin_id, "reason": reason, "source": source, "size": size, "ts": now}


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
            "signed": p.signed,
            "signature_state": "official" if p.source == "official" else "missing",
        })
    rows = get_conn(settings).execute(
        "SELECT plugin_id, reason, source, size_label, ts FROM plugin_quarantine ORDER BY id DESC"
    ).fetchall()
    quarantine = [
        {"id": r["plugin_id"], "reason": r["reason"], "source": r["source"],
         "size": r["size_label"], "ts": r["ts"]}
        for r in rows
    ]
    # 目录内标记为未签名的包天然处于隔离态，即使尚未有人尝试加载也应可见
    known = {q["id"] for q in quarantine}
    for p in CATALOG:
        if not p.signed and p.id not in known:
            quarantine.append({
                "id": p.id, "reason": "SIGNATURE_MISSING", "source": p.source,
                "size": "", "ts": "",
            })
    return {
        "plugins": result,
        "developer_mode": True,  # v0.4：默认开启，但强制签名
        "quarantine": quarantine,
        "security_notice": (
            "自研 .fplugin 默认开启但强制签名；未签名包进隔离区、不落盘、不可加载。"
            "标准库无进程级沙箱，插件在当前用户权限下拥有本机代码执行能力，"
            "靠 OS 用户隔离 + 签名 + 知情同意 + 全量审计降低风险，不宣称安全沙箱。"
        ),
    }


def _require_signed(plugin: Plugin) -> None:
    if plugin.source == "official" and plugin.signed:
        return
    # 目录内未签名包直接进隔离区，不允许通过开发者模式绕过（v0.4 硬前置）
    raise AuthError(403, "SIGNATURE_MISSING：未签名插件不可加载，已进入隔离区")


def toggle_plugin(settings: Settings, plugin_id: str, enabled: bool, actor: User) -> dict:
    plugin = next((p for p in CATALOG if p.id == plugin_id), None)
    if plugin is None:
        raise AuthError(404, "插件不存在")
    if enabled:
        try:
            _require_signed(plugin)
        except AuthError as exc:
            quarantine(settings, plugin_id, "SIGNATURE_MISSING", plugin.source,
                       actor_id=actor.fnos_userid, actor_name=actor.display_name)
            raise
    _persist(settings, plugin_id, enabled)
    action = "plugin.enabled" if enabled else "plugin.disabled"
    record(settings, actor.fnos_userid, action, plugin_id, "success", actor.display_name,
           auth_source=actor.auth_source)
    return {"id": plugin_id, "enabled": enabled, "status": "enabled" if enabled else "disabled"}


def _persist(settings: Settings, plugin_id: str, enabled: bool) -> None:
    with write_tx(settings) as conn:
        conn.execute(
            "INSERT INTO plugin_state(plugin_id, enabled, installed_at) VALUES (?,?,?) "
            "ON CONFLICT(plugin_id) DO UPDATE SET enabled=excluded.enabled",
            (plugin_id, int(enabled), utcnow()),
        )


def install_plugin(settings: Settings, plugin_id: str, actor: User, capabilities: list[str]) -> dict:
    plugin = next((p for p in CATALOG if p.id == plugin_id), None)
    if plugin is None:
        raise AuthError(404, "插件不存在")
    try:
        _require_signed(plugin)
    except AuthError as exc:
        quarantine(settings, plugin_id, "SIGNATURE_MISSING", plugin.source,
                   actor_id=actor.fnos_userid, actor_name=actor.display_name)
        raise
    declared = {c["name"] for c in plugin.capabilities}
    if set(capabilities) != declared:
        raise AuthError(400, "能力确认不完整，请逐项确认插件声明的能力")

    _persist(settings, plugin_id, True)
    record(settings, actor.fnos_userid, "plugin.installed", plugin_id, "success",
           actor.display_name, ",".join(sorted(declared)), auth_source=actor.auth_source)
    return {"id": plugin_id, "status": "installed", "capabilities": sorted(declared)}


def install_fplugin(
    settings: Settings,
    manifest: dict[str, Any],
    signature: str,
    actor: User,
) -> dict:
    """导入自研 .fplugin：签名校验 → 能力确认 → 安装；失败进隔离区。"""
    ok, errors = validate_manifest(manifest)
    if not ok:
        raise AuthError(400, "manifest 校验失败：" + "; ".join(errors))
    passed, reason = verify_signature(manifest, signature)
    plugin_id = str(manifest["id"])
    if not passed:
        quarantine(settings, plugin_id, reason, "local", actor_id=actor.fnos_userid,
                   actor_name=actor.display_name)
        raise AuthError(403, f"{reason}：插件已进入隔离区，不可加载")
    _persist(settings, plugin_id, True)
    record(settings, actor.fnos_userid, "plugin.installed", plugin_id, "success",
           actor.display_name, ",".join(sorted(str(c) for c in manifest["capabilities"])),
           auth_source=actor.auth_source)
    return {"id": plugin_id, "status": "installed", "signed": True}


def uninstall_plugin(settings: Settings, plugin_id: str, actor: User) -> dict:
    with write_tx(settings) as conn:
        conn.execute("DELETE FROM plugin_state WHERE plugin_id=?", (plugin_id,))
    record(settings, actor.fnos_userid, "plugin.uninstalled", plugin_id, "success",
           actor.display_name, auth_source=actor.auth_source)
    return {"id": plugin_id, "status": "uninstalled"}


def validate_manifest(manifest: dict[str, Any]) -> tuple[bool, list[str]]:
    """校验插件 manifest：必填字段齐全，能力必须声明且属于已知集合。"""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return False, ["manifest 必须是对象"]
    for key in ("id", "name", "version", "capabilities"):
        if key not in manifest:
            errors.append(f"缺少字段 {key}")
    caps = manifest.get("capabilities", [])
    if not isinstance(caps, list):
        errors.append("capabilities 必须为数组")
    else:
        unknown = [c for c in caps if c not in CAPS]
        if unknown:
            errors.append("未知能力：" + ",".join(str(c) for c in unknown))
    return (not errors), errors
