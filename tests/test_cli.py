"""v0.6 CLI 回归：--json 稳定输出、退出码 0/1/2/3，delete 需 --yes。"""
from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from app.server import cli


def _sign(manifest: dict, key: str = "cli-key") -> str:
    core = {
        "id": manifest.get("id", ""),
        "version": manifest.get("version", ""),
        "capabilities": sorted(str(c) for c in manifest.get("capabilities", [])),
    }
    payload = json.dumps(core, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hmac.new(key.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def test_cli_add_status_and_delete(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("FNPANEL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FNPANEL_PLUGIN_SIGNING_KEY", "cli-key")
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "manifest.json").write_text(
        json.dumps({"id": "demo", "name": "Demo", "version": "1.0",
                    "capabilities": ["metrics.read"]}),
        encoding="utf-8",
    )
    signature = _sign({"id": "demo", "version": "1.0", "capabilities": ["metrics.read"]})

    assert cli.main(["microapp", "add", str(package), "--id", "demo",
                     "--signature", signature, "--capabilities", "metrics.read",
                     "--json"]) == 0

    status = cli.main(["microapp", "status", "demo", "--json"])
    assert status == 0

    assert cli.main(["microapp", "delete", "demo"]) == 1  # 缺 --yes -> 业务失败
    assert cli.main(["microapp", "delete", "demo", "--yes", "--json"]) == 0

    assert cli.main(["microapp", "start", "demo"]) == 3  # 已删除 -> 状态冲突


def test_cli_exit_code_for_bad_arguments(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("FNPANEL_DATA_DIR", str(tmp_path))
    assert cli.main(["microapp", "no-such-action"]) == 2
    assert cli.main(["not-a-group"]) == 2
