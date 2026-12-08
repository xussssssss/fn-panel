"""v0.6 生命周期内核回归：四动作、三维状态、状态机、幂等与审计。"""
from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import pytest

from app.server import audit, db, lifecycle, plugins
from app.server.auth import AuthError
from app.server.config import Settings

ACTOR = lifecycle.Actor("cli:tester", "tester", "cli")


@pytest.fixture(autouse=True)
def _signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(plugins.SIGNING_KEY_ENV, "test-key")


def _sign(manifest: dict, key: str = "test-key") -> str:
    core = {
        "id": manifest.get("id", ""),
        "version": manifest.get("version", ""),
        "capabilities": sorted(str(c) for c in manifest.get("capabilities", [])),
    }
    payload = json.dumps(core, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hmac.new(key.encode("utf-8"), payload, hashlib.sha256).hexdigest()


@pytest.fixture
def package(tmp_path: Path) -> str:
    (tmp_path / "manifest.json").write_text(
        json.dumps({
            "id": "demo", "name": "Demo", "version": "1.0",
            "capabilities": ["metrics.read"], "role": "feature", "entry": "app.py",
        }),
        encoding="utf-8",
    )
    return str(tmp_path)


def test_add_requires_signature(settings: Settings, package: str) -> None:
    with pytest.raises(AuthError) as exc:
        lifecycle.LifecycleManager(settings).add("demo", package, actor=ACTOR, signature="")
    assert exc.value.status == 403
    assert any(q["reason"] == "SIGNATURE_MISSING" for q in plugins.list_plugins(settings)["quarantine"])


def test_four_actions_state_machine(settings: Settings, package: str) -> None:
    mgr = lifecycle.LifecycleManager(settings)
    added = mgr.add("demo", package, actor=ACTOR, signature=_sign({
        "id": "demo", "version": "1.0", "capabilities": ["metrics.read"],
    }), capabilities=["metrics.read"], confirmed=True)
    assert (added["installed"], added["enabled"], added["runtime"]) == (True, True, "running")

    stopped = mgr.stop("demo", actor=ACTOR)
    assert stopped["enabled"] and stopped["runtime"] == "stopped"

    disabled = mgr.disable("demo", actor=ACTOR)
    assert not disabled["enabled"] and disabled["status"] == "disabled"
    with pytest.raises(AuthError) as exc:
        mgr.stop("demo", actor=ACTOR)
    assert exc.value.status == 409

    started = mgr.start("demo", actor=ACTOR)
    assert started["status"] == "running"

    with pytest.raises(AuthError):
        mgr.delete("demo", actor=ACTOR)
    removed = mgr.delete("demo", actor=ACTOR, yes=True)
    assert not removed["installed"] and removed["runtime"] == "stopped"
    assert all(app["id"] != "demo" for app in mgr.list())


def test_idempotent_actions_do_not_audit(settings: Settings, package: str) -> None:
    mgr = lifecycle.LifecycleManager(settings)
    mgr.add("demo", package, actor=ACTOR, signature=_sign({
        "id": "demo", "version": "1.0", "capabilities": ["metrics.read"],
    }), confirmed=True)
    before = len(audit.query(settings, 200))
    mgr.start("demo", actor=ACTOR)  # already running
    mgr.stop("demo", actor=ACTOR)
    mgr.stop("demo", actor=ACTOR)  # already stopped
    after = len(audit.query(settings, 200))
    assert after - before == 1  # only the first stop writes audit


def test_start_failure_rolls_back(settings: Settings, package: str) -> None:
    class FailingController:
        def start(self, app_id: str, package_dir: Path, entry: str) -> None:
            raise OSError("cannot spawn")

        def stop(self, app_id: str) -> None:
            return None

        def health(self, app_id: str) -> str:
            return "ok"

    mgr = lifecycle.LifecycleManager(settings)  # NoopController：add 成功
    mgr.add("demo", package, actor=ACTOR, signature=_sign({
        "id": "demo", "version": "1.0", "capabilities": ["metrics.read"],
    }), confirmed=True)
    mgr.stop("demo", actor=ACTOR)  # 先停，使 start 成为真正恢复动作
    mgr.controller = FailingController()  # 切换为失败控制器
    with pytest.raises(AuthError) as exc:
        mgr.start("demo", actor=ACTOR)
    assert "回退" in str(exc.value)
    state = mgr.state("demo")
    assert state is not None and state["runtime"] == "stopped" and state["health"] == "failed"


def test_health_failure_auto_disables(settings: Settings, package: str) -> None:
    class UnhealthyController:
        def start(self, app_id: str, package_dir: Path, entry: str) -> None:
            return None

        def stop(self, app_id: str) -> None:
            return None

        def health(self, app_id: str) -> str:
            return "failed"

    mgr = lifecycle.LifecycleManager(settings, controller=UnhealthyController())
    mgr.add("demo", package, actor=ACTOR, signature=_sign({
        "id": "demo", "version": "1.0", "capabilities": ["metrics.read"],
    }), confirmed=True)
    result = mgr.health_check("demo", actor=ACTOR)
    assert result["status"] == "disabled" and result["health"] == "failed"
    actions = [e["action"] for e in audit.query(settings, 50)]
    assert "microapp.auto_disabled" in actions


def test_reconcile_repairs_inconsistent_states(settings: Settings, package: str) -> None:
    mgr = lifecycle.LifecycleManager(settings)
    mgr.add("demo", package, actor=ACTOR, signature=_sign({
        "id": "demo", "version": "1.0", "capabilities": ["metrics.read"],
    }), confirmed=True)
    with db.write_tx(settings) as conn:
        conn.execute("UPDATE plugin_state SET enabled=0, runtime='running' WHERE plugin_id='demo'")
    assert "demo" in mgr.reconcile(actor=ACTOR)
    assert mgr.state("demo")["runtime"] == "stopped"
    assert any(e["action"] == "state_inconsistent" for e in audit.query(settings, 50))


def test_cli_actor_and_conflict_exit_mapping(settings: Settings) -> None:
    actor = lifecycle.Actor.from_cli("tester")
    assert actor.id == "cli:tester" and actor.auth_source == "cli"
    mgr = lifecycle.LifecycleManager(settings)
    with pytest.raises(AuthError) as exc:
        mgr.start("missing", actor=actor)
    assert exc.value.status == 409
