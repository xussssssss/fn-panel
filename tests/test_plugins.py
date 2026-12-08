"""插件生命周期：manifest 校验、能力声明、来源与开发者模式。"""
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


def test_catalog_has_capabilities(settings: Settings) -> None:
    data = plugins.list_plugins(settings)
    assert len(data["plugins"]) >= 4
    for p in data["plugins"]:
        assert p["capabilities"], f"{p['id']} 缺少能力声明"
        assert p["source"] in ("official", "unverified")


def test_toggle_official_plugin(settings: Settings) -> None:
    actor = User("1000", "梁策", True, "admin", "active", 1000)
    result = plugins.toggle_plugin(settings, "docker", False, actor)
    assert result["status"] == "disabled"
    assert plugins.list_plugins(settings)["plugins"][0]["status"] == "disabled"


def test_unverified_plugin_requires_dev_mode(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    actor = User("1000", "梁策", True, "admin", "active", 1000)
    monkeypatch.setenv("FNPANEL_PLUGIN_DEV_MODE", "false")
    with pytest.raises(AuthError):
        plugins.toggle_plugin(settings, "netinfo", True, actor)
    monkeypatch.setenv("FNPANEL_PLUGIN_DEV_MODE", "true")
    result = plugins.toggle_plugin(settings, "netinfo", True, actor)
    assert result["enabled"] is True
