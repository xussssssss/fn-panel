"""插件生命周期：manifest 校验、强制签名、隔离区与能力声明（v0.4）。"""
from __future__ import annotations

import pytest

from app.server import plugins
from app.server.auth import AuthError, User
from app.server.config import Settings


def test_manifest_validation() -> None:
    ok, errs = plugins.validate_manifest({"id": "x", "name": "X", "version": "1.0", "capabilities": []})
    assert ok and not errs
    ok, errs = plugins.validate_manifest({"id": "x"})
    assert not ok and any("version" in e for e in errs)
    ok, errs = plugins.validate_manifest({"id": "x", "name": "X", "version": "1",
                                          "capabilities": ["arbitrary.code"]})
    assert not ok and any("未知能力" in e for e in errs)


def test_catalog_has_capabilities(settings: Settings) -> None:
    data = plugins.list_plugins(settings)
    assert len(data["plugins"]) >= 4
    for p in data["plugins"]:
        assert p["capabilities"], f"{p['id']} 缺少能力声明"
        assert p["source"] in ("official", "unverified")
    assert data["developer_mode"] is True
    assert isinstance(data["security_notice"], str) and "不宣称安全沙箱" in data["security_notice"]


def test_toggle_official_plugin(settings: Settings) -> None:
    actor = User("1000", "梁策", True, "admin", "active", 1000)
    result = plugins.toggle_plugin(settings, "docker", False, actor)
    assert result["status"] == "disabled"
    assert plugins.list_plugins(settings)["plugins"][0]["status"] == "disabled"


def test_unsigned_plugin_quarantined(settings: Settings) -> None:
    actor = User("1000", "梁策", True, "admin", "active", 1000)
    with pytest.raises(AuthError) as exc:
        plugins.toggle_plugin(settings, "netinfo", True, actor)
    assert "SIGNATURE_MISSING" in str(exc.value)
    quarantine = plugins.list_plugins(settings)["quarantine"]
    assert any(q["id"] == "netinfo" and q["reason"] == "SIGNATURE_MISSING" for q in quarantine)


def test_fplugin_signature_verification(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    actor = User("1000", "梁策", True, "admin", "active", 1000)
    manifest = {"id": "demo", "name": "Demo", "version": "1.0", "capabilities": ["metrics.read"]}
    monkeypatch.setenv(plugins.SIGNING_KEY_ENV, "unit-test-key")

    with pytest.raises(AuthError):
        plugins.install_fplugin(settings, manifest, "", actor)
    assert plugins.list_plugins(settings)["quarantine"][0]["reason"] == "SIGNATURE_MISSING"

    import hashlib
    import hmac
    import json
    core = {"id": "demo", "version": "1.0", "capabilities": ["metrics.read"]}
    payload = json.dumps(core, separators=(",", ":"), sort_keys=True).encode("utf-8")
    signature = hmac.new(b"unit-test-key", payload, hashlib.sha256).hexdigest()
    result = plugins.install_fplugin(settings, manifest, signature, actor)
    assert result["status"] == "installed" and result["signed"] is True
