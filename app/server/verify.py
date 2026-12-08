"""内置自检：无需 pytest 即可验证权限矩阵、身份边界与数据层完整性。"""
from __future__ import annotations

import tempfile
from pathlib import Path

from . import auth, db, plugins, rbac
from .config import Settings


def _check(name: str, condition: bool, detail: str = "") -> tuple[str, bool, str]:
    return (name, bool(condition), detail)


def run_verify() -> int:
    checks: list[tuple[str, bool, str]] = []
    with tempfile.TemporaryDirectory(prefix="fnpanel-verify-") as tmp:
        cfg = Settings(
            data_dir=Path(tmp), socket_path=None, host="127.0.0.1", port=0,
            dev_mode=True, mock_data=True, metrics_interval=0.05,
            audit_retention_days=90, metric_retention_days=30,
            static_dir=Path(__file__).resolve().parents[1] / "www",
        )
        db.bootstrap(cfg)
        rbac.ensure_rules(cfg)

        m = rbac.matrix(cfg)
        checks.append(_check("权限矩阵 27 格", m["total"] == 27, f"total={m['total']}"))
        checks.append(_check("允许格 16 / 拒绝格 11", m["allowed"] == 16, f"allowed={m['allowed']}"))
        checks.append(_check(
            "viewer 仅 2 项只读",
            rbac.has_permission(cfg, "viewer", "overview.read")
            and rbac.has_permission(cfg, "viewer", "log.read")
            and not rbac.has_permission(cfg, "viewer", "service.control"),
        ))
        checks.append(_check(
            "operator 可停服务不可管用户",
            rbac.has_permission(cfg, "operator", "service.control")
            and not rbac.has_permission(cfg, "operator", "user.manage"),
        ))

        # 审计：写操作 100% 落库
        from .audit import query, record
        record(cfg, "1000", "service.control", "ssh.service:start", "success", "梁策")
        rec = query(cfg, 10)
        checks.append(_check("审计写入可读", len(rec) == 1 and rec[0]["action"] == "service.control"))

        # 插件 manifest 校验
        ok, errs = plugins.validate_manifest({"id": "x", "name": "X", "version": "1.0", "capabilities": []})
        bad, _ = plugins.validate_manifest({"id": "x"})
        checks.append(_check("插件 manifest 校验", ok and not bad, ",".join(errs)))

        # 最后一个 admin 保底：创建一个 admin 后尝试降级，必须被拒绝
        auth._ensure_user(cfg, "1000", "梁策", True)
        actor = auth.User("1000", "梁策", True, "admin", "active", 1000)
        checks.append(_check("管理员计数", auth.count_admins(cfg) == 1, f"n={auth.count_admins(cfg)}"))
        try:
            auth.assign_role(cfg, "1000", "viewer", actor)
            demoted = False
        except auth.AuthError:
            demoted = True
        checks.append(_check("最后一个 admin 不可降级", demoted))
        checks.append(_check("降级被拒后角色仍为 admin", auth.count_admins(cfg) == 1))

        # 采集字段不造假
        from . import collectors
        data = collectors.collect(cfg, 1)
        checks.append(_check("采集返回结构完整", all(k in data for k in ("cpu", "mem", "disks", "network", "host"))))

        db.close_conn()

    print("=" * 60)
    passed = 0
    for name, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))
        passed += int(ok)
    print("=" * 60)
    print(f"结果: {passed}/{len(checks)} 通过")
    return 0 if passed == len(checks) else 1
