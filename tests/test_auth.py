"""身份信任链：伪造 Header、会话失效、保底规则、审计覆盖。"""
from __future__ import annotations

import pytest

from app.server import audit, auth
from app.server.config import Settings


def test_last_admin_cannot_be_demoted(settings: Settings) -> None:
    auth._ensure_user(settings, "1000", "梁策", True)
    actor = auth.User("1000", "梁策", True, "admin", "active", 1000)
    with pytest.raises(auth.AuthError) as exc:
        auth.assign_role(settings, "1000", "viewer", actor)
    assert "最后一个管理员" in exc.value.message
    assert auth.count_admins(settings) == 1


def test_last_admin_cannot_be_disabled(settings: Settings) -> None:
    auth._ensure_user(settings, "1000", "梁策", True)
    actor = auth.User("1000", "梁策", True, "admin", "active", 1000)
    with pytest.raises(auth.AuthError):
        auth.toggle_user(settings, "1000", actor)


def test_second_admin_can_be_demoted(settings: Settings) -> None:
    auth._ensure_user(settings, "1000", "梁策", True)
    auth._ensure_user(settings, "1001", "陈默", True)
    actor = auth.User("1000", "梁策", True, "admin", "active", 1000)
    auth.assign_role(settings, "1001", "operator", actor)
    assert auth.count_admins(settings) == 1
    users = {u["fnos_userid"]: u for u in auth.list_users(settings)}
    assert users["1001"]["role"] == "operator"


def test_session_role_change_invalidates(settings: Settings) -> None:
    token = auth.issue_session(settings, 1000, "admin")
    assert auth.verify_session(settings, token, "admin") == 1000
    assert auth.verify_session(settings, token, "viewer") is None  # 角色变更后失效
    assert auth.verify_session(settings, "tampered.token", "admin") is None


def test_permission_denial_writes_audit(settings: Settings) -> None:
    user = auth.User("1000", "梁策", True, "viewer", "active", 1000)
    with pytest.raises(auth.AuthError) as exc:
        auth.require(settings, user, "service.control")
    assert exc.value.status == 403
    entries = audit.query(settings, 10)
    assert any(e["action"] == "access_denied" and e["result"] == "denied" for e in entries)


def test_write_operations_audited(settings: Settings) -> None:
    actor = auth.User("1000", "梁策", True, "admin", "active", 1000)
    auth._ensure_user(settings, "1002", "周敏", False)
    auth.assign_role(settings, "1002", "operator", actor)
    auth.toggle_user(settings, "1002", actor)
    actions = [e["action"] for e in audit.query(settings, 20)]
    assert "role_assigned" in actions
    assert "user_deactivated" in actions
