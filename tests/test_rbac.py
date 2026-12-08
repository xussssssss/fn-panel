"""权限矩阵 33 格逐格验收（规划 v0.4 §3.6 / UI 方案 §4.7）。"""
from __future__ import annotations

import pytest

from app.server import auth, rbac
from app.server.config import Settings


EXPECTED = {
    "admin": ["allow"] * 11,
    "operator": ["allow", "allow", "allow", "allow", "allow", "deny", "deny", "deny",
                 "deny", "allow", "deny"],
    "viewer": ["allow", "allow", "deny", "deny", "deny", "deny", "deny", "deny",
               "deny", "partial", "deny"],
}


def test_matrix_33_cells(settings: Settings) -> None:
    m = rbac.matrix(settings)
    assert m["total"] == 33
    assert m["allowed"] == 20
    for role in rbac.ROLES:
        assert len(m["levels"][role]) == 11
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
