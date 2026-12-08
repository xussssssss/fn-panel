"""身份信任链：网关注入优先，客户端 Header 一律丢弃，角色服务端二次校验。"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit

from .config import Settings
from .db import get_conn, utcnow, write_tx
from .rbac import has_permission

GATEWAY_HEADERS = ("X-Trim-Userid", "X-Trim-Isadmin", "X-Trim-Username")
SESSION_COOKIE = "fnpanel_session"


class AuthError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class User:
    fnos_userid: str
    display_name: str
    is_admin: bool
    role: str
    status: str
    uid: int
    session_token: str = ""


def _session_secret(settings: Settings) -> bytes:
    """会话签名密钥：优先环境变量，开发环境生成一次并驻留内存。"""
    env = __import__("os").environ.get("FNPANEL_SESSION_SECRET")
    if env:
        return env.encode("utf-8")
    global _EPHEMERAL_SECRET
    if _EPHEMERAL_SECRET is None:
        _EPHEMERAL_SECRET = secrets.token_bytes(32)
    return _EPHEMERAL_SECRET


_EPHEMERAL_SECRET: bytes | None = None


def _sign(payload: str, secret: bytes) -> str:
    return hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_session(settings: Settings, uid: int, role: str) -> str:
    payload = json.dumps({"uid": uid, "role": role}, separators=(",", ":"), sort_keys=True)
    return f"{payload}.{_sign(payload, _session_secret(settings))}"


def verify_session(settings: Settings, token: str, current_role: str) -> int | None:
    try:
        payload, signature = token.rsplit(".", 1)
        if not hmac.compare_digest(signature, _sign(payload, _session_secret(settings))):
            return None
        data = json.loads(payload)
        if data.get("role") != current_role:
            return None  # 角色变更后会话立即失效
        uid = int(data["uid"])
        return uid
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None


def _gateway_identity(handler: BaseHTTPRequestHandler) -> tuple[str, bool, str] | None:
    headers = handler.headers
    uid = headers.get("X-Trim-Userid")
    if not uid or not uid.strip().isdigit():
        return None
    is_admin = headers.get("X-Trim-Isadmin", "").strip().lower() == "true"
    username = headers.get("X-Trim-Username", "").strip() or f"user{uid}"
    return uid.strip(), is_admin, username


def _dev_identity() -> tuple[str, bool, str]:
    import os
    uid = os.environ.get("FNPANEL_DEV_UID", "1000")
    is_admin = os.environ.get("FNPANEL_DEV_ADMIN", "true").strip().lower() == "true"
    username = os.environ.get("FNPANEL_DEV_USER", "liangce")
    return uid, is_admin, username


def _ensure_user(settings: Settings, uid_str: str, username: str, is_admin: bool) -> dict:
    role = "admin" if is_admin else "viewer"
    now = utcnow()
    with write_tx(settings) as conn:
        row = conn.execute(
            "SELECT * FROM panel_user WHERE fnos_userid=?", (uid_str,)
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO panel_user(fnos_userid, display_name, role, status, first_seen_at, last_seen_at, assigned_by, assigned_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (uid_str, username, role, "active", now, now, "system", now),
            )
            row = conn.execute(
                "SELECT * FROM panel_user WHERE fnos_userid=?", (uid_str,)
            ).fetchone()
        else:
            conn.execute(
                "UPDATE panel_user SET last_seen_at=? WHERE fnos_userid=?", (now, uid_str)
            )
    return dict(row)


def resolve_user(settings: Settings, handler: BaseHTTPRequestHandler) -> User:
    """网关模式只认网关注入；dev 模式用受控身份，客户端 Header 一律不采信。"""
    gateway = _gateway_identity(handler) if not settings.dev_mode else None
    identity = gateway or (_dev_identity() if settings.dev_mode else None)
    if identity is None:
        # 直连端口缺少网关 Header：必须带有效 session token
        cookie = handler.headers.get("Cookie", "")
        token = ""
        for part in cookie.split(";"):
            if part.strip().startswith(SESSION_COOKIE + "="):
                token = part.strip().split("=", 1)[1]
                break
        # session 只用于已建立的身份，不能凭空造用户；此处明确拒绝
        raise AuthError(
            HTTPStatus.UNAUTHORIZED,
            "缺少 fnOS 网关注入的身份 Header；请通过统一网关入口访问面板。",
        )

    uid_str, is_admin, username = identity
    row = _ensure_user(settings, uid_str, username, is_admin)
    if row["status"] != "active":
        raise AuthError(HTTPStatus.FORBIDDEN, "该面板用户已停用或失效，请联系管理员。")

    role = row["role"]
    # 保底规则：fnOS Isadmin 始终是 admin（防止最后一个管理员被降级后锁死）
    if is_admin and role != "admin":
        role = "admin"

    token = issue_session(settings, int(uid_str), role)
    return User(
        fnos_userid=uid_str,
        display_name=row["display_name"],
        is_admin=is_admin,
        role=role,
        status=row["status"],
        uid=int(uid_str),
        session_token=token,
    )


def require(settings: Settings, user: User, permission: str) -> None:
    from .audit import record

    if not has_permission(settings, user.role, permission):
        record(
            settings, user.fnos_userid, "access_denied", permission,
            "denied", user.display_name,
        )
        raise AuthError(
            HTTPStatus.FORBIDDEN,
            f"当前角色（{user.role}）无此权限，请联系管理员授权。",
        )


def list_users(settings: Settings) -> list[dict]:
    rows = get_conn(settings).execute(
        "SELECT fnos_userid, display_name, role, status, first_seen_at, last_seen_at, assigned_by, assigned_at "
        "FROM panel_user ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]


def count_admins(settings: Settings) -> int:
    row = get_conn(settings).execute(
        "SELECT COUNT(*) AS n FROM panel_user WHERE role='admin' AND status='active'"
    ).fetchone()
    return int(row["n"])


def assign_role(settings: Settings, target_uid: str, new_role: str, actor: User) -> None:
    from .audit import record

    if new_role not in {"admin", "operator", "viewer"}:
        raise AuthError(HTTPStatus.BAD_REQUEST, "非法角色")
    with write_tx(settings) as conn:
        row = conn.execute(
            "SELECT role, status FROM panel_user WHERE fnos_userid=?", (target_uid,)
        ).fetchone()
        if row is None:
            raise AuthError(HTTPStatus.NOT_FOUND, "目标用户不存在或已失效")
        if row["role"] == "admin" and row["status"] == "active" and new_role != "admin":
            n = conn.execute(
                "SELECT COUNT(*) AS n FROM panel_user WHERE role='admin' AND status='active'"
            ).fetchone()["n"]
            if n <= 1:
                raise AuthError(HTTPStatus.CONFLICT, "保底规则：最后一个管理员不可降级")
        conn.execute(
            "UPDATE panel_user SET role=?, assigned_by=?, assigned_at=? WHERE fnos_userid=?",
            (new_role, actor.fnos_userid, utcnow(), target_uid),
        )
    record(
        settings, actor.fnos_userid, "role_assigned", target_uid,
        "success", actor.display_name, f"{row['role']}->{new_role}",
    )


def toggle_user(settings: Settings, target_uid: str, actor: User) -> None:
    from .audit import record

    with write_tx(settings) as conn:
        row = conn.execute(
            "SELECT role, status FROM panel_user WHERE fnos_userid=?", (target_uid,)
        ).fetchone()
        if row is None:
            raise AuthError(HTTPStatus.NOT_FOUND, "目标用户不存在或已失效")
        new_status = "disabled" if row["status"] == "active" else "active"
        if row["status"] == "active" and row["role"] == "admin":
            n = conn.execute(
                "SELECT COUNT(*) AS n FROM panel_user WHERE role='admin' AND status='active'"
            ).fetchone()["n"]
            if n <= 1:
                raise AuthError(HTTPStatus.CONFLICT, "保底规则：最后一个管理员不可停用")
        conn.execute(
            "UPDATE panel_user SET status=? WHERE fnos_userid=?", (new_status, target_uid)
        )
    record(
        settings, actor.fnos_userid, "user_deactivated" if new_status == "disabled" else "user_activated",
        target_uid, "success", actor.display_name,
    )


def trusted_peer(handler: BaseHTTPRequestHandler) -> bool:
    """网关来自环回地址；直连需额外鉴权。dev 模式放行本地。"""
    peer = handler.client_address[0] if handler.client_address else ""
    return peer in {"127.0.0.1", "::1", "localhost"}
