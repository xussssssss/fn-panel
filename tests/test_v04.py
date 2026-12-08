"""v0.4 新增能力回归：双轨身份、文件安全、备份白名单、许可与平台化。"""
from __future__ import annotations

import hashlib
import hmac

import pytest

from app.server import auth, backup, db, files, platform, plugins
from app.server.auth import AuthError, User
from app.server.config import Settings

ADMIN = User("1000", "梁策", True, "admin", "active", 1000)


def test_local_account_pbkdf2_and_login(settings: Settings) -> None:
    created = auth.create_local_account(
        settings, "opsdesk", "a-very-secure-password", "operator", "运维台", ADMIN
    )
    assert created["role"] == "operator"
    row = db.get_conn(settings).execute(
        "SELECT password_hash, salt, iterations FROM local_credential WHERE username='opsdesk'"
    ).fetchone()
    assert row["iterations"] >= 100_000
    assert len(row["salt"]) >= 32
    assert "a-very-secure-password" not in row["password_hash"]

    user = auth.login_local(settings, "opsdesk", "a-very-secure-password")
    assert user.auth_source == "local" and user.role == "operator"
    with pytest.raises(AuthError):
        auth.login_local(settings, "opsdesk", "wrong-password")


def test_dual_identity_conflict_takes_lower_role(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    auth.create_local_account(settings, "mixuser", "a-very-secure-password", "operator", "混合", ADMIN)
    conn = db.get_conn(settings)
    row = conn.execute("SELECT id FROM panel_user WHERE local_username='mixuser'").fetchone()
    with db.write_tx(settings) as tx:
        tx.execute("UPDATE panel_user SET role='viewer' WHERE id=?", (row["id"],))

    from app.server import audit
    user = auth.login_local(settings, "mixuser", "a-very-secure-password")
    assert user.role == "viewer"  # panel=viewer / local=operator -> viewer
    actions = [e["action"] for e in audit.query(settings, 50)]
    assert "auth_conflict" in actions


def test_path_traversal_rejected(settings: Settings) -> None:
    for path in ("../../etc/passwd", "..\\..\\windows\\win.ini", "/etc/passwd"):
        with pytest.raises(AuthError):
            files.resolve_path(settings, path)
    assert files.resolve_path(settings, ".").is_absolute()


def test_file_roundtrip(settings: Settings) -> None:
    files.write_file(settings, "demo/note.txt", b"hello", ADMIN)
    data = files.read_file(settings, "demo/note.txt", ADMIN, offset=0, limit=5)
    import base64
    assert base64.b64decode(data["data"]) == b"hello"
    assert data["total"] == 5
    listing = files.list_dir(settings, "demo", ADMIN)
    assert any(e["name"] == "note.txt" for e in listing["entries"])


def test_backup_strategy_whitelist(settings: Settings) -> None:
    with pytest.raises(AuthError):
        backup.create_task(settings, {
            "name": "bad", "source_path": ".", "target_path": ".", "strategy": "rm -rf",
        }, ADMIN)
    created = backup.create_task(settings, {
        "name": "daily", "source_path": ".", "target_path": "backup", "strategy": "daily",
    }, ADMIN)
    assert created["strategy"] == "daily"
    assert any(t["id"] == created["id"] for t in backup.list_tasks(settings)["tasks"])


def test_license_hmac_verification(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FNPANEL_LICENSE_KEY", "unit-license-key")
    secret = b"unit-license-key"
    sig = hmac.new(secret, b"pro.2099-01-01", hashlib.sha256).hexdigest()
    with pytest.raises(AuthError):
        platform.activate_license(settings, "pro.2099-01-01.bad", ADMIN)
    result = platform.activate_license(settings, f"pro.2099-01-01.{sig}", ADMIN)
    assert result["activated"] and platform.license_status(settings)["plan"] == "pro"


def test_host_token_stored_as_hash(settings: Settings) -> None:
    created = platform.create_host(settings, {"name": "nas-2", "address": "192.168.31.2"}, ADMIN)
    assert len(created["token"]) >= 32
    row = db.get_conn(settings).execute(
        "SELECT token_hash FROM host_node WHERE id=?", (created["id"],)
    ).fetchone()
    assert created["token"] not in row["token_hash"]
    platform.revoke_host(settings, created["id"], ADMIN)
    after = db.get_conn(settings).execute(
        "SELECT token_hash FROM host_node WHERE id=?", (created["id"],)
    ).fetchone()
    assert after["token_hash"] != row["token_hash"]


def test_signature_required_for_fplugin(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(plugins.SIGNING_KEY_ENV, "unit-signing-key")
    manifest = {"id": "demo", "name": "Demo", "version": "1.0", "capabilities": ["metrics.read"]}
    with pytest.raises(AuthError):
        plugins.install_fplugin(settings, manifest, "not-a-signature", ADMIN)
    assert any(q["reason"] == "SIGNATURE_INVALID" for q in plugins.list_plugins(settings)["quarantine"])


def test_system_account_whitelist(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FNPANEL_SYSACCOUNT_ENABLED", "true")
    with pytest.raises(AuthError):
        platform.system_account_op(settings, {"command": "rm", "args": ["-rf", "/"]}, ADMIN)
    # 危险字符在白名单命令上同样被拒（不会真正执行）
    with pytest.raises(AuthError):
        platform.system_account_op(settings, {"command": "useradd", "args": ["a;id"]}, ADMIN)
