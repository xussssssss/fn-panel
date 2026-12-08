"""双轨身份：fnOS 网关优先、面板自有账号兜底；冲突取较低权限并写审计。

铁律：
1. 客户端传入的 X-Trim-* Header 一律丢弃，服务端只认网关注入值。
2. 同一身份两轨并存时取较低权限，auth_conflict 留痕。
3. 密码仅 PBKDF2-HMAC-SHA256 加盐落库，明文零落库。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Any

from .config import Settings
from .db import get_conn, utcnow, write_tx
from .rbac import has_permission, lower_role

SESSION_COOKIE = "fnpanel_session"
PBKDF2_ITERATIONS = 200_000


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
    auth_source: str = "gateway"   # gateway | local
    local_role: str = ""           # 双轨并存时自有账号一侧的角色


def _session_secret(settings: Settings) -> bytes:
    """会话签名密钥：优先环境变量，开发环境生成一次并驻留内存。"""
    env = os.environ.get("FNPANEL_SESSION_SECRET")
    if env:
        return env.encode("utf-8")
    global _EPHEMERAL_SECRET
    if _EPHEMERAL_SECRET is None:
        _EPHEMERAL_SECRET = secrets.token_bytes(32)
    return _EPHEMERAL_SECRET


_EPHEMERAL_SECRET: bytes | None = None


def _sign(payload: str, secret: bytes) -> str:
    return hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_session(settings: Settings, uid: int, role: str, auth_source: str = "gateway") -> str:
    payload = json.dumps(
        {"uid": uid, "role": role, "auth_source": auth_source},
        separators=(",", ":"), sort_keys=True,
    )
    return f"{payload}.{_sign(payload, _session_secret(settings))}"


def decode_session(settings: Settings, token: str) -> dict[str, Any] | None:
    try:
        payload, signature = token.rsplit(".", 1)
        if not hmac.compare_digest(signature, _sign(payload, _session_secret(settings))):
            return None
        data = json.loads(payload)
        if not isinstance(data, dict) or "role" not in data or "uid" not in data:
            return None
        return data
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def verify_session(settings: Settings, token: str, current_role: str) -> int | None:
    data = decode_session(settings, token)
    if data is None or data.get("role") != current_role:
        return None  # 角色变更后会话立即失效
    try:
        return int(data["uid"])
    except (ValueError, TypeError):
        return None


def _cookie_token(handler: BaseHTTPRequestHandler) -> str:
    cookie = handler.headers.get("Cookie", "")
    for part in cookie.split(";"):
        if part.strip().startswith(SESSION_COOKIE + "="):
            return part.strip().split("=", 1)[1]
    return ""


def _gateway_identity(handler: BaseHTTPRequestHandler) -> tuple[str, bool, str] | None:
    headers = handler.headers
    uid = headers.get("X-Trim-Userid")
    if not uid or not uid.strip().isdigit():
        return None
    is_admin = headers.get("X-Trim-Isadmin", "").strip().lower() == "true"
    username = headers.get("X-Trim-Username", "").strip() or f"user{uid}"
    return uid.strip(), is_admin, username


def _dev_identity() -> tuple[str, bool, str]:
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
                "INSERT INTO panel_user(fnos_userid, display_name, role, status, auth_source, "
                "first_seen_at, last_seen_at, assigned_by, assigned_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (uid_str, username, role, "active", "gateway", now, now, "system", now),
            )
            row = conn.execute(
                "SELECT * FROM panel_user WHERE fnos_userid=?", (uid_str,)
            ).fetchone()
        else:
            conn.execute(
                "UPDATE panel_user SET last_seen_at=? WHERE fnos_userid=?", (now, uid_str)
            )
    return dict(row)


def _local_role(settings: Settings, user_id: int) -> str:
    row = get_conn(settings).execute(
        "SELECT role FROM local_credential WHERE panel_user_id=?", (user_id,)
    ).fetchone()
    return str(row["role"]) if row else ""


def _resolve_conflict(
    settings: Settings,
    row: dict,
    source: str,
    applied_role: str,
    actor_id: str,
    actor_name: str,
) -> tuple[str, str]:
    """双轨并存时取较低权限；仅当两轨角色不同才写 auth_conflict。"""
    from .audit import record

    local = _local_role(settings, int(row["id"]))
    if not local or local == applied_role:
        return applied_role, local
    effective = lower_role(applied_role, local)
    record(
        settings, actor_id, "auth_conflict", row["fnos_userid"], "success",
        actor_name,
        f"{source}={applied_role} / local={local} -> 应用 {effective}",
        auth_source=source,
    )
    return effective, local


def resolve_user(settings: Settings, handler: BaseHTTPRequestHandler) -> User:
    """网关模式只认网关注入；dev 模式用受控身份；local 用签名 session。"""
    gateway = _gateway_identity(handler) if not settings.dev_mode else None
    if gateway is not None:
        uid_str, is_admin, username = gateway
        row = _ensure_user(settings, uid_str, username, is_admin)
        role = row["role"]
        if is_admin and role != "admin":
            role = "admin"  # 保底：fnOS Isadmin 始终是 admin
        role, local = _resolve_conflict(
            settings, row, "gateway", role, uid_str, row["display_name"]
        )
        return User(
            fnos_userid=uid_str, display_name=row["display_name"], is_admin=is_admin,
            role=role, status=row["status"], uid=int(uid_str),
            session_token=issue_session(settings, int(uid_str), role, "gateway"),
            auth_source="gateway", local_role=local,
        )

    if settings.dev_mode and not _cookie_token(handler):
        uid_str, is_admin, username = _dev_identity()
        row = _ensure_user(settings, uid_str, username, is_admin)
        role = row["role"]
        if is_admin and role != "admin":
            role = "admin"
        role, local = _resolve_conflict(
            settings, row, "gateway", role, uid_str, row["display_name"]
        )
        return User(
            fnos_userid=uid_str, display_name=row["display_name"], is_admin=is_admin,
            role=role, status=row["status"], uid=int(uid_str),
            session_token=issue_session(settings, int(uid_str), role, "gateway"),
            auth_source="gateway", local_role=local,
        )

    # 非网关入口：必须用面板自有账号登录取得的签名 session
    data = decode_session(settings, _cookie_token(handler))
    if data is None or data.get("auth_source") != "local":
        raise AuthError(
            HTTPStatus.UNAUTHORIZED,
            "缺少有效的面板身份；请通过 fnOS 网关入口访问，或使用自有账号登录。",
        )
    row = get_conn(settings).execute(
        "SELECT * FROM panel_user WHERE id=?", (data["uid"],)
    ).fetchone()
    if row is None:
        raise AuthError(HTTPStatus.UNAUTHORIZED, "账号不存在或已失效")
    if row["status"] != "active":
        raise AuthError(HTTPStatus.FORBIDDEN, "该面板用户已停用或失效，请联系管理员。")
    role = str(data["role"])
    if role != row["role"]:
        raise AuthError(HTTPStatus.UNAUTHORIZED, "身份已变更，请重新登录")
    role, local = _resolve_conflict(
        settings, dict(row), "local", role, row["fnos_userid"], row["display_name"]
    )
    return User(
        fnos_userid=row["fnos_userid"], display_name=row["display_name"],
        is_admin=False, role=role, status=row["status"], uid=int(row["id"]),
        session_token=issue_session(settings, int(row["id"]), role, "local"),
        auth_source="local", local_role=local,
    )


def require(settings: Settings, user: User, permission: str, *, write: bool = False) -> None:
    from .audit import record

    if not has_permission(settings, user.role, permission, write=write):
        record(
            settings, user.fnos_userid, "access_denied", permission,
            "denied", user.display_name, auth_source=user.auth_source,
        )
        raise AuthError(
            HTTPStatus.FORBIDDEN,
            f"当前角色（{user.role}）无此权限，请联系管理员授权。",
        )


def list_users(settings: Settings) -> list[dict]:
    rows = get_conn(settings).execute(
        "SELECT p.fnos_userid, p.local_username, p.display_name, p.role, p.status, "
        "p.auth_source, p.first_seen_at, p.last_seen_at, p.assigned_by, p.assigned_at, "
        "c.role AS local_role FROM panel_user p "
        "LEFT JOIN local_credential c ON c.panel_user_id = p.id "
        "ORDER BY p.id"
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
            "SELECT id, role, status FROM panel_user WHERE fnos_userid=?", (target_uid,)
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
        auth_source=actor.auth_source,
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
        settings, actor.fnos_userid,
        "user_deactivated" if new_status == "disabled" else "user_activated",
        target_uid, "success", actor.display_name, auth_source=actor.auth_source,
    )


def _hash_password(password: str, salt: bytes, iterations: int = PBKDF2_ITERATIONS) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()


def create_local_account(
    settings: Settings,
    username: str,
    password: str,
    role: str,
    display_name: str,
    actor: User,
) -> dict:
    """创建面板自有账号；用户名 3–32 位字母数字下划线连字符，密码至少 12 位。"""
    from .audit import record

    if not username or len(username) > 32 or not all(c.isalnum() or c in "_-" for c in username):
        raise AuthError(HTTPStatus.BAD_REQUEST, "用户名仅支持 3–32 位字母、数字、下划线与连字符")
    if len(username) < 3:
        raise AuthError(HTTPStatus.BAD_REQUEST, "用户名至少 3 位")
    if len(password) < 12:
        raise AuthError(HTTPStatus.BAD_REQUEST, "密码至少 12 位")
    if role not in {"admin", "operator", "viewer"}:
        raise AuthError(HTTPStatus.BAD_REQUEST, "非法角色")

    salt = secrets.token_bytes(16)
    digest = _hash_password(password, salt)
    synthetic_uid = f"local:{username}"
    now = utcnow()
    with write_tx(settings) as conn:
        if conn.execute(
            "SELECT 1 FROM panel_user WHERE fnos_userid=? OR local_username=?",
            (synthetic_uid, username),
        ).fetchone():
            raise AuthError(HTTPStatus.CONFLICT, "账号已存在")
        cur = conn.execute(
            "INSERT INTO panel_user(fnos_userid, local_username, display_name, role, status, "
            "auth_source, first_seen_at, last_seen_at, assigned_by, assigned_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (synthetic_uid, username, display_name or username, role, "active",
             "local", now, now, actor.fnos_userid, now),
        )
        user_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO local_credential(panel_user_id, username, password_hash, salt, "
            "iterations, role, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (user_id, username, digest, salt.hex(), PBKDF2_ITERATIONS, role, now, now),
        )
    record(
        settings, actor.fnos_userid, "local_account_created", username, "success",
        actor.display_name, role, auth_source=actor.auth_source,
    )
    return {"id": user_id, "username": username, "role": role, "status": "active"}


def login_local(settings: Settings, username: str, password: str) -> User:
    row = get_conn(settings).execute(
        "SELECT p.*, c.password_hash, c.salt, c.iterations, c.role AS local_role "
        "FROM local_credential c JOIN panel_user p ON p.id = c.panel_user_id "
        "WHERE c.username=?",
        (username,),
    ).fetchone()
    if row is None:
        raise AuthError(HTTPStatus.UNAUTHORIZED, "账号或密码错误")
    try:
        salt = bytes.fromhex(row["salt"])
        digest = _hash_password(password, salt, int(row["iterations"]))
    except (ValueError, TypeError):
        raise AuthError(HTTPStatus.UNAUTHORIZED, "账号或密码错误") from None
    if not hmac.compare_digest(digest, row["password_hash"]):
        raise AuthError(HTTPStatus.UNAUTHORIZED, "账号或密码错误")
    if row["status"] != "active":
        raise AuthError(HTTPStatus.FORBIDDEN, "该账号已停用")

    applied = row["role"]
    local = row["local_role"]
    effective = lower_role(applied, local) if local else applied
    # 两轨角色不同即视为冲突，即使当前轨道已是较低权限也要留痕
    if local and local != applied:
        from .audit import record
        record(
            settings, row["fnos_userid"], "auth_conflict", row["fnos_userid"], "success",
            row["display_name"], f"local={local} / panel={applied} -> 应用 {effective}",
            auth_source="local",
        )
    return User(
        fnos_userid=row["fnos_userid"], display_name=row["display_name"],
        is_admin=False, role=effective, status=row["status"], uid=int(row["id"]),
        session_token=issue_session(settings, int(row["id"]), effective, "local"),
        auth_source="local", local_role=local,
    )


def trusted_peer(handler: BaseHTTPRequestHandler) -> bool:
    """网关来自环回地址；直连需额外鉴权。dev 模式放行本地。"""
    peer = handler.client_address[0] if handler.client_address else ""
    return peer in {"127.0.0.1", "::1", "localhost"}
