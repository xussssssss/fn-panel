"""权限矩阵 27 格逐格验收（规划 §3.6 / UI 方案 §4.7）。"""
from __future__ import annotations

import pytest

from app.server import auth, rbac
from app.server.config import Settings


EXPECTED = {
    "admin": [True] * 9,
    "operator": [True, True, True, True, True, False, False, False, False],
    "viewer": [True, True, False, False, False, False, False, False, False],
}


def test_matrix_27_cells(settings: Settings) -> None:
    m = rbac.matrix(settings)
    assert m["total"] == 27
    assert m["allowed"] == 16
    for role in rbac.ROLES:
        assert len(m["grants"][role]) == 9
        assert m["grants"][role] == EXPECTED[role]


@pytest.mark.parametrize("role,grants", list(EXPECTED.items()))
def test_each_cell(settings: Settings, role: str, grants: list[bool]) -> None:
    for perm, expected in zip(rbac.PERMISSIONS, grants):
        assert rbac.has_permission(settings, role, perm["key"]) is expected


def test_unknown_permission_denied(settings: Settings) -> None:
    assert not rbac.has_permission(settings, "admin", "not.exist")
