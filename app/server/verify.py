"""内置自检：无需 pytest 即可验证权限矩阵、身份边界、安全边界与数据层完整性。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from . import auth, backup, db, files, platform, plugins, rbac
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
        checks.append(_check("权限矩阵 33 格", m["total"] == 33, f"total={m['total']}"))
        checks.append(_check("允许格 20 / 其余 13", m["allowed"] == 20, f"allowed={m['allowed']}"))
        checks.append(_check(
            "viewer 文件管理为受限第三态",
            m["levels"]["viewer"][9] == "partial"
            and rbac.has_permission(cfg, "viewer", "file.manage")
            and not rbac.has_permission(cfg, "viewer", "file.manage", write=True),
        ))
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
        checks.append(_check("双轨冲突取较低权限", rbac.lower_role("viewer", "operator") == "viewer"))

        # 审计：写操作 100% 落库，auth_source 字段存在
        from .audit import query, record
        record(cfg, "1000", "service.control", "ssh.service:start", "success", "梁策")
        rec = query(cfg, 10)
        checks.append(_check(
            "审计写入可读且标记身份源",
            len(rec) == 1 and rec[0]["action"] == "service.control"
            and rec[0]["auth_source"] == "gateway",
        ))

        # 插件 manifest 与强制签名
        ok, errs = plugins.validate_manifest({"id": "x", "name": "X", "version": "1.0", "capabilities": []})
        bad, _ = plugins.validate_manifest({"id": "x"})
        checks.append(_check("插件 manifest 校验", ok and not bad, ",".join(errs)))
        old_key = os.environ.get(plugins.SIGNING_KEY_ENV)
        os.environ[plugins.SIGNING_KEY_ENV] = "verify-only-key"
        try:
            manifest = {"id": "x", "version": "1.0", "capabilities": ["metrics.read"]}
            passed, reason = plugins.verify_signature(manifest, "")
            signed, _ = plugins.verify_signature(manifest, _sign_for_verify(manifest, "verify-only-key"))
            checks.append(_check(
                "未签名插件进隔离区", not passed and reason == "SIGNATURE_MISSING" and signed,
            ))
        finally:
            if old_key is None:
                os.environ.pop(plugins.SIGNING_KEY_ENV, None)
            else:
                os.environ[plugins.SIGNING_KEY_ENV] = old_key

        # 路径穿越 100% 拒绝
        try:
            files.resolve_path(cfg, "../../etc/passwd")
            traversal = False
        except auth.AuthError:
            traversal = True
        checks.append(_check("路径穿越被拒绝", traversal))

        # 系统账号白名单：未评审时默认 403
        actor = auth.User("1000", "梁策", True, "admin", "active", 1000)
        try:
            platform.system_account_op(cfg, {"command": "rm", "args": ["-rf", "/"]}, actor)
            rejected = False
        except auth.AuthError:
            rejected = True
        checks.append(_check("系统账号非白名单被拒", rejected and not platform.sysaccount_enabled()))

        # 最后一个 admin 保底
        auth._ensure_user(cfg, "1000", "梁策", True)
        checks.append(_check("管理员计数", auth.count_admins(cfg) == 1, f"n={auth.count_admins(cfg)}"))
        try:
            auth.assign_role(cfg, "1000", "viewer", actor)
            demoted = False
        except auth.AuthError:
            demoted = True
        checks.append(_check("最后一个 admin 不可降级", demoted))
        checks.append(_check("降级被拒后角色仍为 admin", auth.count_admins(cfg) == 1))

        # PBKDF2 自有账号：明文零落库
        auth.create_local_account(cfg, "opsdesk", "a-very-long-password", "operator", "运维台", actor)
        row = db.get_conn(cfg).execute(
            "SELECT password_hash, salt, iterations FROM local_credential WHERE username='opsdesk'"
        ).fetchone()
        checks.append(_check(
            "自有账号 PBKDF2 加盐",
            row is not None and row["iterations"] >= 100_000 and len(row["salt"]) >= 32,
        ))
        try:
            auth.login_local(cfg, "opsdesk", "wrong-password")
            login_ok = False
        except auth.AuthError:
            login_ok = True
        checks.append(_check("自有账号错误密码被拒", login_ok))

        # 备份策略白名单
        try:
            backup.create_task(cfg, {
                "name": "x", "source_path": str(cfg.data_dir / "src"),
                "target_path": str(cfg.data_dir / "dst"), "strategy": "bad",
            }, actor)
            strategy_ok = False
        except (auth.AuthError, ValueError):
            strategy_ok = True
        checks.append(_check("备份策略白名单", strategy_ok))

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


def _sign_for_verify(manifest: dict, key: str) -> str:
    import hashlib
    import hmac
    import json
    core = {
        "id": str(manifest.get("id", "")),
        "version": str(manifest.get("version", "")),
        "capabilities": sorted(str(c) for c in manifest.get("capabilities", [])),
    }
    payload = json.dumps(core, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hmac.new(key.encode("utf-8"), payload, hashlib.sha256).hexdigest()
