"""权限矩阵 39 格逐格验收（规划 v0.6 §3.6）。"""
from __future__ import annotations

import pytest

from app.server import auth, rbac
from app.server.config import Settings


EXPECTED = {
    "admin": ["allow"] * 13,
    "operator": ["allow", "allow", "allow", "allow", "allow", "deny", "allow",
                 "deny", "deny", "deny", "deny", "allow", "deny"],
    "viewer": ["allow", "allow", "deny", "deny", "deny", "deny", "deny",
               "deny", "deny", "deny", "deny", "partial", "deny"],
}


def test_matrix_39_cells(settings: Settings) -> None:
    m = rbac.matrix(settings)
    assert m["total"] == 39
    assert m["allowed"] == 23
    for role in rbac.ROLES:
        assert len(m["levels"][role]) == 13
        assert m["levels"][role] == EXPECTED[role]


@pytest.mark.parametrize("role,levels", list(EXPECTED.items()))
def test_each_cell(settings: Settings, role: str, levels: list[str]) -> None:
    for perm, level in zip(rbac.PERMISSIONS, levels):
        if level == "deny":
            assert not rbac.has_permission(settings, role, perm["key"])
            continue
        assert rbac.has_permission(settings, role, perm["key"])
        if level == "partial":
            assert not rbac.has_permission(settings, role, perm["key"], write=True)


def test_delete_only_admin(settings: Settings) -> None:
    assert rbac.has_permission(settings, "admin", "plugin.delete", write=True)
    assert not rbac.has_permission(settings, "operator", "plugin.delete", write=True)
    assert not rbac.has_permission(settings, "viewer", "plugin.delete", write=True)


def test_viewer_file_manage_readonly(settings: Settings) -> None:
    viewer = auth.User("1002", "周敏", False, "viewer", "active", 1002)
    auth.require(settings, viewer, "file.manage")
    with pytest.raises(auth.AuthError):
        auth.require(settings, viewer, "file.manage", write=True)


def test_unknown_permission_denied(settings: Settings) -> None:
    assert not rbac.has_permission(settings, "admin", "not.exist")


def test_lower_role_for_dual_identity(settings: Settings) -> None:
    assert rbac.lower_role("admin", "viewer") == "viewer"
    assert rbac.lower_role("operator", "admin") == "operator"
