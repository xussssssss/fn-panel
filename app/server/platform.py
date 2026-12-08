"""批次 4/5 平台化最小实现：反代站点、多主机、授权许可、通用 Linux、系统账号。

安全边界（与规划一致）：
- 反代仅单 Host；证书续期调外部 certbot 白名单命令。
- 主机 token 只存哈希，明文仅在注册时返回一次。
- 系统账号管理默认关闭，仅白名单命令 + 受控提权脚本，全部写 180 天审计。
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import subprocess
from typing import Any

from .auth import AuthError, User
from .config import Settings
from .db import get_conn, utcnow, write_tx

SYSACCOUNT_ALLOWED = {"useradd", "usermod", "passwd", "smbpasswd"}
CERTBOT_ALLOWED = "certbot"


def _audit(settings: Settings, user: User, action: str, target: str, result: str, detail: str = "") -> None:
    from .audit import record
    record(settings, user.fnos_userid, action, target, result,
           user.display_name, detail, auth_source=user.auth_source)


# ---------- 反向代理 / 证书 ----------

def list_sites(settings: Settings) -> dict:
    rows = get_conn(settings).execute(
        "SELECT id, host, backend, cert_status, enabled, created_at FROM proxy_site ORDER BY id"
    ).fetchall()
    return {"sites": [dict(r) for r in rows]}


def add_site(settings: Settings, body: dict, user: User) -> dict:
    host = str(body.get("host", "")).strip().lower()
    backend = str(body.get("backend", "")).strip()
    if not host or "." not in host or any(c.isspace() for c in host):
        raise AuthError(400, "Host 格式不合法")
    if backend.count(":") != 1:
        raise AuthError(400, "后端地址格式应为 host:port")
    addr, _, port = backend.partition(":")
    try:
        ipaddress.ip_address(addr)
    except ValueError:
        if addr not in {"127.0.0.1", "localhost"} and "." not in addr:
            raise AuthError(400, "后端地址必须为 IP 或本机域名") from None
    if not port.isdigit() or not (1 <= int(port) <= 65535):
        raise AuthError(400, "后端端口不合法")
    with write_tx(settings) as conn:
        if conn.execute("SELECT 1 FROM proxy_site WHERE host=?", (host,)).fetchone():
            raise AuthError(409, "该 Host 已配置（本期仅支持单 Host 场景）")
        cur = conn.execute(
            "INSERT INTO proxy_site(host, backend, cert_status, enabled, created_at) VALUES (?,?,?,?,?)",
            (host, backend, "none", 1, utcnow()),
        )
        site_id = int(cur.lastrowid)
    _audit(settings, user, "proxy.configured", host, "success", backend)
    return {"id": site_id, "host": host, "backend": backend, "status": "created"}


def renew_cert(settings: Settings, site_id: int, user: User) -> dict:
    row = get_conn(settings).execute("SELECT host FROM proxy_site WHERE id=?", (site_id,)).fetchone()
    if row is None:
        raise AuthError(404, "站点不存在")
    binary = os.environ.get("FNPANEL_CERTBOT_BIN", CERTBOT_ALLOWED)
    if binary != CERTBOT_ALLOWED:
        raise AuthError(403, "证书工具不在白名单内")
    argv = [binary, "certonly", "--standalone", "-d", row["host"], "--non-interactive"]
    detail, result = "", "success"
    try:
        proc = subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=300, check=False)
        detail = (proc.stdout + proc.stderr)[-1000:]
        if proc.returncode != 0:
            result = "failed"
    except (OSError, subprocess.TimeoutExpired) as exc:
        result, detail = "failed", str(exc)[:1000]
    if result == "success":
        with write_tx(settings) as conn:
            conn.execute("UPDATE proxy_site SET cert_status='valid' WHERE id=?", (site_id,))
    # 续期失败保留旧证书，仅告警
    _audit(settings, user, "cert.renew_failed" if result == "failed" else "cert.renewed",
           row["host"], result, detail)
    return {"id": site_id, "result": result, "detail": detail}


# ---------- 多主机 ----------

def list_hosts(settings: Settings) -> dict:
    rows = get_conn(settings).execute(
        "SELECT id, name, address, status, created_at FROM host_node ORDER BY id"
    ).fetchall()
    return {"hosts": [dict(r) for r in rows]}


def create_host(settings: Settings, body: dict, user: User) -> dict:
    name = str(body.get("name", "")).strip()
    address = str(body.get("address", "")).strip()
    if not name or len(name) > 64:
        raise AuthError(400, "主机名称必填且不超过 64 字符")
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with write_tx(settings) as conn:
        cur = conn.execute(
            "INSERT INTO host_node(name, token_hash, address, status, created_at) VALUES (?,?,?,?,?)",
            (name, digest, address, "offline", utcnow()),
        )
        host_id = int(cur.lastrowid)
    _audit(settings, user, "host.registered", name, "success")
    # 明文 token 仅此一次返回，服务端只存哈希
    return {"id": host_id, "name": name, "token": token, "note": "请妥善保存，服务端不保存明文"}


def revoke_host(settings: Settings, host_id: int, user: User) -> dict:
    with write_tx(settings) as conn:
        row = conn.execute("SELECT name FROM host_node WHERE id=?", (host_id,)).fetchone()
        if row is None:
            raise AuthError(404, "主机不存在")
        # 轮换为不可知哈希，旧 token 立即失效
        conn.execute(
            "UPDATE host_node SET token_hash=?, status='offline' WHERE id=?",
            (secrets.token_hex(32), host_id),
        )
    _audit(settings, user, "host.token_rotated", row["name"], "success")
    return {"id": host_id, "status": "revoked"}


# ---------- 授权许可 ----------

def _license_secret() -> bytes:
    key = os.environ.get("FNPANEL_LICENSE_KEY", "")
    return key.encode("utf-8") if key else b""


def license_status(settings: Settings) -> dict:
    row = get_conn(settings).execute("SELECT * FROM license WHERE id=1").fetchone()
    activated = bool(row["code_hash"])
    return {
        "activated": activated, "plan": row["plan"] if activated else "",
        "activated_at": row["activated_at"] if activated else "",
        "offline_grace_days": 7,
        "mode": "local",
    }


def activate_license(settings: Settings, code: str, user: User) -> dict:
    """离线授权码：HMAC 校验码形如 <plan>.<expiry>.<sig>；密钥走环境变量。"""
    secret = _license_secret()
    if not secret:
        raise AuthError(503, "未配置授权校验密钥，付费体系未启用")
    parts = code.strip().split(".")
    if len(parts) != 3:
        raise AuthError(400, "授权码格式不合法")
    plan, expiry, signature = parts
    from datetime import date
    try:
        expiry_date = date.fromisoformat(expiry)
    except ValueError:
        raise AuthError(400, "授权码有效期格式不合法（应为 YYYY-MM-DD）") from None
    if expiry_date < date.today():
        raise AuthError(403, "授权码已过期")
    expected = hmac.new(secret, f"{plan}.{expiry}".encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise AuthError(403, "授权码校验失败")
    with write_tx(settings) as conn:
        conn.execute(
            "UPDATE license SET code_hash=?, plan=?, activated_at=?, last_seen_at=? WHERE id=1",
            (hashlib.sha256(code.encode("utf-8")).hexdigest(), plan, utcnow(), utcnow()),
        )
    _audit(settings, user, "license.activated", plan, "success")
    return {"activated": True, "plan": plan}


# ---------- 系统账号管理（批次 5，默认关闭） ----------

def sysaccount_enabled() -> bool:
    return os.environ.get("FNPANEL_SYSACCOUNT_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


def system_account_op(settings: Settings, body: dict, user: User) -> dict:
    """仅白名单命令可执行；未通过安全评审前默认 403。"""
    if not sysaccount_enabled():
        raise AuthError(403, "系统账号管理尚未通过安全评审，模块未启用")
    command = str(body.get("command", "")).strip()
    args = body.get("args", [])
    if command not in SYSACCOUNT_ALLOWED or not isinstance(args, list):
        _audit(settings, user, "system_account.rejected", command, "denied", "not whitelisted")
        raise AuthError(403, "非白名单命令已拒绝")
    argv = [command, *(str(a) for a in args)]
    if any("\n" in a or ";" in a or "|" in a or "&" in a for a in argv):
        _audit(settings, user, "system_account.rejected", command, "denied", "unsafe arg")
        raise AuthError(403, "参数含危险字符，已拒绝")
    helper = os.environ.get("FNPANEL_SYSACCOUNT_HELPER", "")
    if helper:
        argv = [helper, *argv]
    detail, result = "", "success"
    try:
        proc = subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=60, check=False)
        detail = (proc.stdout + proc.stderr)[-1000:]
        if proc.returncode != 0:
            result = "failed"
    except (OSError, subprocess.TimeoutExpired) as exc:
        result, detail = "failed", str(exc)[:1000]
    _audit(settings, user, f"system_account.{command}", ",".join(argv[1:]), result, detail)
    return {"command": command, "result": result, "detail": detail}


# ---------- 通用 Linux ----------

def linux_info(settings: Settings) -> dict:
    from .config import runtime_info
    info = runtime_info()
    return {
        "platform": info["platform"], "arch": info["arch"],
        "python": info["python"], "pip_dependencies": 0,
        "entry": "python -m app.server --port 8080",
        "identity_source": "local（面板自有账号）",
    }
